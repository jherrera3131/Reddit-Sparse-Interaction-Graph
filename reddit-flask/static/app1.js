//app1.js

const AppState = {
    selectedSubs: [],
    posts: [],
    pairTotals: {}, 
    graphStruct: null, 
    graphMetrics: null,
  };
  
  //Getch JSON with error handling
  async function fetchJSON(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    if (!res.ok) {
      const text = await res.text();
      throw new Error(`HTTP ${res.status}: ${text}`);
    }
    return res.json();
  }
  
  //Load posts
  
  async function onLoadPostsClick() {
    const subsInput = document.getElementById("subreddits-input").value;
    const postsPerSub = parseInt(
      document.getElementById("posts-per-sub-input").value,
      10
    );
    const statusEl = document.getElementById("load-posts-status");
  
    const subs = subsInput
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
  
    if (subs.length === 0) {
      statusEl.textContent = "Enter at least one subreddit.";
      return;
    }
  
    statusEl.textContent = "Loading posts...";
    disableButtonsDuringLoad(true);
  
    AppState.selectedSubs = subs;
    AppState.posts = [];
  
    try {
      //Call /api/recent for subreddits and merge them
      for (const sub of subs) {
        const data = await fetchJSON(
          `/api/recent?subreddit=${encodeURIComponent(
            sub
          )}&limit=${encodeURIComponent(postsPerSub)}`
        );
  
        const posts = data.posts || [];
        for (const p of posts) {
          p.subreddit = p.subreddit || sub;
        }
        AppState.posts.push(...posts);
      }
  
      renderPostsTable();
      statusEl.textContent = `Loaded ${AppState.posts.length} posts.`;
      document.getElementById("btn-build-network").disabled =
        AppState.posts.length === 0;
    } catch (err) {
      console.error(err);
      statusEl.textContent = "Error loading posts. Check console.";
    } finally {
      disableButtonsDuringLoad(false);
    }
  }
  
  function formatUtcMMDDYYYY_HHMM(tsSeconds) {
    if (!tsSeconds) return "–";
    const d = new Date(tsSeconds * 1000);
  
    const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(d.getUTCDate()).padStart(2, "0");
    const yyyy = d.getUTCFullYear();
  
    const HH = String(d.getUTCHours()).padStart(2, "0");
    const MM = String(d.getUTCMinutes()).padStart(2, "0");
  
    return `${mm}/${dd}/${yyyy} ${HH}:${MM}`;
  }
  
  function renderPostsTable() {
    const posts = AppState.posts;
    const body = document.getElementById("posts-table-body");
    const wrapper = document.getElementById("posts-table-wrapper");
    const summary = document.getElementById("posts-summary");
  
    body.innerHTML = "";
  
    if (!posts.length) {
      wrapper.classList.add("hidden");
      summary.classList.add("hidden");
      return;
    }
  
    //Stat Summaries
    document.getElementById("posts-count").textContent = posts.length;
    const subsSet = new Set(posts.map((p) => p.subreddit));
    document.getElementById("posts-subs-count").textContent = subsSet.size;
    summary.classList.remove("hidden");
  
    const maxRows = 100;
    posts.slice(0, maxRows).forEach((p) => {
      const tr = document.createElement("tr");
      const date = formatUtcMMDDYYYY_HHMM(p.created_utc);
  
      tr.innerHTML = `
        <td>r/${p.subreddit || ""}</td>
        <td>${(p.title || "").slice(0, 90)}</td>
        <td>${p.author || "–"}</td>
        <td>${p.num_comments ?? "0"}</td>
        <td>${date}</td>
      `;
      body.appendChild(tr);
    });
  
    wrapper.classList.remove("hidden");
  }
  
  //Interaction network
  
  async function onBuildNetworkClick() {
    if (!AppState.posts.length) return;
  
    const maxPosts = parseInt(
      document.getElementById("max-posts-input").value,
      10
    );
    const minComments = parseInt(
      document.getElementById("min-comments-input").value,
      10
    );
  
    //Input may or may not exist, handle carefully.
    const maxProfileEl = document.getElementById("max-profile-users-input");
    let maxProfileUsers = 0;
    let enrichProfiles = false;
  
    if (maxProfileEl) {
      maxProfileUsers = parseInt(maxProfileEl.value || "0", 10);
      if (!Number.isFinite(maxProfileUsers) || maxProfileUsers < 0) {
        maxProfileUsers = 0;
      }
      enrichProfiles = maxProfileUsers > 0;
    }
  
    const statusEl = document.getElementById("build-network-status");
    statusEl.textContent = "Building network...";
    disableButtonsDuringLoad(true);
  
    const payload = {
      seed_subs: AppState.selectedSubs,
      posts: AppState.posts,
      max_posts: maxPosts,
      min_comments: minComments,
    };
  
    //Include enrichment knobs if the field exists
    if (maxProfileEl) {
      payload.enrich_user_profiles = enrichProfiles;
      payload.max_profile_users = maxProfileUsers;
    } else {
      payload.enrich_user_profiles = false;
    }
  
    try {
      const data = await fetchJSON("/api/comments_batch", {
        method: "POST",
        body: JSON.stringify(payload),
      });
  
      //Match backend field names
      AppState.pairTotals =
        data.pairWeights || data.pair_totals || data.pairTotals || {};
      AppState.edgeFeatures =
        data.edgeFeatures || data.edge_features || [];
      AppState.correlationR =
        data.pearson_weight_vs_mutualSubs ??
        data.pearson_r ??
        data.pearsonR ??
        null;
  
      document.getElementById("metric-posts-processed").textContent =
        data.posts_processed ?? data.posts_seen ?? "–";
      document.getElementById("metric-comments-kept").textContent =
        data.comments_kept ?? "–";
      document.getElementById("metric-users").textContent =
        data.unique_users ?? "–";
      document.getElementById("metric-pairs").textContent =
        data.unique_pairs ?? Object.keys(AppState.pairTotals).length;
  
      document.getElementById("network-summary").classList.remove("hidden");
  
      renderTopPairs();
  
      statusEl.textContent = "Network built.";
  
      document.getElementById("btn-analyze-graph").disabled = false;
      document.getElementById("btn-download-nodes").disabled = false;
      document.getElementById("btn-download-edges").disabled = false;
    } catch (err) {
      console.error(err);
      statusEl.textContent = "Error building network. Check console.";
    } finally {
      disableButtonsDuringLoad(false);
    }
  }
  
  function renderTopPairs() {
    const tbody = document.getElementById("top-pairs-body");
    const wrapper = document.getElementById("top-pairs-wrapper");
  
    if (!tbody || !wrapper) return;
  
    tbody.innerHTML = "";
  
    const entries = Object.entries(AppState.pairTotals || {});
    if (!entries.length) {
      wrapper.classList.add("hidden");
      return;
    }
  
    entries
    // sort by weight descending
      .sort((a, b) => b[1] - a[1])
      // top 20 pairs
      .slice(0, 20)            
      .forEach(([key, w]) => {
        const [a, bUser] = key.split("|");
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${a}</td>
          <td>${bUser}</td>
          <td>${w}</td>
        `;
        tbody.appendChild(tr);
      });
  
    wrapper.classList.remove("hidden");
  }
  
//Graph structure

async function onAnalyzeGraphClick() {
    if (!Object.keys(AppState.pairTotals).length) return;
    const statusEl = document.getElementById("graph-status");
    statusEl.textContent = "Analyzing network...";
    disableButtonsDuringLoad(true);
  
    try {
      //Graph structure: nodes, edges, adjacency
      const graphStruct = await fetchJSON("/api/graph_structures", {
        method: "POST",
        body: JSON.stringify({
          //matches routes.py
          pairWeights: AppState.pairTotals,
          dense_max_n: 250,
        }),
      });
      AppState.graphStruct = graphStruct;
  
      //Tie-strength & bridge metrics
      const gm = await fetchJSON("/api/graph_metrics", {
        method: "POST",
        body: JSON.stringify({
          pairWeights: AppState.pairTotals,
          min_weight: 1,
          min_endpoint_degree: 1,
          quantiles: [0.25, 0.75],
          top_k: 25,
        }),
      });
  
      //NetworkX metrics
      //Components, clustering, centrality
      const nx = await fetchJSON("/api/graph_nx", {
        method: "POST",
        body: JSON.stringify({
          edges: graphStruct.edges,
          n: graphStruct.n,
        }),
      });
  
      const combinedMetrics = {
        //From graph_metrics
        stats: gm.stats,
        top_bridge_like: gm.top_bridge_like,
  
        //From graph_nx
        components: nx.components,
        largest_component_size: nx.largest_component,
        avg_clustering: nx.avg_clustering,
        top_betweenness: nx.top_betweenness,
      };
  
      AppState.graphMetrics = combinedMetrics;
  
      renderGraphSummary(graphStruct, combinedMetrics);
      renderGraphExtras(graphStruct, combinedMetrics);

  
      statusEl.textContent = "Network analysis complete.";
    } catch (err) {
      console.error(err);
      statusEl.textContent = "Error analyzing network. Check console.";
    } finally {
      disableButtonsDuringLoad(false);
    }
  }
  
      
  
  function renderGraphSummary(struct, metrics) {
    const nodes = struct.n ?? (struct.nodes || []).length;
    const edges = struct.m ?? (struct.edges || []).length;
  
    document.getElementById("metric-nodes").textContent = nodes;
    document.getElementById("metric-edges").textContent = edges;
    document.getElementById("metric-components").textContent =
      metrics.components ?? "–";
    document.getElementById("metric-largest-component").textContent =
      metrics.largest_component_size ?? "–";
  
    document.getElementById("graph-summary").classList.remove("hidden");
  }
  
  function renderGraphExtras(struct, metrics) {
    //Bridge-like edges (top_bridge_like)
    const bridges = metrics.top_bridge_like || [];
    const bridgesBody = document.getElementById("bridges-body");
    bridgesBody.innerHTML = "";
  
    if (bridges.length) {
      bridges.slice(0, 20).forEach((e) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${e.u}</td>
          <td>${e.v}</td>
          <td>${e.weight}</td>
          <td>${e.overlap !== undefined ? e.overlap.toFixed(2) : "–"}</td>
        `;
        bridgesBody.appendChild(tr);
      });
      document.getElementById("graph-bridges").classList.remove("hidden");
    }
  
    //Betweenness centrality
    const cent = metrics.top_betweenness || [];
    const centBody = document.getElementById("centrality-body");
    centBody.innerHTML = "";
  
    if (cent.length) {
      //Build id ->map from struct.nodes
      const idToName = new Map();
      (struct.nodes || []).forEach((n) => {
        idToName.set(n.id, n.name);
      });
  
      cent.slice(0, 20).forEach((c) => {
        const user = idToName.get(c.id) ?? c.id;
        const value = c.score;
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${user}</td>
          <td>${value.toFixed(4)}</td>
        `;
        centBody.appendChild(tr);
      });
  
      document.getElementById("graph-centrality").classList.remove("hidden");
    }
  }
  
  
  //CSV downloads
  
  function onDownloadNodesClick() {
    if (!AppState.graphStruct || !AppState.graphStruct.nodes) return;
    const rows = [["id", "name", "degree", "weighted_degree"]];
  
    AppState.graphStruct.nodes.forEach((n) => {
      rows.push([n.id, n.name, n.degree ?? "", n.wdegree ?? ""]);
    });
  
    downloadCSV(rows, "nodes.csv");
  }
  
  function onDownloadEdgesClick() {
    if (!AppState.graphStruct || !AppState.graphStruct.edges) return;
    const rows = [["source", "target", "weight"]];
  
    AppState.graphStruct.edges.forEach((e) => {
      rows.push([e.i, e.j, e.w ?? ""]);
    });
  
    downloadCSV(rows, "edges.csv");
  }
  
  
  function downloadCSV(rows, filename) {
    const csv = rows.map((r) => r.join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }
  
  //Utility stuff
  
  function disableButtonsDuringLoad(isLoading) {
    const ids = [
      "btn-load-posts",
      "btn-build-network",
      "btn-analyze-graph",
      "btn-download-nodes",
      "btn-download-edges",
    ];
    ids.forEach((id) => {
      const btn = document.getElementById(id);
      if (!btn) return;
      if (isLoading) {
        btn.dataset._prevDisabled = btn.disabled ? "1" : "0";
        btn.disabled = true;
      } else {
        if (btn.dataset._prevDisabled === "0") {
          btn.disabled = false;
        }
      }
    });
  }
  
  //For Init
  
  function setupEventHandlers() {
    document
      .getElementById("btn-load-posts")
      .addEventListener("click", onLoadPostsClick);
    document
      .getElementById("btn-build-network")
      .addEventListener("click", onBuildNetworkClick);
    document
      .getElementById("btn-analyze-graph")
      .addEventListener("click", onAnalyzeGraphClick);
  
    document
      .getElementById("btn-download-nodes")
      .addEventListener("click", onDownloadNodesClick);
    document
      .getElementById("btn-download-edges")
      .addEventListener("click", onDownloadEdgesClick);
  }
  
  document.addEventListener("DOMContentLoaded", () => {
    setupEventHandlers();
  });
  