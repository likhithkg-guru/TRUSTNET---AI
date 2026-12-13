(function () {
  const { api, toast, loading, esc } = window.TN;
  const form = document.getElementById("incident-form"), idEl = document.getElementById("f-id");
  let step = 1;
  const FIELDS = ["category", "title", "description", "incident_date", "amount", "payment_method", "bank_name", "transaction_date",
    "transaction_reference", "suspected_upi", "suspected_phone", "suspected_url", "suspected_fraudster_info", "victim_label",
    "contact_info", "other_details"];
  const LABELS = { category: "Category", title: "Title", description: "Description", incident_date: "Incident time", amount: "Loss (₹)",
    payment_method: "Payment method", bank_name: "Bank / provider", transaction_date: "Transaction time", transaction_reference: "Transaction reference",
    suspected_upi: "UPI ID", suspected_phone: "Phone", suspected_url: "URL", suspected_fraudster_info: "Suspected fraudster info",
    victim_label: "Your name/alias", contact_info: "Contact", other_details: "Other details" };
  const val = (n) => (form.elements[n] ? form.elements[n].value.trim() : "");
  const payload = (draft) => { const o = { draft }; FIELDS.forEach((n) => (o[n] = val(n))); return o; };

  function show(n) {
    step = n;
    document.querySelectorAll(".wstep").forEach((s) => s.classList.toggle("active", +s.dataset.s === n));
    document.querySelectorAll(".step").forEach((s) => { s.classList.toggle("active", +s.dataset.s === n); s.classList.toggle("done", +s.dataset.s < n); });
    document.getElementById("btn-back").style.visibility = n === 1 ? "hidden" : "visible";
    document.getElementById("btn-next").style.display = n === 4 ? "none" : "";
    document.getElementById("btn-submit").style.display = n === 4 ? "" : "none";
    if (n === 4) {
      document.getElementById("review").innerHTML = '<dl class="kv">' + FIELDS.filter((f) => val(f)).map((f) => `<dt>${LABELS[f]}</dt><dd style="white-space:pre-wrap">${esc(val(f))}</dd>`).join("") + "</dl>";
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  function validStep() {
    if (step === 1 && (!val("title") || !val("description"))) { toast("Please add a title and describe what happened.", "err"); return false; }
    return true;
  }
  document.getElementById("btn-next").addEventListener("click", () => { if (validStep()) show(step + 1); });
  document.getElementById("btn-back").addEventListener("click", () => show(Math.max(1, step - 1)));
  document.querySelectorAll(".step").forEach((s) => s.addEventListener("click", () => { if (+s.dataset.s <= step || validStep()) show(+s.dataset.s); }));

  async function save(draft, btn) {
    loading(btn, true);
    try {
      const id = idEl.value;
      const r = await api(id ? `/api/incidents/${id}` : "/api/incidents", { method: id ? "PUT" : "POST", body: payload(draft) });
      idEl.value = r.incident.id;
      if (draft) toast("Draft saved. You can resume it later from this page or Case Management.", "ok");
      else { toast("Case submitted. Opening your case workspace…", "ok"); setTimeout(() => (location.href = r.url), 600); }
    } catch (e) { toast(e.message, "err"); }
    finally { loading(btn, false); }
  }
  document.getElementById("btn-draft").addEventListener("click", (e) => {
    if (!val("title")) { toast("Add at least a title to save a draft.", "err"); return; }
    save(true, e.currentTarget);
  });
  form.addEventListener("submit", (e) => { e.preventDefault(); if (!val("title") || !val("description")) { toast("Title and description are required.", "err"); show(1); return; } save(false, document.getElementById("btn-submit")); });

  const draft = new URLSearchParams(location.search).get("draft");
  if (draft) api(`/api/incidents/${encodeURIComponent(draft)}`).then((r) => {
    const i = r.incident; idEl.value = i.id;
    FIELDS.forEach((n) => { if (form.elements[n] && i[n] != null) form.elements[n].value = String(i[n]).replace(/^\(draft - not yet described\)$/, ""); });
    toast("Draft loaded.", "ok");
  }).catch((e) => toast(e.message, "err"));
  show(1);
})();
