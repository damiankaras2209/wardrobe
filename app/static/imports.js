// Server-side drafts survive closing the dialog, refreshing, or stopping the worker.
const review = $("#review"), batches = $("#batches"), inbox = $("#review-open");
let importProfile, revision = 0, manualImport = null, uploads = 0;
const importPath = (pid, id) => `/profiles/${pid}/imports${id ? "/" + id : ""}`;

function workerStatus(s) {
  const box = $("#status");
  const missing = s?.waiting_for || {};
  const update = !!(s?.worker_online && (missing.analyze || missing.selection));
  const blocked = Object.keys(missing).length > 0;
  box.className = s?.worker_online && !blocked ? "connected" : "";
  $("#worker-download").hidden = !update;
  let text = "Server unavailable · Worker status unknown";
  if (s) {
    const eta = s.eta_seconds;
    const estimate = !s.pending && !s.running ? "Idle" : eta == null ? "" :
      eta >= 60 ? `~${Math.ceil(eta / 60)} min` : `~${Math.max(1, eta)} s`;
    const types = { analyze: "Analyzing", cutout: "Preparing", render: "Rendering" };
    const work = [...new Set(s.active.map(kind => types[kind]))].join(", ");
    const state = !s.worker_online ? "Worker offline" : blocked ? "Worker connected" : "Worker online";
    text = [state, work, `${s.running} active`, `${s.pending} queued`, estimate].filter(Boolean).join(" · ");
    if (update) {
      const tasks = [missing.analyze && "photo analysis", missing.selection && "garment cutouts"].filter(Boolean);
      text += " · Update worker for " + tasks.join(" and ") + ". Run setup.bat, then run.bat.";
    }
    if (s.worker_online && missing.cutout && !update) text += " · Start a cutout worker";
    if (s.worker_online && s.needs_render_worker) text += " · Enable try-on";
    if (s.flatlays_online && !blocked) text += " · AI flat lays online";
  }
  if (box.textContent !== text) box.textContent = text;
}

function showImportError(error) {
  $("#transfer").textContent = error.message;
}
function openReview() {
  if (!review.open) review.showModal();
}
inbox.onclick = () => { openReview(); refreshImports().catch(showImportError); };
$("#review-close").onclick = () => review.close();

async function analyzeFiles(files) {
  const pid = state.pid;
  if (isOpen("#item-dlg")) $("#item-dlg").close();
  openReview();
  uploads++;
  const errors = [];
  for (const [i, file] of files.entries()) {
    if (state.pid === pid) $("#transfer").textContent = `Uploading ${i+1} of ${files.length}…`;
    const data = new FormData();
    data.append("photo", file);
    try {
      await api(importPath(pid), { method: "POST", body: data });
      await refreshImports();
    } catch (err) { errors.push(file.name + " · " + err.message); }
  }
  uploads--;
  if (state.pid === pid) $("#transfer").textContent = errors.join(" • ");
  pollStatus();
}

async function refreshImports() {
  const pid = state.pid;
  if (pid !== importProfile) {
    importProfile = pid;
    inbox.hidden = true;
    batches.replaceChildren();
    $("#transfer").textContent = "";
  }
  if (pid == null) return;
  const stamp = ++revision;
  const rows = await api(importPath(pid));
  if (state.pid !== pid || revision !== stamp) return;
  // Patch only changed batches. Never replace a form while someone is editing it.
  for (const node of [...batches.children]) {
    if (!rows.some(row => row.id === Number(node.dataset.id))) node.remove();
  }
  for (const row of rows) {
    const old = batches.querySelector(`[data-id="${row.id}"]`);
    if (old?.dataset.status === row.status) continue;
    const node = batchCard(row, pid);
    if (old) old.replaceWith(node);
    else batches.append(node);
  }
  inbox.hidden = !rows.length;
  inbox.textContent = `Review photos (${rows.length})`;
}

