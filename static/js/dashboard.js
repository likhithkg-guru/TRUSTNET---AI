(function () {
  const { api } = window.TN, el = document.getElementById("mini-graph");
  if (!el || typeof cytoscape === "undefined") return;
  const C = { incident: "#22d3ee", phone: "#34d399", upi: "#a78bfa", url: "#fb923c", txn_ref: "#fbbf24", qr: "#f472b6", email: "#60a5fa" };
  api("/api/graph/data").then((d) => {
    if (!d.nodes.length) { el.innerHTML = '<div class="empty" style="margin:2rem">No shared identifiers yet.</div>'; return; }
    const cy = cytoscape({ container: el, userZoomingEnabled: false, userPanningEnabled: false, boxSelectionEnabled: false,
      elements: [...d.nodes.map((n) => ({ data: { id: n.id, label: n.label, type: n.type } })), ...d.edges.filter((e) => e.kind === "has").map((e) => ({ data: e }))],
      style: [{ selector: "node", style: { "background-color": (n) => C[n.data("type")] || "#94a3b8", width: 12, height: 12, "border-width": 1, "border-color": "#0a1226" } },
        { selector: 'node[type="incident"]', style: { width: 20, height: 20 } },
        { selector: "edge", style: { width: 1, "line-color": "#3b82f6", opacity: 0.45, "curve-style": "haystack" } }],
      layout: { name: "cose", animate: false, nodeRepulsion: 6000, idealEdgeLength: 55, randomize: false } });
    cy.on("tap", () => (location.href = "/graph"));
  }).catch(() => {});
})();
