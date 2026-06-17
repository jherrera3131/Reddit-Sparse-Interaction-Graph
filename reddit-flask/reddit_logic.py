from typing import Dict, List, Tuple, Set, Optional
from time import sleep
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

from config import DELETED_NAMES, BOT_SUFFIX
from reddit_client import get_json_with_retries

#Network calls
def fetch_user_recent_comments(username: str, limit: int = 100) -> dict:
    #Reddit returns user listings; comment subreddits are in each child's data.subreddit
    url = f"https://oauth.reddit.com/user/{username}/comments"
    #limit max 100 per page
    return get_json_with_retries(url, params={"limit": str(min(limit, 100))}, timeout=15)

def get_user_recent_subs(username: str, limit: int = 100) -> Set[str]:
    """Return a LOWERCASED set of recent comment subreddits for this user."""
    try:
        data = fetch_user_recent_comments(username, limit=limit)
        children = (data.get("data", {}) or {}).get("children", []) or []
        subs = set()
        for ch in children:
            d = ch.get("data", {}) or {}
            sr = d.get("subreddit")
            if isinstance(sr, str) and sr.strip():
                subs.add(sr.strip().lower())
        return subs
    except requests.HTTPError as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        #backoff on 429 is handled upstream in get_json_with_retries
        if code == 429:
            sleep(1.0)
        return set()
    except Exception:
        return set()

def fetch_recent_new(subreddit: str, limit: int = 100) -> dict:
    url = f"https://oauth.reddit.com/r/{subreddit}/hot"
    return get_json_with_retries(url, params={"limit": limit}, timeout=15)

def fetch_post_comments(post_id: str, limit: int = 500) -> List[dict]:
    url = f"https://oauth.reddit.com/comments/{post_id}"
    return get_json_with_retries(url, params={"limit": str(limit)}, timeout=25)

#Comment flattening + pairs

def flatten_comments_tree(listing: dict) -> Tuple[List[dict], Dict[str, dict]]:
    """
    Returns:
      flat list of comment dicts (t1 only; ignores 'more')
      commentsById: { comment_id: {author, parent_id, created_utc} }
    """
    flat: List[dict] = []
    by_id: Dict[str, dict] = {}

    def visit_children(children):
        if not isinstance(children, list):
            return
        for child in children:
            if child.get("kind") == "more":
                continue
            if child.get("kind") != "t1":
                continue
            data = child.get("data", {})
            cid = data.get("id")
            if not cid:
                continue
            c = {
                "id": cid,
                "author": data.get("author"),
                "created_utc": data.get("created_utc"),
                "parent_id": data.get("parent_id"),
                "link_id": data.get("link_id"),
            }
            flat.append(c)
            by_id[cid] = {
                "author": c["author"],
                "parent_id": c["parent_id"],
                "created_utc": c["created_utc"],
            }
            replies = data.get("replies")
            if isinstance(replies, dict):
                visit_children(replies.get("data", {}).get("children", []))

    visit_children(listing.get("data", {}).get("children", []))
    return flat, by_id

def build_pairs_for_post(
    post_author: str,
    comments_flat: List[dict],
    comments_by_id: Dict[str, dict],
    cutoff_ms: int,
    skip_bots: bool = True
) -> Tuple[Dict[str, int], Set[str], Dict[str, int]]:
    pair_weights: Dict[str, int] = {}
    users: Set[str] = set()
    comments_seen = 0
    comments_kept = 0

    def is_deleted_or_bot(name: Optional[str]) -> bool:
        if name in DELETED_NAMES:
            return True
        if not name:
            return True
        if skip_bots:
            lower = name.lower()
            if lower == "automoderator" or lower.endswith(BOT_SUFFIX):
                return True
        return False

    for c in comments_flat:
        comments_seen += 1
        author = c.get("author")
        if is_deleted_or_bot(author):
            continue

        created_utc = c.get("created_utc")
        if created_utc is None:
            continue
        created_ms = int(created_utc * 1000)
        if created_ms < cutoff_ms:
            continue

        parent_id = c.get("parent_id", "")
        parent_author = None
        if parent_id.startswith("t3_"):
            parent_author = post_author
        elif parent_id.startswith("t1_"):
            parent = comments_by_id.get(parent_id[3:])
            parent_author = parent.get("author") if parent else None

        if not parent_author or is_deleted_or_bot(parent_author):
            continue
        if parent_author == author:
            continue 

        a = author.lower()
        b = parent_author.lower()
        key = f"{a}|{b}" if a < b else f"{b}|{a}"
        pair_weights[key] = pair_weights.get(key, 0) + 1

        users.add(a); users.add(b)
        comments_kept += 1

    counters = {
        "comments_seen": comments_seen,
        "comments_kept": comments_kept,
        "unique_users": len(users),
        "unique_pairs": len(pair_weights),
        "total_interactions": sum(pair_weights.values()),
    }
    return pair_weights, users, counters

def merge_pair_weights(dst: Dict[str, int], src: Dict[str, int]) -> None:
    for k, v in src.items():
        dst[k] = dst.get(k, 0) + int(v)

def process_one_post(pid: str, pauthor: str, per_post_limit: int, cutoff_ms: int,
                     skip_bots: bool, subreddit: str | None = None):
    tries = 0

    def is_deleted_or_bot(name: Optional[str]) -> bool:
        if not name or name in DELETED_NAMES:
            return True
        if skip_bots:
            lower = name.lower()
            if lower == "automoderator" or lower.endswith(BOT_SUFFIX):
                return True
        return False

    while True:
        try:
            raw = fetch_post_comments(pid, limit=per_post_limit)
            if not isinstance(raw, list) or len(raw) < 2:
                return None, None, {"error": "unexpected comments payload"}

            comments_listing = raw[1]
            flat, by_id = flatten_comments_tree(comments_listing)

            #Build pairs like before
            pair_weights, users, counters = build_pairs_for_post(
                post_author=pauthor,
                comments_flat=flat,
                comments_by_id=by_id,
                cutoff_ms=cutoff_ms,
                skip_bots=skip_bots,
            )

            #Collect all non-bot commenters seen after cutoff
            all_authors: Set[str] = set()
            for c in flat:
                author = c.get("author")
                if is_deleted_or_bot(author):
                    continue
                cu = c.get("created_utc")
                if cu is None or int(cu * 1000) < cutoff_ms:
                    continue
                all_authors.add(author.lower())

            #Include post author
            if pauthor and not is_deleted_or_bot(pauthor):
                all_authors.add(pauthor.lower())

            #Build per-post user for subs for every commenter (not only edge endpoints)
            user_subs = {}
            if subreddit:
                sub = subreddit.lower()
                for u in all_authors:
                    user_subs.setdefault(u, set()).add(sub)

            return (pair_weights, users, {"counters": counters, "user_subs": user_subs})
        except requests.HTTPError as e:
            code = getattr(e.response, "status_code", None)
            if code == 429 and tries == 0:
                sleep(1.2); tries += 1; continue
            return None, None, {"error": f"HTTP {code or 'error'}"}
        except Exception as e:
            return None, None, {"error": str(e)}
