from typing import Dict, List, Tuple, Set
from flask import Blueprint, jsonify, render_template, request, current_app
from time import sleep
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from collections import Counter

from config import CUTOFF_UTC_MS
from reddit_logic import (
    fetch_recent_new,
    merge_pair_weights,
    process_one_post,
)
from graph_utils import build_graph_structures, graph_metrics, graph_nx, edge_features, pearson



api_bp = Blueprint("api", __name__)


@api_bp.route("/")
def index():
    return render_template("index.html", cutoff_ms=CUTOFF_UTC_MS)


#/api/recent load posts
@api_bp.get("/api/recent")
def api_recent():
    subreddit = request.args.get("subreddit", "depression").strip()
    try:
        limit = max(1, min(int(request.args.get("limit", 100)), 100))
    except ValueError:
        limit = 100

    try:
        cutoff_ms = int(request.args.get("cutoff_ms", CUTOFF_UTC_MS))
    except ValueError:
        cutoff_ms = CUTOFF_UTC_MS

    try:
        data = fetch_recent_new(subreddit, limit=limit)
    except requests.HTTPError as e:
        current_app.logger.exception("api_recent upstream error")
        code = getattr(getattr(e, "response", None), "status_code", 500)
        return jsonify({"error": f"Upstream HTTP {code}"}), code

    children = [c.get("data", {}) for c in data.get("data", {}).get("children", [])]
    fetched_count = len(children)

    kept = []
    for p in children:
        created_utc = p.get("created_utc")
        if created_utc is None:
            continue
        created_ms = int(created_utc * 1000)
        if created_ms >= cutoff_ms:
            kept.append({
                "id": p.get("id"),
                "subreddit": (p.get("subreddit") or "").strip().lower(),
                "title": p.get("title"),
                "author": p.get("author"),
                "created_utc": created_utc,
                "permalink": p.get("permalink"),
                "url": p.get("url"),
                "num_comments": p.get("num_comments", 0),
            })

    earliest_kept_ms = min((int(k["created_utc"] * 1000) for k in kept), default=None)

    return jsonify({
        "fetchedCount": fetched_count,
        "keptCount": len(kept),
        "earliestKeptMs": earliest_kept_ms,
        "cutoffMs": cutoff_ms,
        "posts": kept,
    })

#  /api/comments/<post_id> single post
@api_bp.get("/api/comments/<post_id>")
def api_comments(post_id: str):
    post_author = request.args.get("post_author")
    if not post_author:
        return jsonify({"error": "Missing required query param: post_author"}), 400

    try:
        cutoff_ms = int(request.args.get("cutoff_ms", CUTOFF_UTC_MS))
    except ValueError:
        cutoff_ms = CUTOFF_UTC_MS

    try:
        limit = max(1, min(int(request.args.get("limit", 500)), 500))
    except ValueError:
        limit = 500

    subreddit = (request.args.get("subreddit") or "").strip().lower()

    try:
        pair_weights, users, payload = process_one_post(
            post_id, post_author, limit, cutoff_ms, True, subreddit
        )
        if pair_weights is None:
            return jsonify({"error": payload.get("error", "unknown")}), 502

        cnt = payload["counters"]
        return jsonify({
            "post_id": post_id,
            "post_author": post_author,
            "cutoffMs": cutoff_ms,
            "comments_seen": cnt["comments_seen"],
            "comments_kept": cnt["comments_kept"],
            "unique_users": cnt["unique_users"],
            "unique_pairs": cnt["unique_pairs"],
            "total_interactions": cnt["total_interactions"],
            "pairWeights": pair_weights,
        })
    except requests.HTTPError as e:
        return jsonify({"error": f"Upstream HTTP {e.response.status_code}"}), e.response.status_code
    except Exception as e:
        return jsonify({"error": str(e)}), 500


