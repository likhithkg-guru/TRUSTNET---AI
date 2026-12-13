(function () {
  const { api, toast, loading, renderAssessment, esc } = window.TN;
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === t));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + t.dataset.tab));
  }));
  document.querySelectorAll(".fill").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault(); document.getElementById(a.dataset.target).value = a.dataset.value;
  }));

  document.querySelectorAll(".check-form").forEach((form) => form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]"), out = document.getElementById(form.dataset.result);
    const value = form.querySelector("[name]").value.trim();
    if (!value) { toast("Please enter a value first.", "err"); return; }
    loading(btn, true); out.innerHTML = '<div class="loading-line">Checking records…</div>';
    if (form.id === "msg-form") document.getElementById("res-ai").innerHTML = "";
    try {
      const r = await api(form.dataset.endpoint, { method: "POST", body: { [form.dataset.field]: value } });
      out.innerHTML = renderAssessment(r.assessment);
    } catch (err) { out.innerHTML = `<div class="notice bad result">${esc(err.message)}</div>`; toast(err.message, "err"); }
    finally { loading(btn, false); }
  }));

  // optional Gemini explanation (only on click; rule-based findings are shown separately)
  document.getElementById("ai-explain").addEventListener("click", async (e) => {
    const btn = e.currentTarget, text = document.getElementById("msg-in").value.trim(), out = document.getElementById("res-ai");
    if (!text) { toast("Paste a message first.", "err"); return; }
    loading(btn, true); out.innerHTML = '<div class="loading-line">Asking for an explanation…</div>';
    try {
      const r = await api("/api/ai/explain", { method: "POST", body: { message: text } });
      out.innerHTML = `<div class="card result"><div class="notice">${esc(r.local_explanation.label)}: ${esc(r.local_explanation.text)}</div>
        <div class="notice ai" style="margin-top:.6rem"><b>${esc(r.ai.label)}</b><br>${r.ai.ok ? esc(r.ai.text).replace(/\n/g, "<br>") : esc(r.ai.error)}</div></div>`;
    } catch (err) { out.innerHTML = `<div class="notice bad result">${esc(err.message)}</div>`; }
    finally { loading(btn, false); }
  });

  // ---- QR Intelligence
  const drop = document.getElementById("qr-drop"), input = document.getElementById("qr-file"), prev = document.getElementById("qr-preview");
  let chosen = null;
  function pick(f) {
    if (!f) return;
    chosen = f;
    const fr = new FileReader();
    fr.onload = () => { prev.innerHTML = `<img alt="QR preview" src="${fr.result}" style="max-width:100%;border-radius:12px;border:1px solid var(--line);background:#fff;padding:6px"><div class="small muted">${esc(f.name)}</div>`; };
    fr.readAsDataURL(f);
  }
  drop.addEventListener("click", () => input.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter") input.click(); });
  input.addEventListener("change", () => pick(input.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => pick(e.dataTransfer.files[0]));

  document.getElementById("qr-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = document.getElementById("res-qr"), btn = e.target.querySelector("button[type=submit]");
    if (!chosen) { toast("Choose a QR image first.", "err"); return; }
    if (chosen.size > 5 * 1024 * 1024) { toast("Image is larger than 5 MB.", "err"); return; }
    const fd = new FormData(); fd.append("file", chosen);
    loading(btn, true); out.innerHTML = '<div class="loading-line">Decoding QR code…</div>';
    try {
      const r = await api("/api/scan-qr", { method: "POST", body: fd }), q = r.qr;
      const kindLabel = { upi: "UPI payment link", upi_other: "Other UPI action", url: "Web link", text: "Plain text" }[q.kind];
      let h = `<div class="card result"><h2>Decoded information</h2><dl class="kv"><dt>Content type</dt><dd>${esc(kindLabel)}</dd><dt>Raw payload</dt><dd class="mono">${esc(q.raw_payload)}</dd>`;
      Object.values(q.fields).forEach((f) => { h += `<dt>${esc(f.label)}</dt><dd class="mono">${esc(f.value)}</dd>`; });
      if (r.assessment) h += `<dt>Extracted ${esc(r.assessment.type_label)}</dt><dd class="mono"><b>${esc(r.assessment.normalized)}</b></dd>`;
      h += `</dl>${q.notes.length ? `<div class="notice warn" style="margin-top:.6rem">${q.notes.map(esc).join("<br>")}</div>` : ""}
        <p class="muted small">${esc(q.disclaimer)}</p></div>`;
      if (r.assessment) {
        const a = r.assessment; if (r.external_reputation) a.external_reputation = r.external_reputation;
        h += renderAssessment(a);
      } else if (!q.notes.length) h += '<div class="notice">No payment identifier could be extracted from this QR code.</div>';
      out.innerHTML = h;
    } catch (err) { out.innerHTML = `<div class="notice bad result">${esc(err.message)}</div>`; toast(err.message, "err"); }
    finally { loading(btn, false); }
  });
})();
