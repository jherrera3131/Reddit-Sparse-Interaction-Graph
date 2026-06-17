#        run_correlation.py
from typing import Dict, Set, List, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import sqrt
import json
import csv
import time

from config import CUTOFF_UTC_MS
from reddit_logic import fetch_recent_new, process_one_post, merge_pair_weights, get_user_recent_subs

#SETTINGS 
SUBS = ["depression", "Anxiety", "relationshipw"]     
POSTS_PER_SUB = 60                          
PER_POST_COMMENT_LIMIT = 500                
CONCURRENCY = 6                             
MIN_COMMENTS_PER_POST = 0                   
CUTOFF_MS = CUTOFF_UTC_MS                   
OUT_CSV = "edge_features.csv"              

def pearson(xs: List[float], ys: List[float]) -> float:
    """Simple Pearson r with zero-variance guard."""
    n = len(xs)
    if n == 0: return float("nan")
    mx = sum(xs)/n; my = sum(ys)/n
    num = sum((x-mx)*(y-my) for x,y in zip(xs,ys))
    denx = sqrt(sum((x-mx)**2 for x in xs))
    deny = sqrt(sum((y-my)**2 for y in ys))
    return num/(denx*deny) if denx>0 and deny>0 else float("nan")

def enrich_user_subs(user_subs_total, users, max_users=300, per_user_limit=100, max_workers=8):
    """Merge each user's recent comment subreddits into user_subs_total."""
    users = [u for u in set(users) | set(user_subs_total.keys()) if u]
    users = users[:max_users]
    cache = {}

    def one(u):
        u = u.strip().lower()
        if not u: 
            return u, set()
        if u in cache:
            return u, cache[u]
        subs = get_user_recent_subs(u, limit=per_user_limit)
        cache[u] = subs
        return u, subs

    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(users)))) as ex:
        futs = [ex.submit(one, u) for u in users]
        for fut in as_completed(futs):
            u, subs = fut.result()
            if u and subs:
                user_subs_total.setdefault(u, set()).update(subs)

def main():
    t0 = time.time()

    #Collect posts from multiple subreddits
    all_posts = []
    for sub in SUBS:
        raw = fetch_recent_new(sub, limit=POSTS_PER_SUB)
        children = [c.get("data", {}) for c in raw.get("data", {}).get("children", [])]
        #keep within cutoff and include subreddit name
        for p in children:
            created_utc = p.get("created_utc")
            if created_utc is None: 
                continue
            if int(created_utc*1000) >= CUTOFF_MS:
                all_posts.append({
                    "id": p.get("id"),
                    "author": p.get("author"),
                    "num_comments": int(p.get("num_comments", 0) or 0),
                    "subreddit": p.get("subreddit") or sub
                })

    #filter for chatty posts
    if MIN_COMMENTS_PER_POST > 0:
        all_posts = [p for p in all_posts if p["num_comments"] >= MIN_COMMENTS_PER_POST]

    #Process posts and merge pair weights + build user subreddits
    pair_totals: Dict[str,int] = {}
    #user to set of subs seen
    user_subs: Dict[str, Set[str]] = {} 

    def update_user_subs(users: Set[str], sub: str):
        for u in users:
            u = u.lower()
            s = user_subs.get(u)
            if s is None:
                user_subs[u] = {sub}
            else:
                s.add(sub)

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futs = { ex.submit(process_one_post, p["id"], p["author"], PER_POST_COMMENT_LIMIT, CUTOFF_MS, True): p
                 for p in all_posts }
        for fut in as_completed(futs):
            p = futs[fut]
            pair_weights, users, counters_or_err = fut.result()
            if pair_weights is None:
                #log error  if no work
                continue
            merge_pair_weights(pair_totals, pair_weights)
            #mark every user saw in this post as having appeared in this subreddit
            update_user_subs(users, p["subreddit"])

    all_users = set()
    for key in pair_totals.keys():
        a, b = key.split("|", 1)
        all_users.add(a); all_users.add(b)
    enrich_user_subs(user_subs, all_users, max_users=300, per_user_limit=100, max_workers=8)

    #Build edge features (weight, mutual_subs)
    rows: List[Tuple[str,str,int,int]] = []
    xs: List[float] = []  #mutual_subs
    ys: List[float] = []  #weight

    for key, w in pair_totals.items():
        a, b = key.split("|", 1)
        subs_a = user_subs.get(a, set())
        subs_b = user_subs.get(b, set())
        mutual = len(subs_a & subs_b)
        rows.append((a, b, int(w), int(mutual)))
        xs.append(float(mutual))
        ys.append(float(w))

    r = pearson(xs, ys)

    #Save CSV for plotting
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        wtr = csv.writer(f)
        wtr.writerow(["u","v","weight","mutual_subs"])
        wtr.writerows(rows)

    #The smmall summary
    summary = {
        "subs": SUBS,
        "window_cutoff_ms": CUTOFF_MS,
        "posts_considered": len(all_posts),
        "unique_edges": len(rows),
        "unique_users": len(user_subs),
        "pearson_r_weight_mutualSubs": r
    }
    print(json.dumps(summary, indent=2))
    print(f"Saved edge features → {OUT_CSV}")
    print(f"Done in {time.time()-t0:.1f}s.")

if __name__ == "__main__":
    main()