function garmentForm(part, index) {
  const form = el("form", { className: "proposal" });
  form.onsubmit = e => e.preventDefault();
  const use = el("input", { type: "checkbox", checked: true, name: "use" });
  form.append(el("label", { className: "include" }, use, "Include item " + (index + 1)),
    el("img", { src: part.cutout_url, alt: part.name }));
  form.append(photoControls(part, $("img", form)));
  for (const key of ["name", "category", "color", "season", "notes"]) {
    const choices = key === "category" ? state.meta.categories : key === "season" ? state.meta.seasons : null;
    const input = choices ? el("select", { name: key }) :
      el("input", { name: key, value: part[key], required: key === "name",
        maxLength: { name: 120, color: 40, notes: 1000 }[key] });
    if (choices) fillSelect(input, choices, part[key]);
    form.append(el("label", {}, label(key), input));
  }
  garmentDetails(form, part, form.elements.category.closest("label"));
  use.onchange = () => form.classList.toggle("skipped", !use.checked);
  return form;
}

function batchCard(row, pid) {
  const path = importPath(pid, row.id);
  const card = el("section", { className: "batch" });
  card.dataset.id = row.id;
  card.dataset.status = row.status;
  const ready = row.status === "ready";
  const title = { pending: "Waiting for analysis", running: "Finding clothing…", failed: "Analysis failed",
    ready: `${row.parts.length} ${row.parts.length === 1 ? "item" : "items"} detected` }[row.status];
  card.append(el("div", { className: "batch-title" }, el("img", { src: row.photo_url, alt: "Source photo" }),
    el("div", {}, el("strong", {}, title), el("div", {}, row.error || (ready ?
      "Check the cutouts and suggested details. Uncheck anything you don’t want." :
      "You can close this window and return later.")))));
  const forms = row.parts.map(garmentForm);
  if (ready) card.append(el("div", { className: "proposals" }, ...forms));
  const error = el("div", { className: "error", role: "alert" });
  const actions = el("div", { className: "batch-actions" });
  function action(title, style, run) {
    const button = el("button", { className: style, textContent: title });
    button.onclick = async () => {
      error.textContent = "";
      for (const b of actions.children) b.disabled = true;
      try { await run(); }
      catch (err) { error.textContent = err.message; }
      finally { for (const b of actions.children) b.disabled = false; }
    };
    actions.append(button);
  }
  async function finish() {
    await refreshImports();
    if (!batches.children.length && !uploads) review.close();
    pollStatus();
  }
  action("Discard", "plain", async () => {
    await api(path + "/discard", { method: "POST" });
    await finish();
  });
  action("Add as one item", "ghost single", async () => {
    const response = await fetch(row.photo_url);
    if (!response.ok) throw new Error("Cannot load original photo.");
    const blob = await response.blob();
    if (state.pid !== pid || !review.open) return;
    review.close();
    openItem(null);
    manualImport = path;
    setFile(new File([blob], "photo.jpg", { type: "image/jpeg" }));
  });
  if (row.status === "failed") action("Retry", "", async () => {
    await api(path + "/retry", { method: "POST" });
    await refreshImports();
  });
  if (ready) action("Save selected", "approve", async () => {
    const items = [];
    for (const [index, form] of forms.entries()) {
      if (!form.elements.use.checked) continue;
      if (!form.reportValidity()) return;
      items.push({ index, ...Object.fromEntries(new FormData(form)) });
    }
    if (!items.length) throw new Error("Select at least one item.");
    await api(path + "/approve", jsonOpts("POST", { items }));
    if (pid === state.pid) {
      state.cat = draft.filter = "all";
      draft.section = Object.keys(sections).find(key => sections[key].includes(items[0].category)) || "Garments";
      await loadContent();
    }
    await finish();
  });
  card.append(error, actions);
  return card;
}

async function finishManual() {
  if (!manualImport) return;
  const path = manualImport;
  manualImport = null;
  try {
    await api(path + "/discard", { method: "POST" });
    await refreshImports();
  } catch (err) { showImportError(err); }
}

// A native modal covers every ordinary stacking context. Keep the one live status
// bar in the topmost dialog, including nested comparison and zoom dialogs.
const workerBar = $("#worker-bar"), dialogs = [];
const modalChanges = new MutationObserver(changes => {
  for (const { target } of changes) {
    const index = dialogs.indexOf(target);
    if (index >= 0) dialogs.splice(index, 1);
    if (target.open) dialogs.push(target);
  }
  (dialogs.at(-1) || document.body).append(workerBar);
});
document.querySelectorAll("dialog").forEach(d => modalChanges.observe(d, { attributes: true, attributeFilter: ["open"] }));
new ResizeObserver(() => {
  document.documentElement.style.setProperty("--worker-height", workerBar.offsetHeight + "px");
}).observe(workerBar);
