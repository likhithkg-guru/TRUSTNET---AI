(function () {
  const { api, toast, loading, esc, badge, list } = window.TN;

  // ---------------- registration form ----------------
  const form = document.getElementById("incident-form");
  if (form) form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    const body = Object.fromEntries(new FormData(form).entries());
    if (!body.title.trim() || !body.description.trim()) { toast("Title and description are required.", "err"); return; }
    loading(btn, true);
    try {
      const r = await api("/api/incidents", { method: "POST", body });
      toast("Incident registered. Opening it…", "ok");
      setTimeout(() => (location.href = r.url), 500);
    } catch (err) { toast(err.message, "err"); loading(btn, false); }
  });

  // ---------------- incident page ----------------
  const root = document.getElementById("incident-root");
  if (!root) return;
  const id = root.dataset.id, canEdit = root.dataset.canEdit === "true";
  const evBox = document.getElementById("evidence-box"), anBox = document.getElementById("analysis-box");

  const fmtSize = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
  const statusBadge = (s) => ({ processed: "b-low", no_text: "b-moderate", pending: "b-moderate", ocr_unavailable: "b-high", failed: "b-very-high" }[s] || "b-moderate");

  function renderEvidence(list_) {
    if (!list_.length) { evBox.innerHTML = '<div class="empty">No evidence uploaded. You can still run the analysis and download a report without evidence.</div>'; return; }
    evBox.innerHTML = `<div class="tablewrap"><table><tr><th>File</th><th>Type</th><th>Uploaded (UTC)</th><th>Status</th><th>Extracted</th><th></th></tr>${list_.map((e) =>
      `<tr><td>${esc(e.original_filename)}<br><span class="muted small">${fmtSize(e.size_bytes)}</span></td><td>${esc(e.file_type)}</td><td>${esc(e.uploaded_at)}</td>
       <td><span class="badge ${statusBadge(e.processing_status)}">${esc(e.processing_status)}</span>${e.processing_error ? `<br><span class="small muted">${esc(e.processing_error)}</span>` : ""}</td>
       <td class="small">${e.text_length} chars<br>${e.ocr_confidence != null ? "OCR confidence " + e.ocr_confidence.toFixed(0) + "%" : "confidence unavailable"}<br><span class="muted">${esc(e.processing_method || "")}</span></td>
       <td><a href="/api/incidents/${id}/evidence/${e.id}/file">Download</a></td></tr>`).join("")}</table></div>`;
  }

  async function loadDetails() {
    try { renderEvidence((await api(`/api/incidents/${id}`)).evidence); }
    catch (e) { evBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; }
  }

  function renderAnalysis(a) {
    let h = `<div class="card"><h2>Incident summary</h2><dl class="kv"><dt>Reference</dt><dd>${esc(a.summary.headline)}</dd><dt>Category</dt><dd>${esc(a.summary.category)}</dd>
      <dt>Identifiers recorded</dt><dd>${a.summary.identifier_count}</dd><dt>Evidence files</dt><dd>${a.summary.evidence_count}</dd><dt>Identifiers with historical matches</dt><dd>${a.summary.historical_match_count}</dd></dl></div>`;
    const t = a.transaction;
    h += `<div class="card" style="margin-top:1rem"><h2>Transaction details</h2><dl class="kv"><dt>Amount</dt><dd>${t.amount ? esc(t.currency) + " " + t.amount.toLocaleString() : "Not provided"}</dd>
      <dt>Date (as entered)</dt><dd>${esc(t.transaction_date || "Not provided")}</dd><dt>Payment method</dt><dd>${esc(t.payment_method || "Not provided")}</dd>
      <dt>Bank / provider</dt><dd>${esc(t.bank_name || "Not provided")}</dd><dt>Reference</dt><dd class="mono">${esc(t.transaction_reference || "Not provided")}</dd>
      ${t.amounts_seen_in_evidence.length ? `<dt>Amounts seen in evidence</dt><dd>${t.amounts_seen_in_evidence.map((x) => "₹" + x.toLocaleString()).join(", ")} <span class="muted small">(unverified OCR)</span></dd>` : ""}</dl></div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Identifiers &amp; historical matches</h2><p class="muted small">Extracted identifiers are candidates from text and are not verified facts.</p>`;
    if (a.identifiers.length) {
      h += `<div class="tablewrap"><table><tr><th>Type</th><th>Value</th><th>Source</th><th>Verification</th><th>Also in</th><th>Band</th></tr>${a.identifiers.map((i) =>
        `<tr><td>${esc(i.type_label)}</td><td class="mono">${esc(i.value)}</td><td>${esc(i.source_label)}${i.evidence_file ? `<br><span class="small muted">${esc(i.evidence_file)}</span>` : ""}</td>
         <td>${esc(i.verification_label)}</td><td>${i.matches.length ? i.matches.map((m) => `<a href="/incidents/${m.incident_id}">${esc(m.reference)}</a>`).join(", ") : '<span class="muted">none</span>'}</td>
         <td>${i.band ? badge(i.band) : "—"}</td></tr>`).join("")}</table></div>`;
    } else h += '<div class="empty">No identifiers recorded or extracted yet.</div>';
    h += "</div>";
    if (a.shared_indicators.length) h += `<div class="card" style="margin-top:1rem"><h2>Possible shared indicators</h2>${list(a.shared_indicators.map((s) => `${s.type_label} ${s.value} also appears in ${s.incidents.join(", ")}`))}<p class="muted small">Shared identifiers do not establish identity, coordination or guilt.</p></div>`;
    if (a.message_analysis && a.message_analysis.findings.length) {
      h += `<div class="card" style="margin-top:1rem"><h2>Message / text pattern analysis</h2><div class="tablewrap"><table><tr><th>Pattern</th><th>Phrase(s)</th></tr>${a.message_analysis.findings.map((f) =>
        `<tr><td>${esc(f.name)}</td><td class="mono">${f.phrases.map(esc).join("<br>")}</td></tr>`).join("")}</table></div></div>`;
    }
    h += `<div class="card" style="margin-top:1rem"><h2>Timeline</h2><div class="tablewrap"><table><tr><th>Time</th><th>Event</th><th>Source</th><th>Reliability</th></tr>${a.timeline.map((x) =>
      `<tr><td class="mono">${esc(x.time)}</td><td>${esc(x.event)}</td><td>${esc(x.source)}</td><td class="small muted">${esc(x.reliability)}</td></tr>`).join("")}</table></div></div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Missing or pending evidence</h2>${a.missing_evidence.length ? list(a.missing_evidence) : "<p class='muted'>Nothing flagged.</p>"}</div>`;
    const withText = a.evidence.filter((e) => e.extracted_text);
    if (withText.length) h += `<div class="card" style="margin-top:1rem"><h2>Extracted text (unverified)</h2>${withText.map((e) => `<h3>${esc(e.original_filename)}</h3><pre class="mono small" style="white-space:pre-wrap;max-height:220px;overflow:auto">${esc(e.extracted_text.slice(0, 3000))}</pre>`).join("")}</div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Limitations</h2>${list(a.limitations)}</div>`;
    anBox.innerHTML = h;
  }

  async function runAnalysis(btn) {
    if (btn) loading(btn, true);
    anBox.innerHTML = '<div class="loading-line">Analysing…</div>';
    try {
      const r = await api(`/api/incidents/${id}/analyze`, { method: "POST" });
      renderAnalysis(r.analysis); await loadDetails();
      if (r.reprocessed) toast(`Re-processed ${r.reprocessed} evidence file(s).`, "ok");
    } catch (e) { anBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; toast(e.message, "err"); }
    finally { if (btn) loading(btn, false); }
  }
  document.getElementById("analyze-btn").addEventListener("click", (e) => runAnalysis(e.currentTarget));

  // ---------------- upload ----------------
  if (canEdit) {
    const dz = document.getElementById("dropzone"), input = document.getElementById("file-input"), status = document.getElementById("upload-status");
    async function upload(files) {
      if (!files.length) return;
      const fd = new FormData(); [...files].forEach((f) => fd.append("files", f));
      status.innerHTML = '<div class="loading-line">Uploading and processing… (OCR can take a few seconds per image)</div>';
      try {
        const r = await api(`/api/incidents/${id}/evidence`, { method: "POST", body: fd });
        reportUpload(r);
      } catch (e) { if (e.data && e.data.results) reportUpload(e.data); else { status.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; } toast(e.message, "err"); }
      await loadDetails(); runAnalysis(null);
    }
    function reportUpload(r) {
      status.innerHTML = r.results.map((x) => x.accepted
        ? `<div class="notice" style="margin-top:.4rem">✔ ${esc(x.filename)} – ${esc(x.evidence.processing_status)}${x.identifiers_found ? `, ${x.identifiers_found} identifier candidate(s) found` : ""}${x.evidence.processing_error ? ` – ${esc(x.evidence.processing_error)}` : ""}</div>`
        : `<div class="notice bad" style="margin-top:.4rem">✘ ${esc(x.filename)} – ${esc(x.error)}</div>`).join("");
    }
    dz.addEventListener("click", () => input.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
    input.addEventListener("change", () => { upload(input.files); input.value = ""; });
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
    dz.addEventListener("drop", (e) => upload(e.dataTransfer.files));
    const del = document.getElementById("delete-btn");
    if (del) del.addEventListener("click", async () => {
      if (!confirm("Delete this incident and all its evidence files?")) return;
      try { await api(`/api/incidents/${id}`, { method: "DELETE" }); toast("Incident deleted.", "ok"); setTimeout(() => (location.href = "/after-fraud"), 600); }
      catch (e) { toast(e.message, "err"); }
    });
  }

  loadDetails();
  api(`/api/incidents/${id}/analysis`).then((r) => renderAnalysis(r.analysis)).catch((e) => { anBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; });
})();
