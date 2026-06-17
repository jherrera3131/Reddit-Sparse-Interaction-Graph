from typing import Dict, List, Tuple, Set
from collections import defaultdict
import networkx as nx
from math import sqrt
from typing import Iterable
#Structure

def index_users_from_pairs(pair_weights: Dict[str, int]) -> Tuple[Dict[str, int], List[str]]:
    users: Set[str] = set()
    for key in pair_weights.keys():
        a, b = key.split("|", 1)
        users.add(a); users.add(b)
    names = sorted(users)
    index = {name: i for i, name in enumerate(names)}
    return index, names

def adj_list_and_edges(pair_weights: Dict[str, int], index: Dict[str, int]):
    n = len(index)
    adj: List[Dict[int, int]] = [dict() for _ in range(n)]
    edges: List[Tuple[int, int, int]] = []
    for key, w in pair_weights.items():
        a, b = key.split("|", 1)
        i, j = index[a], index[b]
        w = int(w)
        if i == j:
            continue
        adj[i][j] = adj[i].get(j, 0) + w
        adj[j][i] = adj[j].get(i, 0) + w
        ii, jj = (i, j) if i < j else (j, i)
        edges.append((ii, jj, w))
    return adj, edges

def build_graph_structures(pair_weights: Dict[str, int], dense_max_n: int = 250) -> dict:
    index, names = index_users_from_pairs(pair_weights)
    adj, edges_tuples = adj_list_and_edges(pair_weights, index)

    nodes = []
    for i, name in enumerate(names):
        deg = len(adj[i])
        wdeg = sum(adj[i].values())
        nodes.append({"id": i, "name": name, "degree": deg, "wdegree": wdeg})

    edges = [{"i": i, "j": j, "w": w} for (i, j, w) in edges_tuples]

    adj_list = []
    for i in range(len(names)):
        nbrs = [{"j": j, "w": w} for j, w in adj[i].items()]
        nbrs.sort(key=lambda x: (-x["w"], x["j"]))
        adj_list.append(nbrs)

    matrix = None
    n = len(names)
    if n <= dense_max_n:
        matrix = [[0]*n for _ in range(n)]
        for i, j, w in edges_tuples:
            matrix[i][j] = w
            matrix[j][i] = w

    return {
        "n": n,
        "m": len(edges),
        "nodes": nodes,
        "index": index,
        "adjList": adj_list,
        "edges": edges,
        "matrix": matrix,
    }

#My Metrics

def _build_graph_from_pairs(pair_weights: Dict[str, int]):
    adj: Dict[str, Set[str]] = defaultdict(set)
    wdeg: Dict[str, int] = defaultdict(int)
    for key, w in pair_weights.items():
        a, b = key.split("|", 1)
        w = int(w)
        adj[a].add(b); adj[b].add(a)
        wdeg[a] += w;  wdeg[b] += w
    return adj, wdeg

def _percentiles(sorted_vals: List[int], ps: List[float]) -> List[int]:
    if not sorted_vals:
        return [0 for _ in ps]
    n = len(sorted_vals)
    out = []
    for p in ps:
        idx = int(round((n - 1) * p))
        out.append(sorted_vals[idx])
    return out

def _edge_overlap(u: str, v: str, adj: Dict[str, Set[str]]) -> float:
    nu = set(adj.get(u, set()))
    nv = set(adj.get(v, set()))
    nu.discard(v); nv.discard(u)
    inter = nu & nv
    union = nu | nv
    return (len(inter) / len(union)) if len(union) > 0 else 0.0