#  /api/comments_batch POSTS to edges, NO profiles or portfolios)
@api_bp.post("/api/comments_batch")
def api_comments_batch():
    """
    Batch endpoint for App 1.

    Input (JSON):
      {
        "posts": [...],           # from /api/recent
        "max_posts": 60,          # optional
        "min_comments": 5,        # optional
        "limit": 500,             # per-post comment limit (optional)
        "skip_bots": true,        # optional
        "delay_ms": 0,            # optional
        "top_k": 25,              # optional, for top_pairs preview
        "concurrency": 5,         # optional
      }

    Output (JSON):
      {
        "cutoffMs": ...,
        "posts_seen": ...,
        "posts_processed": ...,
        "comments_seen": ...,
        "comments_kept": ...,
        "unique_users": ...,
        "unique_pairs": ...,
        "total_interactions": ...,
        "top_pairs": [...],
        "pairWeights": {...},
        "errors": [...],
        "concurrency": ...,
        "min_comments": ...,
        "prioritize_chatty": ...
      }
    """
    payload = request.get_json(silent=True) or {}
    posts = payload.get("posts") or []

    # --- global settings ---
    try:
        cutoff_ms = int(payload.get("cutoff_ms", CUTOFF_UTC_MS))
    except Exception:
        cutoff_ms = CUTOFF_UTC_MS

    try:
        per_post_limit = max(1, min(int(payload.get("limit", 500)), 500))
    except Exception:
        per_post_limit = 500

    max_posts = int(payload.get("max_posts", 10))
    skip_bots = bool(payload.get("skip_bots", True))
    delay_ms = int(payload.get("delay_ms", 0))
    top_k = int(payload.get("top_k", 25))
    concurrency = max(1, min(int(payload.get("concurrency", 5)), 16))
    min_comments = int(payload.get("min_comments", 1))
    prioritize_chatty = bool(payload.get("prioritize_chatty", True))

    #clean/filter posts
    cleaned = []
    for p in posts:
        pid = p.get("id")
        pauthor = p.get("author")
        subreddit = (p.get("subreddit") or "").strip().lower()
        ncom_raw = p.get("num_comments", -1)
        try:
            ncom = int(ncom_raw) if ncom_raw is not None else -1
        except Exception:
            ncom = -1

        if not pid or not pauthor:
            continue
        if ncom >= 0 and min_comments > 0 and ncom < min_comments:
            continue

        cleaned.append({
            "id": pid,
            "author": pauthor,
            "num_comments": max(ncom, 0),
            "subreddit": subreddit,
        })

    current_app.logger.info(
        "comments_batch cleaned posts by subreddit: %r",
        Counter(p.get("subreddit") for p in cleaned),
    )

    if prioritize_chatty:
        cleaned.sort(key=lambda x: x["num_comments"], reverse=True)

    posts_seen = len(cleaned)
    cleaned = cleaned[:max_posts]

    #aggregate over posts
    pair_totals: Dict[str, int] = {}
    users_total: Set[str] = set()
    errors: List[Dict] = []
    posts_processed = 0
    comments_seen_total = 0
    comments_kept_total = 0

    def handle_one_post(p):
        """Wrapper so we can reuse in both sequential and concurrent paths."""
        try:
            pair_weights, users, payload = process_one_post(
                p["id"],
                p["author"],
                per_post_limit,
                cutoff_ms,
                skip_bots,
                p.get("subreddit"),
            )
        except Exception as e:
            return None, None, {"error": str(e), "post_id": p["id"]}

        return pair_weights, users, payload

    if concurrency > 1 and cleaned:
        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            future_to_post = {
                ex.submit(handle_one_post, p): p for p in cleaned
            }
            for fut in as_completed(future_to_post):
                p = future_to_post[fut]
                pair_weights, users, payload = fut.result()

                # Error case
                if pair_weights is None or users is None:
                    errors.append(payload)
                    continue

                merge_pair_weights(pair_totals, pair_weights)
                users_total.update(users)

                cnt = payload.get("counters", {})
                comments_seen_total += cnt.get("comments_seen", 0)
                comments_kept_total += cnt.get("comments_kept", 0)
                posts_processed += 1
    else:
        for p in cleaned:
            pair_weights, users, payload = handle_one_post(p)

            if pair_weights is None or users is None:
                errors.append(payload)
                continue

            merge_pair_weights(pair_totals, pair_weights)
            users_total.update(users)

            cnt = payload.get("counters", {})
            comments_seen_total += cnt.get("comments_seen", 0)
            comments_kept_total += cnt.get("comments_kept", 0)
            posts_processed += 1

            if delay_ms > 0:
                sleep(delay_ms / 1000.0)

    #Some More Stats
    unique_users = len(users_total)
    unique_pairs = len(pair_totals)
    total_interactions = sum(pair_totals.values())

    top_pairs = sorted(
        pair_totals.items(), key=lambda kv: kv[1], reverse=True
    )[:top_k]
    top_pairs = [{"pair": k, "weight": v} for k, v in top_pairs]

    #Return a JSON response, even if empty
    return jsonify({
        "cutoffMs": cutoff_ms,
        "posts_seen": posts_seen,
        "posts_processed": posts_processed,
        "comments_seen": comments_seen_total,
        "comments_kept": comments_kept_total,
        "unique_users": unique_users,
        "unique_pairs": unique_pairs,
        "total_interactions": total_interactions,
        "top_pairs": top_pairs,
        "pairWeights": pair_totals,
        "errors": errors,
        "concurrency": concurrency,
        "min_comments": min_comments,
        "prioritize_chatty": prioritize_chatty,
    })
@api_bp.post("/api/graph_structures")
def api_graph_structures():
    """
    Take pairwise interaction counts and build basic graph structures
    (nodes, edges, adjacency, etc.) for App 1.
    """
    payload = request.get_json(silent=True) or {}

    # Accept either "pair_totals" (what the JS sends) or "pairWeights"
    pair_totals: Dict[str, int] = (
        payload.get("pair_totals")
        or payload.get("pairWeights")
        or {}
    )

    if not isinstance(pair_totals, dict) or not pair_totals:
        return jsonify({"error": "pair_totals (or pairWeights) dict is required"}), 400

    dense_max_n = int(payload.get("dense_max_n", 250))

    g = build_graph_structures(pair_totals, dense_max_n=dense_max_n)
    #g is expected to look like: {"n": ..., "m": ..., "nodes": [...], "edges": [...], "adjList": {...}, ...}
    return jsonify(g)


@api_bp.post("/api/graph_metrics")
def api_graph_metrics():
    """
    Compute graph-level metrics (components, bridge-like edges,
    betweenness centrality, etc.) from the interaction network.
    """
    payload = request.get_json(silent=True) or {}

    #Same key logic as above
    pair_totals: Dict[str, int] = (
        payload.get("pair_totals")
        or payload.get("pairWeights")
        or {}
    )

    if not isinstance(pair_totals, dict) or not pair_totals:
        return jsonify({"error": "pair_totals (or pairWeights) dict is required"}), 400

    min_w = int(payload.get("min_weight", 1))
    min_deg = int(payload.get("min_endpoint_degree", 1))
    qs = payload.get("quantiles") or [0.25, 0.75]
    top_k = int(payload.get("top_k_bridges", 25))

    result = graph_metrics(
        pair_totals,
        min_w=min_w,
        min_deg=min_deg,
        qs=qs,
        top_k=top_k,
    )
    return jsonify(result)

@api_bp.post("/api/graph_nx")
def api_graph_nx_route():
    payload = request.get_json(silent=True) or {}
    edges = payload.get("edges", [])
    n = int(payload.get("n", 0))
    res = graph_nx(edges, n)
    return jsonify(res)