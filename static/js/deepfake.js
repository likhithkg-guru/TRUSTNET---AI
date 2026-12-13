(function () {
  const { api, toast, loading, esc } = window.TN;
  const drop = document.getElementById("df-drop"), input = document.getElementById("df-file"), nameEl = document.getElementById("df-name"), out = document.getElementById("df-result");
  let file = null;
  const pick = (f) => { if (f) { file = f; nameEl.textContent = `${f.name} · ${(f.size / 1048576).toFixed(1)} MB`; } };
  drop.addEventListener("click", () => input.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter") input.click(); });
  input.addEventListener("change", () => pick(input.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => pick(e.dataTransfer.files[0]));

  document.getElementById("df-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector("button[type=submit]");
    if (!file) { toast("Choose a video first.", "err"); return; }
    if (file.size > 100 * 1024 * 1024) { toast("Video is larger than 100 MB.", "err"); return; }
    const fd = new FormData(); fd.append("file", file); fd.append("incident_id", document.getElementById("df-case").value);
    loading(btn, true); out.innerHTML = '<div class="card"><div class="loading-line">Analysing frames, metadata and audio… this can take up to a minute for long videos.</div><div class="skeleton"></div><div class="skeleton"></div></div>';
    try {
      const r = (await api("/api/deepfake/analyze", { method: "POST", body: fd })).result, v = r.video;
      const cls = r.category.startsWith("Potential") ? "pos" : r.category.startsWith("No strong") ? "neg" : "inc";
      let h = `<div class="card result"><h2>Preliminary assessment</h2><div class="verdict ${cls}">${esc(r.category)}</div>
        <p class="muted" style="margin:.6rem 0 0">${r.reasons.map(esc).join(" ")} <b>Uncertainty: ${esc(r.uncertainty)}.</b> This is not proof either way.</p>
        ${r.stored_to_case ? `<p class="small muted">Saved to case ${esc(r.stored_to_case)}.</p>` : '<p class="small muted">Not stored: the temporary file was deleted.</p>'}</div>
        <div class="card" style="margin-top:1rem"><h2>Video details</h2><dl class="kv"><dt>File</dt><dd>${esc(r.filename)}</dd><dt>Resolution</dt><dd>${v.width}×${v.height}</dd><dt>Frame rate</dt><dd>${v.fps}</dd><dt>Duration</dt><dd>${v.duration_s ?? "unknown"} s</dd>
        <dt>Codecs</dt><dd>${esc(v.video_codec || "?")} / ${esc(v.audio_codec || "no audio")}</dd><dt>Frames analysed</dt><dd>${v.frames_analysed} (every ${v.frame_stride}); face found in ${v.frames_with_face}</dd>
        <dt>Metadata tags</dt><dd class="mono">${Object.keys(v.tags || {}).length ? Object.entries(v.tags).map(([k, x]) => esc(k + ": " + x)).join("<br>") : "none found"}</dd><dt>A/V sync check</dt><dd>${esc(r.av_sync_status)}</dd></dl></div>`;
      if (r.thumbnails.length) h += `<div class="card" style="margin-top:1rem"><h2>Frame previews</h2><div class="frames">${r.thumbnails.map((t) => `<figure><img alt="frame at ${t.time_s}s" src="${t.data_url}">${t.time_s}s · ${t.face_detected ? "face region outlined" : "no face detected"}</figure>`).join("")}</div></div>`;
      h += `<div class="card" style="margin-top:1rem"><h2>Methods &amp; indicators</h2><p class="muted small">Methods: ${r.methods.map(esc).join(" · ")}</p><div class="tablewrap"><table><tr><th>Check</th><th>Measured</th><th>Threshold used</th><th>Level</th><th>Meaning</th></tr>
        ${r.indicators.map((i) => `<tr><td>${esc(i.name)}<br><span class="muted small">${esc(i.method)}</span></td><td class="mono">${esc(i.value)}</td><td class="small">${esc(i.threshold)}</td><td class="lvl-${i.level}">${esc(i.level)}</td><td class="small">${esc(i.explanation)}</td></tr>`).join("")}</table></div></div>
        <div class="card" style="margin-top:1rem"><h2>Technical limitations</h2><ul class="clean">${r.limitations.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>`;
      out.innerHTML = h;
    } catch (err) { out.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`; toast(err.message, "err"); }
    finally { loading(btn, false); }
  });
})();