def graph_metrics(pair_weights: Dict[str, int], min_w: int, min_deg: int, qs: List[float], top_k: int) -> dict:
    adj, wdeg = _build_graph_from_pairs(pair_weights)
    nodes = sorted(adj.keys())
    degree = {u: len(adj[u]) for u in nodes}

    weights = sorted(int(w) for w in pair_weights.values() if int(w) >= min_w)
    q25, q75 = _percentiles(weights, qs) if len(qs) == 2 else _percentiles(weights, [0.25, 0.75])

    def tie_class(w: int) -> str:
        if w >= q75: return "strong"
        if w <= q25: return "weak"
        return "medium"

    edges_summary = []
    weak_count = strong_count = 0
    local_bridge_candidates = 0
    nontrivial_bridge_like = 0

    for key, w in pair_weights.items():
        w = int(w)
        if w < min_w:
            continue
        u, v = key.split("|", 1)
        ov = _edge_overlap(u, v, adj)
        cls = tie_class(w)
        if cls == "weak":   weak_count += 1
        if cls == "strong": strong_count += 1

        if ov == 0.0:
            local_bridge_candidates += 1
            if min(degree.get(u, 0), degree.get(v, 0)) >= min_deg:
                nontrivial_bridge_like += 1

        edges_summary.append({
            "u": u, "v": v, "weight": w, "overlap": ov,
            "class": cls, "deg_u": degree.get(u, 0), "deg_v": degree.get(v, 0)
        })

    edges_summary.sort(key=lambda e: (e["overlap"], -min(e["deg_u"], e["deg_v"]), -e["weight"]))
    top_bridge_like = edges_summary[:top_k]

    stats = {
        "nodes": len(nodes),
        "edges": len([1 for w in pair_weights.values() if int(w) >= min_w]),
        "min_weight": min_w,
        "q25_weight": q25,
        "q75_weight": q75,
        "weak_edges": weak_count,
        "strong_edges": strong_count,
        "local_bridge_candidates": local_bridge_candidates,
        "nontrivial_bridge_like": nontrivial_bridge_like,
        "avg_overlap": (sum(e["overlap"] for e in edges_summary) / max(len(edges_summary), 1)),
        "avg_degree": (sum(degree.values()) / max(len(nodes), 1)),
        "avg_weighted_degree": (sum(wdeg.values()) / max(len(nodes), 1)),
    }
    return {"stats": stats, "top_bridge_like": top_bridge_like}

#Netowrkx
def graph_nx(edges: List[dict], n: int) -> dict:
    G = nx.Graph()
    G.add_nodes_from(range(n))
    for e in edges:
        G.add_edge(e["i"], e["j"], weight=int(e.get("w", 1)))
    comps = list(nx.connected_components(G))
    cc_count = len(comps)
    largest_cc = max((len(c) for c in comps), default=0)
    clustering = nx.average_clustering(G)
    k = 100 if n > 400 else None
    btw = nx.betweenness_centrality(G, k=k, seed=42) if k else nx.betweenness_centrality(G)
    top_btw = sorted(btw.items(), key=lambda kv: kv[1], reverse=True)[:10]
    return {
        "components": cc_count,
        "largest_component": largest_cc,
        "avg_clustering": clustering,
        "top_betweenness": [{"id": i, "score": s} for i, s in top_btw],
    }

def edge_features(pair_weights: Dict[str,int], user_subs: Dict[str,set]) -> list[dict]:
    rows = []
    for key, w in pair_weights.items():
        a, b = key.split("|", 1)
        sa = user_subs.get(a, set())
        sb = user_subs.get(b, set())
        mutual = len(sa & sb)
        rows.append({"u": a, "v": b, "weight": int(w), "mutual_subs": int(mutual)})
    return rows

def pearson(xs: Iterable[float], ys: Iterable[float]) -> float | None:
    xs = list(xs); ys = list(ys)
    n = len(xs)
    if n == 0 or n != len(ys): return None
    mx = sum(xs)/n; my = sum(ys)/n
    num = sum((x-mx)*(y-my) for x,y in zip(xs,ys))
    denx = sqrt(sum((x-mx)**2 for x in xs))
    deny = sqrt(sum((y-my)**2 for y in ys))
    return (num/(denx*deny)) if denx>0 and deny>0 else None