/* Cinematic intro: pseudo-3D rotating network (Canvas 2D, no libraries). Shown once per browser session. */
(function () {
  const intro = document.getElementById("intro");
  if (!intro) return;
  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let seen = false;
  try { seen = sessionStorage.getItem("tn_intro") === "1"; } catch (e) {}
  if (seen || reduce) { intro.remove(); return; }
  document.body.style.overflow = "hidden";
  const cv = document.getElementById("intro-canvas"), ctx = cv.getContext("2d");
  let W, H, raf, t0 = performance.now(), done = false;
  const N = Math.min(90, Math.floor((innerWidth * innerHeight) / 16000));
  const pts = Array.from({ length: N }, () => ({ x: (Math.random() - .5) * 2, y: (Math.random() - .5) * 1.4, z: (Math.random() - .5) * 2, hue: Math.random() < .25 ? 265 : 190 }));
  const pulses = [];
  function resize() { const r = devicePixelRatio || 1; W = cv.width = innerWidth * r; H = cv.height = innerHeight * r; }
  resize(); addEventListener("resize", resize);

  function frame(now) {
    const t = (now - t0) / 1000, a = t * 0.22, ca = Math.cos(a), sa = Math.sin(a);
    ctx.clearRect(0, 0, W, H);
    const S = Math.min(W, H) * 0.55, proj = pts.map((p) => {
      const x = p.x * ca - p.z * sa, z = p.x * sa + p.z * ca, k = 1 / (2.6 - z);
      return { sx: W / 2 + x * Math.max(S, W * 0.3) * k * 1.6, sy: H / 2 + p.y * S * k * 1.6, k, hue: p.hue };
    });
    for (let i = 0; i < proj.length; i++) for (let j = i + 1; j < proj.length; j++) {
      const dx = proj[i].sx - proj[j].sx, dy = proj[i].sy - proj[j].sy, d = Math.hypot(dx, dy), lim = S * 0.42;
      if (d < lim) { ctx.strokeStyle = `rgba(80,170,255,${(1 - d / lim) * 0.28})`; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(proj[i].sx, proj[i].sy); ctx.lineTo(proj[j].sx, proj[j].sy); ctx.stroke(); }
    }
    if (Math.random() < 0.12 && pulses.length < 14) { const i = Math.floor(Math.random() * N), j = Math.floor(Math.random() * N); pulses.push({ i, j, p: 0 }); }
    for (let n = pulses.length - 1; n >= 0; n--) {
      const u = pulses[n]; u.p += 0.018; if (u.p >= 1) { pulses.splice(n, 1); continue; }
      const A = proj[u.i], B = proj[u.j], x = A.sx + (B.sx - A.sx) * u.p, y = A.sy + (B.sy - A.sy) * u.p;
      const g = ctx.createRadialGradient(x, y, 0, x, y, 9 * A.k * 4); g.addColorStop(0, "rgba(34,211,238,.9)"); g.addColorStop(1, "rgba(34,211,238,0)");
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, 9 * A.k * 4, 0, 6.3); ctx.fill();
    }
    proj.forEach((p) => { const r = Math.max(1.2, p.k * 9); ctx.fillStyle = `hsla(${p.hue},90%,65%,${0.35 + p.k * .5})`; ctx.beginPath(); ctx.arc(p.sx, p.sy, r, 0, 6.3); ctx.fill(); });
    if (!done) raf = requestAnimationFrame(frame);
  }
  raf = requestAnimationFrame(frame);

  function finish() {
    if (done) return; done = true;
    try { sessionStorage.setItem("tn_intro", "1"); } catch (e) {}
    intro.classList.add("hide"); document.body.style.overflow = "";
    setTimeout(() => { cancelAnimationFrame(raf); intro.remove(); }, 900);
  }
  document.getElementById("intro-skip").addEventListener("click", finish);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" || e.key === "Enter") finish(); });
  setTimeout(finish, 4800);
})();
