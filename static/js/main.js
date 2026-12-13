/* Shared helpers: CSRF-aware fetch, toasts, escaping, assessment renderer, menu, data deletion. */
(function () {
  const csrf = () => document.querySelector('meta[name="csrf-token"]').content;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function toast(msg, kind) {
    const el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = msg;
    document.getElementById("toasts").appendChild(el);
    setTimeout(() => el.remove(), kind === "err" ? 7000 : 4000);
  }

  async function api(url, opts) {
    opts = opts || {};
    const headers = Object.assign({ "X-CSRFToken": csrf(), Accept: "application/json" }, opts.headers || {});
    let body = opts.body;
    if (body && !(body instanceof FormData) && typeof body === "object") {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    let res, data;
    try {
      res = await fetch(url, { method: opts.method || "GET", headers, body, credentials: "same-origin" });
      data = await res.json();
    } catch (e) {
      throw new Error("Could not reach the server or read its response.");
    }
    if (!res.ok || data.ok === false) {
      const err = new Error(data.error || "Request failed (" + res.status + ")");
      err.data = data;
      throw err;
    }
    return data;
  }

  function loading(btn, on) { btn.disabled = on; btn.classList.toggle("loading", on); }
  const bandClass = (b) => "b-" + String(b).toLowerCase().replace(" ", "-");
  const badge = (b) => `<span class="badge ${bandClass(b)}">${esc(b)}</span>`;
  const list = (items) => items && items.length ? `<ul class="clean">${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : "";

  function renderAssessment(a) {
    let h = `<div class="card result"><div style="display:flex;gap:1.2rem;align-items:center;flex-wrap:wrap">
      <div><div class="score">${a.score}<span class="muted small"> / 100</span></div>${badge(a.band)}</div>
      <div style="flex:1;min-width:220px"><div class="gauge"><i style="width:${a.score}%"></i></div>
      <div class="muted small">Prototype display band – not a validated fraud probability.</div></div></div>
      <dl class="kv" style="margin-top:.8rem"><dt>Checked ${esc(a.type_label || "")}</dt><dd class="mono">${esc(a.normalized || a.input)}</dd>
      <dt>Matching reports</dt><dd>${a.match_count}</dd></dl>`;
    if (a.no_match_message) h += `<div class="notice" style="margin:.8rem 0">${esc(a.no_match_message)}</div>`;
    h += `<h3>Why this result</h3>${list(a.reasons)}`;
    if (a.indicators && a.indicators.length) {
      h += `<h3>Indicators found</h3><div class="tablewrap"><table><tr><th>Indicator</th><th>Points</th><th>Detail</th></tr>${a.indicators.map((i) =>
        `<tr><td>${esc(i.name)}</td><td>+${i.points}</td><td>${esc(i.explanation)}${i.evidence ? `<br><span class="mono small muted">${esc(i.evidence)}</span>` : ""}</td></tr>`).join("")}</table></div>`;
    }
    if (a.findings && a.findings.length) {
      h += `<h3>Detected patterns</h3><div class="tablewrap"><table><tr><th>Pattern</th><th>Phrase(s) found</th><th>Why it matters</th></tr>${a.findings.map((f) =>
        `<tr><td>${esc(f.name)} <span class="muted small">+${f.points}</span></td><td class="mono">${f.phrases.map(esc).join("<br>")}</td><td>${esc(f.explanation)}</td></tr>`).join("")}</table></div>`;
    }
    if (a.identifiers_found && a.identifiers_found.length) {
      h += `<h3>Identifiers in the message</h3><div class="tablewrap"><table><tr><th>Type</th><th>Value</th><th>Reports</th><th>Band</th></tr>${a.identifiers_found.map((i) =>
        `<tr><td>${esc(i.type_label)}</td><td class="mono">${esc(i.value)}</td><td>${i.match_count} ${esc(i.matches.join(", "))}</td><td>${badge(i.band)}</td></tr>`).join("")}</table></div>`;
    }
    if (a.matches && a.matches.length) {
      h += `<h3>Matching incident records (source: TRUSTNET AI report database)</h3><div class="tablewrap"><table><tr><th>Ref</th><th>Category / summary</th><th>Reported</th><th>Source</th><th>Verification</th></tr>${a.matches.map((m) =>
        `<tr><td><a href="/incidents/${m.incident_id}">${esc(m.reference)}</a>${m.is_demo ? ' <span class="tag demo-tag">synthetic</span>' : ""}</td><td>${esc(m.category)}<br><span class="muted small">${esc(m.summary || "")}</span></td><td>${esc(m.reported_at)}</td><td>${esc(m.source_label)}</td><td>${esc(m.verification_label)}</td></tr>`).join("")}</table></div>`;
    }
    if (a.external_reputation) {
      const r = a.external_reputation;
      h += `<h3>External reputation (separate source: ${esc(r.source)})</h3><div class="notice ${r.queried && r.matches.length ? "warn" : ""}">${esc(r.note)}${r.matches && r.matches.length ? " Threat types: " + esc(r.matches.join(", ")) : ""}</div>`;
    }
    if (a.related_identifiers && a.related_identifiers.length) {
      h += `<h3>Other identifiers in the same incidents</h3><ul class="clean">${a.related_identifiers.map((r) => `<li>${esc(r.type_label)}: <span class="mono">${esc(r.value)}</span></li>`).join("")}</ul>`;
    }
    if (a.sources && a.sources.length) h += `<h3>Sources</h3>${list(a.sources.map((s) => s.source + " – " + s.verification))}`;
    h += `<h3>Recommendations</h3>${list(a.recommendations)}<h3>Limitations</h3>${list(a.limitations)}</div>`;
    return h;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const mb = document.getElementById("menu-btn");
    if (mb) mb.addEventListener("click", () => document.getElementById("side").classList.toggle("open"));
    document.querySelectorAll("#side a.nav").forEach((a) => a.addEventListener("click", () => document.getElementById("side").classList.remove("open")));
    for (const [id, url, msg] of [["del-demo", "/api/demo/delete", "Delete ALL synthetic demo incidents and their files?"],
                                  ["del-mine", "/api/my-data/delete", "Delete all incidents, evidence files and reports created in this browser session?"]]) {
      const b = document.getElementById(id);
      if (b) b.addEventListener("click", async () => {
        if (!confirm(msg)) return;
        try { const r = await api(url, { method: "POST" }); toast("Deleted " + r.deleted + " incident(s).", "ok"); setTimeout(() => location.reload(), 900); }
        catch (e) { toast(e.message, "err"); }
      });
    }
  });
  window.TN = { api, toast, esc, badge, loading, renderAssessment, list };
})();
