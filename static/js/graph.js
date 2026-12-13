(function () {
  const { api, esc, toast } = window.TN;
  const COLORS = { incident: "#22d3ee", phone: "#34d399", upi: "#a78bfa", url: "#fb923c", txn_ref: "#fbbf24", qr: "#f472b6", email: "#60a5fa", evidence: "#94a3b8" };
  const SHAPES = { incident: "ellipse", phone: "round-rectangle", upi: "hexagon", url: "diamond", txn_ref: "tag", qr: "rectangle", email: "pentagon", evidence: "barrel" };
  const NAMES = { incident: "Incident", phone: "Phone number", upi: "UPI ID", url: "URL / domain", txn_ref: "Transaction ref", qr: "QR payload", email: "Email", evidence: "Evidence" };
  const $ = (id) => document.getElementById(id);
  let cy, data, selected = null, pathMsgTimer, collapsed = new Set(), view3d = false;

  const q = () => ({ single: $("g-single").checked, evid: $("g-evid").checked });
  async function load() {
    const { single, evid } = q();
    $("g-msg").style.display = "block"; $("g-msg").textContent = "Loading network…";
    try { data = await api(`/api/graph/data?all=${single ? 1 : 0}&evidence=${evid ? 1 : 0}`); }
    catch (e) { $("g-msg").textContent = e.message; toast(e.message, "err"); return; }
    $("g-msg").style.display = "none";
    const s = data.stats; $("graph-stats").textContent = `${s.incident_nodes} cases · ${s.identifier_nodes} identifiers · ${s.edges} connections · ${s.clusters} cluster(s)`;
    const sel = $("g-cat"), cur = sel.value; sel.innerHTML = '<option value="">All</option>' + data.categories.map((c) => `<option ${c === cur ? "selected" : ""}>${esc(c)}</option>`).join("");
    const types = [...new Set(data.nodes.map((n) => n.type))].filter((t) => t !== "incident" && t !== "evidence");
    $("g-types").innerHTML = types.map((t) => `<label style="margin:0;display:flex;gap:.3rem;align-items:center"><input type="checkbox" class="g-type" value="${t}" checked><i class="dot" style="background:${COLORS[t]}"></i>${NAMES[t]}</label>`).join("");
    document.querySelectorAll(".g-type").forEach((c) => c.addEventListener("change", applyFilters));
    $("g-legend").innerHTML = ["incident", ...types, ...(evid ? ["evidence"] : [])].map((t) => `<span><i class="dot" style="background:${COLORS[t]}"></i>${NAMES[t]}</span>`).join("") + '<span style="color:#22d3ee">┅ case-to-case link</span>';
    build(); renderIntel(data.intelligence);
    if (!data.nodes.length) { $("g-msg").style.display = "block"; $("g-msg").textContent = "No shared identifiers yet. Seed the demo data or register cases that share an identifier."; }
  }

  function label(n) { return $("g-mask").checked && (n.type === "phone" || n.type === "upi") ? n.masked : n.label; }
  function build() {
    if (cy) cy.destroy();
    collapsed.clear(); selected = null;
    cy = cytoscape({
      container: $("cy"), minZoom: 0.15, maxZoom: 3,
      elements: [...data.nodes.map((n) => ({ data: { id: n.id, label: label(n), type: n.type, kind: n.kind, category: n.category || "", date: n.date || "", deg: n.degree, raw: n } })),
        ...data.edges.map((e) => ({ data: { id: e.id, source: e.source, target: e.target, label: e.label, kind: e.kind, itype: e.itype } }))],
      style: [
        { selector: "node", style: { label: "data(label)", color: "#cdd9f5", "font-size": 10, "text-valign": "bottom", "text-margin-y": 4, "text-outline-color": "#050914", "text-outline-width": 2,
            "background-color": (n) => COLORS[n.data("type")] || "#94a3b8", shape: (n) => SHAPES[n.data("type")] || "ellipse", width: (n) => (n.data("type") === "incident" ? 26 + Math.min(n.data("deg"), 8) * 2 : 18),
            height: (n) => (n.data("type") === "incident" ? 26 + Math.min(n.data("deg"), 8) * 2 : 18), "border-width": 2, "border-color": "#0a1226", "overlay-opacity": 0 } },
        { selector: 'node[type="incident"]', style: { "font-weight": "bold", "font-size": 11 } },
        { selector: "edge", style: { width: 1.4, "line-color": "#3b6bd6", opacity: 0.55, "curve-style": "bezier", "font-size": 8, color: "#9fb6e6", "text-rotation": "autorotate", "text-background-color": "#050914", "text-background-opacity": 0.8, "text-background-padding": 2 } },
        { selector: 'edge[kind="shared"]', style: { "line-color": "#22d3ee", "line-style": "dashed", width: 1.6, opacity: 0.7 } },
        { selector: 'edge[kind="evidence"]', style: { "line-style": "dotted", "line-color": "#64748b" } },
        { selector: ".dim", style: { opacity: 0.12 } },
        { selector: ".hl", style: { opacity: 1, "line-color": "#fbbf24", "border-color": "#fff", "z-index": 99 } },
        { selector: "node.sel", style: { "border-color": "#ffffff", "border-width": 4 } },
        { selector: ".path", style: { "line-color": "#f472b6", "border-color": "#f472b6", width: 4, opacity: 1 } },
        { selector: ".match", style: { "border-color": "#fbbf24", "border-width": 4 } },
      ],
      layout: layoutOpts($("g-layout").value),
    });
    // direct case-to-case links are hidden by default (identifier hubs already show the relationship)
    cy.edges('[kind="shared"]').style("display", $("g-direct").checked ? "element" : "none");
    cy.style().selector("edge").style("label", $("g-labels").checked ? "data(label)" : "").update();
    cy.on("tap", "node", (evt) => {
      const n = evt.target;
      if (evt.originalEvent && evt.originalEvent.shiftKey && selected && selected.id() !== n.id()) { showPath(selected, n); return; }
      select(n);
    });
    cy.on("tap", (evt) => { if (evt.target === cy) clearSel(); });
    applyFilters();
  }
  function layoutOpts(name) {
    const base = { name, animate: false, padding: 40, fit: true };
    if (name === "cose") return { ...base, nodeRepulsion: 14000, idealEdgeLength: 90, gravity: 0.35, numIter: 1500, randomize: true, nodeOverlap: 20 };
    if (name === "concentric") return { ...base, concentric: (n) => n.degree(), levelWidth: () => 2, minNodeSpacing: 30 };
    if (name === "breadthfirst") return { ...base, directed: false, spacingFactor: 1.2 };
    return base;
  }
  function applyFilters() {
    if (!cy) return;
    const cat = $("g-cat").value, from = $("g-from").value, to = $("g-to").value;
    const types = new Set([...document.querySelectorAll(".g-type:checked")].map((c) => c.value));
    cy.nodes().style("display", "element");
    cy.nodes('[type="incident"]').forEach((n) => {
      const d = (n.data("date") || "").slice(0, 10);
      if ((cat && n.data("category") !== cat) || (from && d < from) || (to && d > to)) n.style("display", "none");
    });
    cy.nodes().filter((n) => n.data("type") !== "incident" && n.data("type") !== "evidence").forEach((n) => {
      const visInc = n.neighborhood('node[type="incident"]').filter((x) => x.style("display") !== "none");
      if (!types.has(n.data("type")) || visInc.length === 0) n.style("display", "none");
    });
    cy.nodes('[type="evidence"]').forEach((n) => { if (n.neighborhood('node[type="incident"]').filter((x) => x.style("display") !== "none").length === 0) n.style("display", "none"); });
    cy.edges('[kind="shared"]').style("display", $("g-direct").checked ? "element" : "none");
    const shown = cy.nodes().filter((n) => n.style("display") !== "none").length;
    $("g-msg").style.display = shown ? "none" : "block"; if (!shown) $("g-msg").textContent = "No nodes match the current filters.";
    if (view3d) start3d();
  }
  function clearSel() { selected = null; cy.elements().removeClass("dim hl sel path match"); inspect(null); }
  function select(n) {
    cy.elements().removeClass("dim hl sel path match");
    selected = n; n.addClass("sel");
    const nb = n.closedNeighborhood(); cy.elements().not(nb).addClass("dim"); nb.addClass("hl"); n.addClass("sel");
    inspect(n);
  }
  function showPath(a, b) {
    cy.elements().removeClass("dim hl path");
    const r = cy.elements().aStar({ root: a, goal: b });
    const msg = $("g-msg"); msg.style.display = "block"; clearTimeout(pathMsgTimer);
    if (r.found) { cy.elements().not(r.path).addClass("dim"); r.path.addClass("path"); const hops = r.path.nodes().length - 1; msg.textContent = `Shortest path: ${hops} step(s) through shared data points. This shows recorded connections, not a relationship between people.`; }
    else msg.textContent = "No recorded connection between these two nodes.";
    pathMsgTimer = setTimeout(() => (msg.style.display = "none"), 9000);
  }

  // ---------- inspector
  function row(k, v) { return `<dt>${esc(k)}</dt><dd class="${k === "Value" ? "mono" : ""}">${esc(v)}</dd>`; }
  function inspect(n) {
    const box = $("inspector");
    if (!n) { box.innerHTML = '<h2>Inspector</h2><p class="muted">Click a node to inspect it. <b>Shift-click</b> a second node to highlight the shortest relationship path.</p>'; return; }
    const r = n.data("raw"); const mask = $("g-mask").checked;
    let h = `<h2><i class="dot" style="background:${COLORS[r.type]}"></i>${esc(NAMES[r.type] || r.kind)}</h2><dl class="kv" style="grid-template-columns:130px 1fr">`;
    Object.entries(r.details).forEach(([k, v]) => { h += row(k, k === "Value" && mask && (r.type === "phone" || r.type === "upi") ? r.masked : v); });
    h += "</dl>";
    if (r.kind === "incident") {
      const others = new Map();
      n.neighborhood('node[kind="identifier"]').forEach((idn) => idn.neighborhood('node[type="incident"]').forEach((o) => { if (o.id() !== n.id()) { const a = others.get(o.id()) || { ref: o.data("raw").label, via: [] }; a.via.push(idn.data("raw").details.Type + ": " + (mask && (idn.data("type") === "phone" || idn.data("type") === "upi") ? idn.data("raw").masked : idn.data("raw").value)); others.set(o.id(), a); } }));
      h += `<h3>Description</h3><p class="small">${esc(r.description)}</p>`;
      h += `<h3>Extracted identifiers</h3><ul class="clean small">${r.identifiers.map((i) => `<li>${esc(i.type)}: <span class="mono">${esc(i.value)}</span></li>`).join("") || "<li>none</li>"}</ul>`;
      h += `<h3>Available evidence</h3>${r.evidence.length ? `<ul class="clean small">${r.evidence.map((e) => `<li>${esc(e.name)} (${esc(e.type)}, ${esc(e.status)})</li>`).join("")}</ul>` : '<p class="muted small">No evidence files listed (synthetic demo cases have none).</p>'}`;
      h += `<h3>Related reports &amp; why</h3>${others.size ? `<ul class="clean small">${[...others.values()].map((o) => `<li><b>${esc(o.ref)}</b> – shares ${esc(o.via.join("; "))}</li>`).join("")}</ul>` : '<p class="muted small">Not connected to other visible cases.</p>'}`;
      h += `<p><a class="btn sm" href="${esc(r.url)}">Open case →</a></p>`;
    } else if (r.kind === "identifier") {
      h += `<h3>Associated reports</h3><ul class="clean small">${r.records.map((x) => `<li><a href="${esc(x.url)}"><b>${esc(x.reference)}</b></a> – ${esc(x.category)}<br><span class="muted">${esc(x.reported)} · ${esc(x.verification)} · ${esc(x.source)}</span></li>`).join("")}</ul>`;
      h += `<h3>Other linked indicators</h3><ul class="clean small">${r.linked_identifiers.map((x) => `<li class="mono">${esc(r.type === "phone" || r.type === "upi" ? x : x)}</li>`).join("") || "<li>none</li>"}</ul>`;
      h += `<p class="muted small">${esc(r.limits)}</p>`;
    }
    h += `<div style="display:flex;gap:.4rem;flex-wrap:wrap;margin-top:.8rem"><button class="btn ghost sm" id="i-cluster" type="button">Highlight cluster</button><button class="btn ghost sm" id="i-collapse" type="button">${collapsed.has(n.id()) ? "Expand" : "Collapse"} leaf neighbours</button></div>
      <p class="muted small" style="margin-top:.6rem">A connection is a shared data point, not proof of a relationship between people.</p>`;
    box.innerHTML = h;
    $("i-cluster").addEventListener("click", () => {
      const comp = cy.elements().components().find((c) => c.contains(n)); if (!comp) return;
      cy.elements().removeClass("dim hl"); cy.elements().not(comp).addClass("dim"); comp.addClass("hl"); cy.animate({ fit: { eles: comp, padding: 60 } }, { duration: 350 });
    });
    $("i-collapse").addEventListener("click", () => {
      const leaves = n.neighborhood("node").filter((x) => x.degree(false) === 1);
      if (collapsed.has(n.id())) { leaves.style("display", "element"); collapsed.delete(n.id()); } else { leaves.style("display", "none"); collapsed.add(n.id()); }
      inspect(n);
    });
  }

  // ---------- intelligence summary
  function renderIntel(i) {
    const mx = Math.max(1, ...i.categories.map((c) => c[1]));
    $("intel").innerHTML = `<h2>Network intelligence summary</h2><p class="muted small">${esc(i.note)}</p><div class="grid g3">
      <div class="card"><h2>Most frequent indicators</h2>${i.top_indicators.length ? `<div class="tablewrap"><table><tr><th>Type</th><th>Value</th><th>Reports</th></tr>${i.top_indicators.map((t) => `<tr><td>${esc(t.type)}</td><td class="mono small">${esc(t.value)}</td><td>${t.reports}</td></tr>`).join("")}</table></div>` : '<div class="empty">No data.</div>'}</div>
      <div class="card"><h2>Most connected cases</h2>${i.most_connected_cases.length ? `<ul class="clean small">${i.most_connected_cases.map((c) => `<li><b>${esc(c.reference)}</b> – ${c.connected_cases} connected case(s)<br><span class="muted">${esc(c.title)}</span></li>`).join("")}</ul>` : '<div class="empty">No connected cases.</div>'}</div>
      <div class="card"><h2>Common fraud categories</h2><div class="bars">${i.categories.map(([n, c]) => `<div class="bar"><span class="small">${esc(n)}</span><div class="track"><i style="width:${(c / mx) * 100}%"></i></div><b>${c}</b></div>`).join("") || '<div class="empty">No data.</div>'}</div></div>
      <div class="card"><h2>Related incident clusters</h2>${i.clusters.length ? `<ul class="clean small">${i.clusters.map((c) => `<li><b>${c.size} cases</b>: ${esc(c.cases.slice(0, 6).join(", "))}${c.cases.length > 6 ? "…" : ""}<br><span class="muted">${esc(Object.entries(c.identifier_types).map(([k, v]) => v + "× " + k).join(", "))} · ${esc(c.first.slice(0, 10))} → ${esc(c.last.slice(0, 10))}</span></li>`).join("")}</ul>` : '<div class="empty">No clusters.</div>'}</div>
      <div class="card"><h2>Shared patterns</h2>${i.patterns.length ? `<ul class="clean small">${i.patterns.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : '<div class="empty">No shared patterns.</div>'}<h3>Emerging (last 30 days)</h3>${i.emerging.length ? `<ul class="clean small">${i.emerging.map((e) => `<li>${esc(e.type)} <span class="mono">${esc(e.value)}</span> – ${e.recent_reports} recent / ${e.total_reports} total</li>`).join("")}</ul>` : '<p class="muted small">None.</p>'}</div>
      <div class="card"><h2>Timeline of related reports</h2>${i.timeline.length ? `<ul class="clean small">${i.timeline.map((t) => `<li><span class="mono">${esc(t.date.slice(0, 10))}</span> ${esc(t.reference)} – ${esc(t.category)}</li>`).join("")}</ul>` : '<div class="empty">No related reports.</div>'}</div></div>`;
  }

  // ---------- 3D
  function start3d() {
    const vis = new Set(cy.nodes().filter((n) => n.style("display") !== "none").map((n) => n.id()));
    const nodes = cy.nodes().filter((n) => vis.has(n.id())).map((n) => ({ id: n.id(), type: n.data("type"), label: n.data("label"), x: n.position("x"), y: n.position("y") }));
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y), minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
    nodes.forEach((n) => { n.x = 100 + ((n.x - minx) / (maxx - minx || 1)) * 800; n.y = 80 + ((n.y - miny) / (maxy - miny || 1)) * 540; });
    const edges = data.edges.filter((e) => vis.has(e.source) && vis.has(e.target) && (e.kind !== "shared" || $("g-direct").checked));
    Graph3D.start($("cy3d"), nodes, edges, (id) => { const n = cy.getElementById(id); if (n.nonempty()) select(n); });
  }
  $("g-3d").addEventListener("click", () => {
    view3d = !view3d;
    $("cy3d").style.display = view3d ? "block" : "none"; $("cy").style.visibility = view3d ? "hidden" : "visible";
    $("g-3d").textContent = view3d ? "2D view" : "3D view";
    if (view3d) start3d(); else Graph3D.stop();
  });

  // ---------- controls
  $("g-layout").addEventListener("change", () => cy.layout(layoutOpts($("g-layout").value)).run());
  ["g-cat", "g-from", "g-to", "g-direct"].forEach((id) => $(id).addEventListener("change", applyFilters));
  ["g-single", "g-evid"].forEach((id) => $(id).addEventListener("change", load));
  $("g-labels").addEventListener("change", () => cy.style().selector("edge").style("label", $("g-labels").checked ? "data(label)" : "").update());
  $("g-mask").addEventListener("change", () => { cy.nodes().forEach((n) => n.data("label", label(n.data("raw")))); if (selected) inspect(selected); });
  $("g-fit").addEventListener("click", () => cy.animate({ fit: { eles: cy.elements().filter((e) => e.style("display") !== "none"), padding: 50 } }, { duration: 300 }));
  $("g-reset").addEventListener("click", () => {
    ["g-cat", "g-from", "g-to", "g-search"].forEach((id) => ($(id).value = ""));
    ["g-single", "g-evid", "g-direct", "g-labels", "g-mask"].forEach((id) => ($(id).checked = false));
    $("g-layout").value = "cose"; load();
  });
  $("g-fs").addEventListener("click", () => { const b = $("graph-box"); if (!document.fullscreenElement) b.requestFullscreen && b.requestFullscreen(); else document.exitFullscreen(); });
  document.addEventListener("fullscreenchange", () => { $("graph-box").classList.toggle("fs", !!document.fullscreenElement); cy && cy.resize(); });
  $("g-search").addEventListener("input", () => {
    const t = $("g-search").value.trim().toLowerCase(); cy.nodes().removeClass("match"); if (!t) return;
    const m = cy.nodes().filter((n) => n.style("display") !== "none" && (n.data("raw").value || n.data("label") || "").toLowerCase().includes(t));
    m.addClass("match"); if (m.length) cy.animate({ fit: { eles: m, padding: 120 } }, { duration: 250 });
  });
  $("g-search").addEventListener("keydown", (e) => { if (e.key === "Enter") { const m = cy.nodes(".match"); if (m.length) select(m[0]); } });
  load();
})();
