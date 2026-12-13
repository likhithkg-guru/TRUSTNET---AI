(function () {
  const { api, toast, loading } = window.TN;
  document.querySelectorAll(".gen-pkg").forEach((b) => b.addEventListener("click", async () => {
    loading(b, true);
    try {
      const r = await api(`/api/incidents/${b.dataset.id}/package`, { method: "POST" });
      document.getElementById("out-" + b.dataset.id).innerHTML = `<a class="btn sm" href="${r.pdf_url}">PDF</a> <a class="btn sm" href="${r.zip_url}">ZIP</a>`;
      toast("Package generated.", "ok");
    } catch (e) { toast(e.message, "err"); }
    finally { loading(b, false); }
  }));
  const purge = document.getElementById("purge");
  if (purge) purge.addEventListener("click", async () => {
    if (!confirm("Delete all private cases older than the retention period?")) return;
    try { const r = await api("/api/purge-expired", { method: "POST" }); toast(`Purged ${r.deleted} case(s).`, "ok"); }
    catch (e) { toast(e.message, "err"); }
  });
})();
