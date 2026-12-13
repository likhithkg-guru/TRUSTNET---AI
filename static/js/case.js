(function () {
  const { api, toast, loading, esc, badge, list } = window.TN;
  const root = document.getElementById("incident-root");
  if (!root || root.dataset.draft === "true") return;
  const id = root.dataset.id, canEdit = root.dataset.canEdit === "true", aiOn = root.dataset.ai === "true";
  const $ = (s) => document.getElementById(s);
  const evBox = $("evidence-box"), anBox = $("analysis-box");
  const fmtSize = (n) => (n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");
  const stCls = (s) => ({ processed: "b-low", no_text: "b-moderate", pending: "b-moderate", ocr_unavailable: "b-high", transcription_unavailable: "b-high", failed: "b-very-high" }[s] || "b-info");
  const provCls = (p) => (/User-provided/.test(p) ? "prov-user" : /OCR|transcription/i.test(p) ? "prov-ocr" : /Database/.test(p) ? "prov-db" : /Direct/.test(p) ? "prov-direct" : "");

  document.querySelectorAll("#case-tabs .tab").forEach((t) => t.addEventListener("click", () => {
    document.querySelectorAll("#case-tabs .tab").forEach((x) => x.classList.toggle("active", x === t));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + t.dataset.tab));
  }));

  // ---------- evidence inventory
  let evidence = [];
  function renderEvidence() {
    if (!evidence.length) { evBox.innerHTML = '<div class="empty">No evidence added yet. You can still run the analysis and generate a report without evidence.</div>'; return; }
    evBox.innerHTML = `<div class="tablewrap"><table><tr><th>File</th><th>Type</th><th>Added (UTC)</th><th>Status</th><th>Extracted</th><th>SHA-256</th><th></th></tr>${evidence.map((e) =>
      `<tr><td>${esc(e.original_filename)}<br><span class="muted small">${e.pasted_kind ? "pasted " + esc(e.pasted_kind) : fmtSize(e.size_bytes)}</span></td><td>${esc(e.file_type)}</td><td class="small">${esc(e.uploaded_at)}</td>
       <td><span class="badge ${stCls(e.processing_status)}">${esc(e.processing_status.replace(/_/g, " "))}</span>${e.processing_error ? `<br><span class="small muted">${esc(e.processing_error)}</span>` : ""}</td>
       <td class="small">${e.text_length} chars${e.was_corrected ? " (corrected)" : ""}<br>${e.ocr_confidence != null ? "OCR confidence " + e.ocr_confidence.toFixed(0) + "%" : "confidence unavailable"}<br><span class="muted">${esc(e.processing_method || "")}</span></td>
       <td class="mono small">${esc((e.sha256 || "").slice(0, 12))}…</td>
       <td style="white-space:nowrap"><button class="btn ghost sm ev-view" data-id="${e.id}" type="button">View</button> <a class="btn ghost sm" href="/api/incidents/${id}/evidence/${e.id}/file">Original</a></td></tr>`).join("")}</table></div>`;
    evBox.querySelectorAll(".ev-view").forEach((b) => b.addEventListener("click", () => openEvidence(+b.dataset.id)));
  }
  async function loadDetails() {
    try { evidence = (await api(`/api/incidents/${id}`)).evidence; renderEvidence(); }
    catch (e) { evBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; }
  }
  async function openEvidence(eid) {
    const box = $("evidence-detail");
    box.innerHTML = '<div class="card" style="margin-top:1rem"><div class="skeleton"></div><div class="skeleton"></div></div>';
    try {
      const r = await api(`/api/incidents/${id}/evidence/${eid}/media`), e = r.evidence, m = r.media;
      let h = `<div class="card" style="margin-top:1rem"><h2>${esc(e.original_filename)}</h2><div class="chips"><span class="chip">${esc(e.file_type)}</span><span class="chip">${esc(e.processing_status)}</span><span class="chip mono">sha256 ${esc((e.sha256 || "").slice(0, 16))}…</span></div>`;
      if (m && m.frames && m.frames.length) {
        h += `<h3>Sampled frames (generated previews; original untouched)</h3><div class="frames">${m.frames.map((f) => `<figure><img alt="frame ${f.time_s}s" src="/api/incidents/${id}/evidence/${eid}/preview/${f.index}">${f.time_s}s · ${f.ocr_chars} chars OCR</figure>`).join("")}</div>`;
      }
      if (m && m.info) h += `<h3>Media details</h3><p class="small mono">${esc(JSON.stringify(m.info))}</p>`;
      if (e.file_type === "image" || e.file_type === "pdf") { /* images are not rendered inline: originals are download-only */ }
      h += `<h3>Machine-extracted text <span class="provtag prov-ocr">OCR / transcription result – unverified</span></h3><pre class="mono small" style="white-space:pre-wrap;max-height:240px;overflow:auto">${esc(e.extracted_text || "(none)")}</pre>`;
      if (canEdit && !e.pasted_kind) {
        h += `<h3>Your correction (optional)</h3><textarea id="corr-text" style="min-height:140px">${esc(e.corrected_text != null ? e.corrected_text : e.extracted_text || "")}</textarea>
          <div style="display:flex;gap:.5rem;margin-top:.5rem;flex-wrap:wrap"><button class="btn sm" id="corr-save" type="button">Save corrected text &amp; re-extract identifiers</button>
          <button class="btn ghost sm" id="reproc" type="button">Reprocess original</button></div><p class="muted small">Corrections are stored separately; the original file and the machine text stay unchanged.</p>`;
      }
      box.innerHTML = h + "</div>";
      const sv = $("corr-save");
      if (sv) sv.addEventListener("click", async () => {
        try { const x = await api(`/api/incidents/${id}/evidence/${eid}/text`, { method: "PATCH", body: { text: $("corr-text").value } }); toast(`Saved. ${x.identifiers_found} identifier candidate(s) updated.`, "ok"); await loadDetails(); runAnalysis(null); }
        catch (er) { toast(er.message, "err"); }
      });
      const rp = $("reproc");
      if (rp) rp.addEventListener("click", async () => {
        loading(rp, true);
        try { await api(`/api/incidents/${id}/evidence/${eid}/reprocess`, { method: "POST" }); toast("Reprocessed.", "ok"); await loadDetails(); openEvidence(eid); runAnalysis(null); }
        catch (er) { toast(er.message, "err"); } finally { loading(rp, false); }
      });
      box.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (er) { box.innerHTML = `<div class="notice bad">${esc(er.message)}</div>`; }
  }

  // ---------- analysis rendering
  function renderAnalysis(a) {
    const t = a.transaction;
    let h = `<div class="card"><h2>Case summary <span class="provtag">rule-based, no AI</span></h2><p>${esc(a.local_summary)}</p>
      ${a.ai_summary ? `<div class="notice ai"><b>${esc(a.ai_summary.label)}</b><br>${esc(a.ai_summary.text || "").replace(/\n/g, "<br>")}<br><span class="small muted">${esc(a.ai_summary.model)} · ${esc(a.ai_summary.created_at)}</span></div>` : ""}</div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Evidence correlation &amp; identifiers</h2><p class="muted small">Every identifier links back to its source. <span class="provtag prov-user">User statement</span><span class="provtag prov-ocr">OCR / transcription</span><span class="provtag prov-db">Database match</span><span class="provtag prov-direct">Direct evidence</span> Extracted values are unverified candidates.</p>`;
    h += a.identifiers.length ? `<div class="tablewrap"><table><tr><th>Type</th><th>Value</th><th>Provenance</th><th>Evidence file(s)</th><th>Also in other reports</th><th>Band</th></tr>${a.identifiers.map((i) =>
      `<tr><td>${esc(i.type_label)}</td><td class="mono">${esc(i.value)}</td><td class="small"><span class="${provCls(i.provenance)}">${esc(i.provenance)}</span>${i.corroboration >= 2 ? ` <span class="badge b-info">${i.corroboration} sources</span>` : ""}</td>
       <td class="small">${esc(i.evidence_file || "—")}</td><td>${i.matches.length ? i.matches.map((m) => `<a href="/incidents/${m.incident_id}">${esc(m.reference)}</a>`).join(", ") : '<span class="muted">none</span>'}</td><td>${i.band ? badge(i.band) : "—"}</td></tr>`).join("")}</table></div>` : '<div class="empty">No identifiers recorded or extracted yet.</div>';
    h += "</div>";
    h += `<div class="card" style="margin-top:1rem"><h2>Investigation leads</h2><p class="muted small">A shared identifier is a lead for review, not proof that anyone acted together.</p>${a.leads.length ? `<ul class="clean">${a.leads.map((l) => `<li>${esc(l.lead)} <span class="provtag">${esc(l.basis)}</span><br><span class="muted small">${esc(l.note)}</span></li>`).join("")}</ul>` : '<div class="empty">No leads yet. Add evidence or identifiers.</div>'}
      ${a.related_cases.length ? `<p class="small">Related cases: ${a.related_cases.map((r) => esc(r)).join(", ")}</p>` : ""}</div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Financial information</h2><dl class="kv"><dt>Loss (user-stated)</dt><dd>${t.amount ? esc(t.currency) + " " + t.amount.toLocaleString() : "Not provided"}</dd><dt>Reference</dt><dd class="mono">${esc(t.transaction_reference || "Not provided")}</dd>
      ${t.amounts_seen_in_evidence.length ? `<dt>Amounts seen in evidence</dt><dd>${t.amounts_seen_in_evidence.map((x) => "₹" + x.toLocaleString()).join(", ")} <span class="provtag prov-ocr">OCR – unverified</span></dd>` : ""}</dl></div>`;
    if (a.message_analysis && a.message_analysis.findings.length) h += `<div class="card" style="margin-top:1rem"><h2>Message / text pattern analysis <span class="provtag">rule-based</span></h2><div class="tablewrap"><table><tr><th>Pattern</th><th>Phrase(s)</th></tr>${a.message_analysis.findings.map((f) => `<tr><td>${esc(f.name)}</td><td class="mono small">${f.phrases.map(esc).join("<br>")}</td></tr>`).join("")}</table></div></div>`;
    const mr = a.media_results.filter((m) => m.kind === "deepfake");
    if (mr.length) h += `<div class="card" style="margin-top:1rem"><h2>Media authenticity analyses</h2>${mr.map((m) => `<p><span class="verdict inc" style="font-size:.95rem">${esc(m.data.category)}</span> <span class="muted small">heuristic, high uncertainty · ${esc(m.created_at)}</span></p>`).join("")}</div>`;
    h += `<div class="card" style="margin-top:1rem"><h2>Missing or pending</h2>${a.missing_evidence.length ? list(a.missing_evidence) : '<p class="muted">Nothing flagged.</p>'}</div><div class="card" style="margin-top:1rem"><h2>Limitations</h2>${list(a.limitations)}</div>`;
    anBox.innerHTML = h;
    $("timeline-box").innerHTML = `<div class="tablewrap"><table><tr><th>Time</th><th>Event</th><th>Source</th><th>Reliability</th></tr>${a.timeline.map((x) => `<tr><td class="mono small">${esc(x.time)}</td><td>${esc(x.event)}</td><td class="small">${esc(x.source)}</td><td class="small muted">${esc(x.reliability)}</td></tr>`).join("")}</table></div>`;
    renderNotes(a.notes);
  }
  function renderNotes(notes) {
    const b = $("notes-box");
    b.innerHTML = notes.length ? notes.map((n) => `<div class="notice" style="margin:.4rem 0"><span class="muted small">${esc(n.created_at)}</span><br>${esc(n.note).replace(/\n/g, "<br>")} ${canEdit ? `<button class="btn ghost sm note-del" data-id="${n.id}" type="button" style="float:right">Delete</button>` : ""}</div>`).join("") : '<div class="empty">No notes yet.</div>';
    b.querySelectorAll(".note-del").forEach((x) => x.addEventListener("click", async () => { try { await api(`/api/incidents/${id}/notes/${x.dataset.id}`, { method: "DELETE" }); loadAnalysis(); } catch (e) { toast(e.message, "err"); } }));
  }
  async function loadAnalysis() { try { renderAnalysis((await api(`/api/incidents/${id}/analysis`)).analysis); } catch (e) { anBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; } }
  async function runAnalysis(btn) {
    if (btn) loading(btn, true);
    try { const r = await api(`/api/incidents/${id}/analyze`, { method: "POST" }); renderAnalysis(r.analysis); await loadDetails(); if (r.reprocessed) toast(`Re-processed ${r.reprocessed} evidence file(s).`, "ok"); }
    catch (e) { anBox.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; toast(e.message, "err"); }
    finally { if (btn) loading(btn, false); }
  }
  $("analyze-btn").addEventListener("click", (e) => runAnalysis(e.currentTarget));
  const ai = $("ai-btn");
  if (ai) ai.addEventListener("click", async () => {
    if (!aiOn) { toast("Gemini is not configured. Set GEMINI_API_KEY in .env to enable this optional feature.", "err"); return; }
    if (!confirm("This sends a redacted summary of this case (description, identifiers, missing items) to Google Gemini. Continue?")) return;
    loading(ai, true);
    try { await api(`/api/incidents/${id}/ai-summary`, { method: "POST" }); toast("AI summary added (labelled as AI-generated).", "ok"); loadAnalysis(); }
    catch (e) { toast(e.message, "err"); } finally { loading(ai, false); }
  });

  // ---------- upload / paste
  if (canEdit) {
    const dz = $("dropzone"), input = $("file-input"), status = $("upload-status");
    async function upload(files) {
      if (!files.length) return;
      const fd = new FormData(); [...files].forEach((f) => fd.append("files", f));
      status.innerHTML = '<div class="loading-line">Uploading and processing… (OCR, frame extraction and transcription can take a while for large files)</div>';
      let r;
      try { r = await api(`/api/incidents/${id}/evidence`, { method: "POST", body: fd }); }
      catch (e) { r = e.data && e.data.results ? e.data : null; if (!r) { status.innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; toast(e.message, "err"); return; } }
      status.innerHTML = r.results.map((x) => x.accepted
        ? `<div class="notice ok" style="margin-top:.4rem">✔ ${esc(x.filename)} – ${esc(x.evidence.processing_status.replace(/_/g, " "))}${x.identifiers_found ? `, ${x.identifiers_found} identifier candidate(s)` : ""}${x.qr_found ? ", QR code decoded" : ""}${x.evidence.processing_error ? ` – ${esc(x.evidence.processing_error)}` : ""}</div>`
        : `<div class="notice bad" style="margin-top:.4rem">✘ ${esc(x.filename)} – ${esc(x.error)}</div>`).join("");
      await loadDetails(); loadAnalysis();
    }
    dz.addEventListener("click", () => input.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
    input.addEventListener("change", () => { upload(input.files); input.value = ""; });
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
    dz.addEventListener("drop", (e) => upload(e.dataTransfer.files));
    $("paste-btn").addEventListener("click", async (e) => {
      const btn = e.currentTarget, content = $("paste-text").value.trim();
      if (!content) { toast("Paste some text first.", "err"); return; }
      loading(btn, true);
      try { const r = await api(`/api/incidents/${id}/evidence/text`, { method: "POST", body: { kind: $("paste-kind").value, title: $("paste-title").value, content } });
        toast(`Text added. ${r.identifiers_found} identifier candidate(s) found.`, "ok"); $("paste-text").value = ""; await loadDetails(); loadAnalysis(); }
      catch (er) { toast(er.message, "err"); } finally { loading(btn, false); }
    });
    const del = $("delete-btn");
    if (del) del.addEventListener("click", async () => {
      if (!confirm("Delete this case and all its evidence files? This cannot be undone.")) return;
      try { await api(`/api/incidents/${id}`, { method: "DELETE" }); toast("Case deleted.", "ok"); setTimeout(() => (location.href = "/cases"), 600); } catch (e) { toast(e.message, "err"); }
    });
    const ss = $("status-save");
    if (ss) ss.addEventListener("click", async () => { try { const r = await api(`/api/incidents/${id}/status`, { method: "PATCH", body: { case_status: $("status-sel").value } }); $("status-badge").textContent = $("status-sel").selectedOptions[0].text; toast(r.note, "ok"); } catch (e) { toast(e.message, "err"); } });
    $("note-btn").addEventListener("click", async () => {
      const note = $("note-text").value.trim(); if (!note) return;
      try { const r = await api(`/api/incidents/${id}/notes`, { method: "POST", body: { note } }); $("note-text").value = ""; renderNotes(r.notes.map((n) => n)); } catch (e) { toast(e.message, "err"); }
    });
  }

  // ---------- package
  $("pkg-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget; loading(btn, true);
    $("pkg-out").innerHTML = '<div class="loading-line">Building report and evidence package…</div>';
    try {
      const r = await api(`/api/incidents/${id}/package`, { method: "POST" });
      $("pkg-out").innerHTML = `<div class="dl"><a class="btn big" href="${r.pdf_url}"><span class="t">⬇ Download PDF Report</span><span class="s">${esc(r.pdf_name)}</span></a>
        <a class="btn big purple" href="${r.zip_url}"><span class="t">⬇ Download Evidence Package (ZIP)</span><span class="s">${esc(r.zip_name)}</span></a></div>
        <p class="small muted" style="margin-top:.7rem">PDF SHA-256: <span class="mono">${esc(r.pdf_sha256)}</span><br>ZIP SHA-256: <span class="mono">${esc(r.zip_sha256)}</span><br>Hashes show the files are unchanged since generation; they are not legal chain-of-custody certification.</p>
        ${r.hash_mismatches.length ? `<div class="notice bad">Hash mismatch for: ${r.hash_mismatches.map(esc).join(", ")}</div>` : ""}`;
      if (!root.dataset.pkgNote) { toast("Package ready. Now complete your complaint on the official portal.", "ok"); }
      $("status-badge").textContent = "Report generated";
      $("next-steps").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (er) { $("pkg-out").innerHTML = `<div class="notice bad">${esc(er.message)}</div>`; toast(er.message, "err"); }
    finally { loading(btn, false); }
  });

  loadDetails(); loadAnalysis();
})();
