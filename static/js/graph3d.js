/* Lightweight 3D view of the same graph data (Canvas 2D with perspective projection; no WebGL needed).
   Drag to rotate, wheel to zoom, click a node to inspect. The 2D view remains the default and the fallback. */
window.Graph3D = (function () {
  let cv, ctx, nodes = [], edges = [], onPick, raf, ry = 0.5, rx = -0.25, zoom = 1, drag = null, hover = null, running = false, auto = true;
  const LAYER = { incident: 0, phone: -160, upi: 160, url: -320, txn_ref: 320, qr: 240, email: -240, evidence: 400 };
  const COLORS = { incident: "#22d3ee", phone: "#34d399", upi: "#a78bfa", url: "#fb923c", txn_ref: "#fbbf24", qr: "#f472b6", email: "#60a5fa", evidence: "#94a3b8" };

  function project(n, W, H) {
    const x = n.x - 500, y = n.y - 350, z = n.z;
    const cy = Math.cos(ry), sy = Math.sin(ry), cx = Math.cos(rx), sx = Math.sin(rx);
    const x1 = x * cy - z * sy, z1 = x * sy + z * cy, y1 = y * cx - z1 * sx, z2 = y * sx + z1 * cx;
    const k = (900 / (900 + z2)) * zoom * Math.min(W, H) / 700 * 0.62;
    return { sx: W / 2 + x1 * k, sy: H / 2 + y1 * k, k, z: z2 };
  }
  function draw() {
    const r = devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    if (cv.width !== W * r) { cv.width = W * r; cv.height = H * r; }
    ctx.setTransform(r, 0, 0, r, 0, 0); ctx.clearRect(0, 0, W, H);
    if (auto && !drag) ry += 0.0035;
    nodes.forEach((n) => (n.p = project(n, W, H)));
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    ctx.lineWidth = 1;
    edges.forEach((e) => { const a = byId[e.source], b = byId[e.target]; if (!a || !b) return; ctx.strokeStyle = e.kind === "shared" ? "rgba(34,211,238,.35)" : "rgba(90,150,255,.28)"; ctx.beginPath(); ctx.moveTo(a.p.sx, a.p.sy); ctx.lineTo(b.p.sx, b.p.sy); ctx.stroke(); });
    [...nodes].sort((a, b) => b.p.z - a.p.z).forEach((n) => {
      const rad = (n.type === "incident" ? 9 : 6) * n.p.k * 1.3, col = COLORS[n.type] || "#94a3b8";
      ctx.globalAlpha = Math.max(0.35, Math.min(1, n.p.k)); ctx.fillStyle = col; ctx.beginPath(); ctx.arc(n.p.sx, n.p.sy, rad, 0, 6.3); ctx.fill();
      if (n === hover || n.type === "incident") { ctx.fillStyle = "#dbe6ff"; ctx.font = "11px sans-serif"; ctx.textAlign = "center"; ctx.fillText(n.label, n.p.sx, n.p.sy - rad - 4); }
      ctx.globalAlpha = 1;
    });
    if (running) raf = requestAnimationFrame(draw);
  }
  function nearest(ev) {
    const b = cv.getBoundingClientRect(), x = ev.clientX - b.left, y = ev.clientY - b.top; let best = null, bd = 16;
    nodes.forEach((n) => { if (!n.p) return; const d = Math.hypot(n.p.sx - x, n.p.sy - y); if (d < bd) { bd = d; best = n; } });
    return best;
  }
  function bind() {
    if (cv._bound) return; cv._bound = true;
    cv.addEventListener("mousedown", (e) => { drag = { x: e.clientX, y: e.clientY, moved: false }; cv.style.cursor = "grabbing"; });
    addEventListener("mouseup", (e) => { if (drag && !drag.moved && e.target === cv) { const n = nearest(e); if (n && onPick) onPick(n.id); } drag = null; cv.style.cursor = "grab"; });
    addEventListener("mousemove", (e) => {
      if (drag) { ry += (e.clientX - drag.x) * 0.006; rx += (e.clientY - drag.y) * 0.006; rx = Math.max(-1.3, Math.min(1.3, rx)); if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 3) drag.moved = true; drag.x = e.clientX; drag.y = e.clientY; auto = false; }
      else if (e.target === cv) hover = nearest(e);
    });
    cv.addEventListener("wheel", (e) => { e.preventDefault(); zoom = Math.max(0.4, Math.min(3, zoom * (e.deltaY < 0 ? 1.1 : 0.9))); }, { passive: false });
  }
  return {
    start(canvas, cyNodes, graphEdges, pick) {
      cv = canvas; ctx = cv.getContext("2d"); onPick = pick; auto = true;
      const layers = {}; // spread nodes of the same layer slightly in depth so they do not overlap
      nodes = cyNodes.map((n) => { const L = LAYER[n.type] ?? 0; layers[L] = (layers[L] || 0) + 1; return { id: n.id, type: n.type, label: n.label, x: n.x, y: n.y, z: L + ((layers[L] % 5) - 2) * 14 }; });
      edges = graphEdges; bind(); running = true; cancelAnimationFrame(raf); draw();
    },
    stop() { running = false; cancelAnimationFrame(raf); },
  };
})();
