const $ = (s, r = document) => r.querySelector(s);
const state = {
  profiles: [], pid: null, meta: { categories: [], seasons: [] }, view: "clothes", cat: "all",
  items: [], photos: [], outfits: [], build: null, editing: null, file: null, queue: [], busy: null,
};

async function api(path, opts) {
  const r = await fetch("/api" + path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error || msg; } catch (e) {}
    throw new Error(msg);
  }
  return r.status === 204 ? null : r.json();
}
const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const label = s => s.charAt(0).toUpperCase() + s.slice(1).replace("-", " ");
function el(tag, props = {}, ...kids) {
  const e = Object.assign(document.createElement(tag), props);
  kids.forEach(k => e.append(k));
  return e;
}
function remember(key, value) { try { value == null ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch (e) {} }
function recall(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
const isOpen = sel => $(sel).open;

async function loadProfiles() {
  state.profiles = await api("/profiles");
  const saved = Number(recall("profile"));
  if (!state.profiles.some(p => p.id === state.pid)) {
    state.pid = (state.profiles.find(p => p.id === saved) || state.profiles[0] || {}).id ?? null;
  }
  const sel = $("#profile");
  sel.replaceChildren(...state.profiles.map(p => el("option", { value: p.id, textContent: p.name, selected: p.id === state.pid })));
  sel.hidden = !state.profiles.length;
  remember("profile", state.pid);
  await loadContent();
}

async function loadContent() {
  if (state.pid == null) { state.items = []; state.photos = []; state.outfits = []; return render(); }
  if (state.view === "people") state.photos = await api(`/profiles/${state.pid}/people`);
  else state.items = await api(`/profiles/${state.pid}/items`);
  if (state.view === "outfits") state.outfits = await api(`/profiles/${state.pid}/outfits`);
  render();
}

function render() {
  const view = state.view, clothes = view === "clothes";
  document.querySelectorAll("#views button").forEach(b => b.classList.toggle("on", b.dataset.view === view));
  const cats = ["all", ...state.meta.categories];
  $("#cats").hidden = !clothes;
  $("#cats").replaceChildren(...cats.map(c => {
    const b = el("button", { textContent: c === "all" ? "All" : label(c), className: c === state.cat ? "on" : "" });
    b.onclick = () => { state.cat = c; render(); };
    return b;
  }));
  const list = clothes ? state.items.filter(i => state.cat === "all" || i.category === state.cat)
    : view === "outfits" ? state.outfits : state.photos;
  const empty = $("#empty");
  empty.hidden = list.length > 0;
  empty.textContent = state.pid == null ? "Create a profile to start (⚙ at the top)."
    : clothes ? "No clothes here yet. Tap + or drop photos here."
    : view === "outfits" ? (state.items.length ? "No outfits yet. Tap + to put one together." : "Add some clothes first, then build outfits here.")
    : "No photos yet. Tap + or drop a full-body photo of yourself here.";
  $("#add").hidden = state.pid == null;
  $("#grid").replaceChildren(...list.map(x => {
    if (view === "outfits") {
      const card = el("button", { className: "card", type: "button" }, flatLay(x.items));
      card.append(el("div", { className: "info" }, x.name || "Outfit", el("small", { textContent: x.items.map(i => i.name).join(", ") })));
      card.onclick = () => openBuilder(x);
      return card;
    }
    const img = el("img", { src: x.thumb_url, alt: x.name || "Photo of me", loading: "lazy" });
    const card = el("button", { className: "card", type: "button" }, img);
    if (clothes) card.append(el("div", { className: "info" }, x.name, el("small", { textContent: [label(x.category), x.color].filter(Boolean).join(" · ") })));
    card.onclick = () => clothes ? openItem(x) : openBig(x);
    return card;
  }));
}

// ----- flat lay: items placed like clothes laid out on the floor -----
// Slot = [left, top, width, height] in percent of a 3:4 canvas.
const SLOTS = {
  top: [16, 3, 50, 38], outerwear: [50, 6, 46, 42], bottom: [22, 42, 46, 40],
  "one-piece": [20, 4, 60, 68], shoes: [24, 83, 52, 15], accessory: [70, 52, 26, 26],
};
const SLOTS_DRESS = {
  "one-piece": [14, 4, 56, 74], outerwear: [56, 6, 42, 44], accessory: [74, 30, 22, 18],
  top: [72, 52, 26, 20], bottom: [72, 74, 26, 20], shoes: [24, 83, 52, 15],
};
function flatLay(items) {
  const root = el("div", { className: "flat" });
  if (!items.length) { root.append(el("p", { className: "hint", textContent: "Pick items below" })); return root; }
  const slots = items.some(i => i.category === "one-piece") ? SLOTS_DRESS : SLOTS;
  for (const [cat, [l, t, w, h]] of Object.entries(slots)) {
    const group = items.filter(i => i.category === cat);
    if (!group.length) continue;
    const slot = el("div", { className: "slot" });
    slot.style.cssText = `left:${l}%;top:${t}%;width:${w}%;height:${h}%`;
    // Photos without a cutout yet keep their background; multiply hides a white one.
    group.forEach(i => slot.append(el("img", { src: i.cutout_url || i.photo_url, alt: i.name, className: i.cutout_url ? "" : "raw" })));
    root.append(slot);
  }
  return root;
}

// ----- outfit builder -----
function openBuilder(outfit) {
  state.build = { id: outfit ? outfit.id : null, ids: outfit ? outfit.items.map(i => i.id) : [], cat: "all" };
  $("#outfit-title").textContent = outfit ? "Edit outfit" : "New outfit";
  $("#outfit-name").value = outfit ? outfit.name : "";
  $("#outfit-error").textContent = "";
  $("#outfit-delete").hidden = !outfit;
  renderBuilder();
  $("#outfit-dlg").showModal();
}
function renderBuilder() {
  const bd = state.build;
  const chosen = bd.ids.map(id => state.items.find(i => i.id === id)).filter(Boolean);
  $("#outfit-preview").replaceChildren(flatLay(chosen));
  $("#outfit-cats").replaceChildren(...["all", ...state.meta.categories].map(c => {
    const b = el("button", { type: "button", textContent: c === "all" ? "All" : label(c), className: c === bd.cat ? "on" : "" });
    b.onclick = () => { bd.cat = c; renderBuilder(); };
    return b;
  }));
  const shown = state.items.filter(i => bd.cat === "all" || i.category === bd.cat);
  $("#outfit-picker").replaceChildren(...(shown.length ? shown : []).map(i => {
    const b = el("button", { type: "button", className: "pick" + (bd.ids.includes(i.id) ? " on" : ""), title: i.name },
      el("img", { src: i.thumb_url, alt: "" }), el("span", { textContent: i.name }));
    b.onclick = () => {
      bd.ids = bd.ids.includes(i.id) ? bd.ids.filter(x => x !== i.id) : [...bd.ids, i.id];
      renderBuilder();
    };
    return b;
  }));
  if (!shown.length) $("#outfit-picker").append(el("p", { className: "hint", textContent: "Nothing in this category yet." }));
}
function surprise() {
  const by = c => state.items.filter(i => i.category === c);
  const pick = a => a[Math.floor(Math.random() * a.length)];
  const chosen = [], tops = by("top"), bottoms = by("bottom"), dresses = by("one-piece");
  if (dresses.length && (!(tops.length && bottoms.length) || Math.random() < 0.25)) chosen.push(pick(dresses));
  else { if (tops.length) chosen.push(pick(tops)); if (bottoms.length) chosen.push(pick(bottoms)); }
  if (by("shoes").length) chosen.push(pick(by("shoes")));
  if (by("outerwear").length && Math.random() < 0.4) chosen.push(pick(by("outerwear")));
  state.build.ids = chosen.map(i => i.id);
  renderBuilder();
}
$("#outfit-shuffle").onclick = surprise;
$("#outfit-clear").onclick = () => { state.build.ids = []; renderBuilder(); };
$("#outfit-cancel").onclick = () => $("#outfit-dlg").close();
$("#outfit-save").onclick = async () => {
  const bd = state.build, err = $("#outfit-error");
  if (!bd.ids.length) { err.textContent = "Pick at least one item."; return; }
  const body = { name: $("#outfit-name").value, item_ids: bd.ids };
  try {
    if (bd.id) await api(`/outfits/${bd.id}`, jsonOpts("PATCH", body));
    else await api(`/profiles/${state.pid}/outfits`, jsonOpts("POST", body));
    $("#outfit-dlg").close();
    await loadContent();
  } catch (e) { err.textContent = e.message; }
};
$("#outfit-delete").onclick = async () => {
  if (!confirm("Delete this outfit? The clothes stay.")) return;
  try { await api(`/outfits/${state.build.id}`, { method: "DELETE" }); $("#outfit-dlg").close(); await loadContent(); }
  catch (e) { $("#outfit-error").textContent = e.message; }
};

// ----- worker status (background removal runs on the desktop) -----
async function pollStatus() {
  try {
    const s = await api("/status");
    const waiting = s.pending + s.running;
    const box = $("#status");
    box.hidden = waiting === 0;
    box.textContent = !waiting ? "" : s.worker_online
      ? `Desktop worker is removing backgrounds (${waiting} left)…`
      : `${waiting} photo${waiting > 1 ? "s" : ""} waiting for the desktop worker, which is offline.`;
    if (state.busy !== null && waiting !== state.busy && state.pid != null && !isOpen("#item-dlg") && !isOpen("#outfit-dlg")) await loadContent();
    state.busy = waiting;
  } catch (e) { /* server restarting: try again next time */ }
}
setInterval(pollStatus, 5000);

// ----- clothing dialog -----
function bindPick(root, onFiles) {
  root.querySelectorAll("input[type=file]").forEach(inp => inp.onchange = () => {
    const files = [...inp.files];
    inp.value = "";
    if (files.length) onFiles(files);
  });
}
function fillSelect(sel, values, current) {
  sel.replaceChildren(...values.map(v => el("option", { value: v, textContent: label(v), selected: v === current })));
}
function showCutStatus(item) {
  const note = $("#cut-status"), retry = $("#cut-retry"), cut = $("#cutout");
  cut.hidden = !(item && item.cutout_url);
  if (item && item.cutout_url) cut.src = item.cutout_url;
  const text = !item ? "" : {
    pending: "Background removal is waiting for the desktop worker.",
    running: "Background is being removed…",
    failed: "Background removal failed: " + item.cutout_error,
  }[item.cutout_status] || "";
  note.hidden = !text; note.textContent = text;
  retry.hidden = !item || !["failed", "done"].includes(item.cutout_status);
}
function openItem(item) {
  const dlg = $("#item-dlg"), f = $("#item-form");
  state.editing = item || null; state.file = null;
  $("#item-error").textContent = "";
  $("#item-title").textContent = item ? "Edit clothing" : "Add clothing";
  f.reset();
  fillSelect(f.category, state.meta.categories, item ? item.category : (state.cat !== "all" ? state.cat : "top"));
  fillSelect(f.season, state.meta.seasons, item ? item.season : "all");
  if (item) { f.name.value = item.name; f.color.value = item.color; f.notes.value = item.notes; }
  $("#pick").hidden = !!item;
  $("#fields").hidden = !item;
  $("#item-save").hidden = !item;
  $("#item-delete").hidden = !item;
  const pv = $("#preview");
  pv.hidden = !item;
  pv.src = item ? item.photo_url : "";
  showCutStatus(item);
  const note = $("#queue-note");
  note.hidden = !(state.queue.length && !item);
  note.textContent = `${state.queue.length} more photo${state.queue.length === 1 ? "" : "s"} waiting after this one.`;
  if (!dlg.open) dlg.showModal();
}
function setFile(file) {
  state.file = file;
  const pv = $("#preview");
  pv.src = URL.createObjectURL(file); pv.hidden = false;
  $("#pick").hidden = true; $("#fields").hidden = false; $("#item-save").hidden = false;
  $("#item-form").name.focus();
}
// Take the next photo from the queue, or close the dialog when there is none.
function nextQueued() {
  const file = state.queue.shift();
  if (!file) { if (isOpen("#item-dlg")) $("#item-dlg").close(); return; }
  openItem(null);
  setFile(file);
}
// Photos from "choose file" (several allowed), the camera, or drag and drop.
function addFiles(files) {
  files = files.filter(f => f.type.startsWith("image/"));
  if (!files.length || state.pid == null || state.view === "outfits" || isOpen("#outfit-dlg")) return;
  if (state.view === "people" || isOpen("#people-dlg")) return uploadPeople(files);
  if (isOpen("#item-dlg") && state.editing) return; // editing another item
  if (isOpen("#item-dlg") && state.file) { // already filling in a form: line these up for after it
    state.queue.push(...files);
    $("#queue-note").hidden = false;
    $("#queue-note").textContent = `${state.queue.length} more photo${state.queue.length === 1 ? "" : "s"} waiting after this one.`;
    return;
  }
  state.queue.push(...files);
  nextQueued();
}
bindPick($("#pick"), addFiles);
$("#item-cancel").onclick = () => { state.queue = []; $("#item-dlg").close(); };
$("#item-dlg").addEventListener("close", () => { state.queue = []; });
$("#item-form").onsubmit = async e => {
  e.preventDefault();
  const f = e.target, btn = $("#item-save");
  const data = { name: f.name.value, category: f.category.value, season: f.season.value, color: f.color.value, notes: f.notes.value };
  btn.disabled = true; $("#item-error").textContent = "";
  try {
    if (state.editing) await api(`/items/${state.editing.id}`, jsonOpts("PATCH", data));
    else {
      const fd = new FormData();
      Object.entries(data).forEach(([k, v]) => fd.append(k, v));
      fd.append("photo", state.file);
      await api(`/profiles/${state.pid}/items`, { method: "POST", body: fd });
    }
    state.file = null;
    await loadProfiles();
    if (state.queue.length) nextQueued(); else $("#item-dlg").close();
    pollStatus();
  } catch (err) { $("#item-error").textContent = err.message; }
  btn.disabled = false;
};
$("#item-delete").onclick = async () => {
  if (!confirm(`Delete "${state.editing.name}"?`)) return;
  try { await api(`/items/${state.editing.id}`, { method: "DELETE" }); $("#item-dlg").close(); await loadProfiles(); }
  catch (err) { $("#item-error").textContent = err.message; }
};
$("#cut-retry").onclick = async () => {
  try {
    state.editing = await api(`/items/${state.editing.id}/reprocess`, { method: "POST" });
    showCutStatus(state.editing); $("#cutout").hidden = true;
    pollStatus();
  } catch (err) { $("#item-error").textContent = err.message; }
};

// ----- photos of me -----
function openBig(photo) {
  $("#big").src = photo.photo_url;
  $("#view-close").onclick = () => $("#view-dlg").close();
  const del = el("button", { className: "danger", type: "button", textContent: "Delete" });
  del.onclick = async () => {
    if (!confirm("Delete this photo?")) return;
    await api(`/people/${photo.id}`, { method: "DELETE" }); $("#view-dlg").close(); loadContent();
  };
  $("#view-dlg .row").prepend(del);
  $("#view-dlg").onclose = () => del.remove();
  $("#view-dlg").showModal();
}
async function uploadPeople(files) {
  const err = $("#people-error");
  err.textContent = "";
  for (const [i, file] of files.entries()) {
    err.textContent = `Uploading ${i + 1} of ${files.length}…`;
    try {
      const fd = new FormData(); fd.append("photo", file);
      await api(`/profiles/${state.pid}/people`, { method: "POST", body: fd });
    } catch (e) { err.textContent = `${file.name}: ${e.message}`; await loadContent(); return; }
  }
  err.textContent = "";
  if (isOpen("#people-dlg")) $("#people-dlg").close();
  await loadContent();
}
bindPick($("#people-dlg"), uploadPeople);
$("#people-cancel").onclick = () => $("#people-dlg").close();

// ----- profiles -----
function renderProfileList() {
  $("#profile-list").replaceChildren(...state.profiles.map(p => {
    const rename = el("button", { className: "ghost", type: "button", textContent: "Rename" });
    const del = el("button", { className: "danger", type: "button", textContent: "Delete" });
    rename.onclick = async () => {
      const name = prompt("New name", p.name);
      if (name) await run(() => api(`/profiles/${p.id}`, jsonOpts("PATCH", { name })));
    };
    del.onclick = async () => {
      if (confirm(`Delete "${p.name}" and all ${p.item_count} items and photos? This cannot be undone.`))
        await run(() => api(`/profiles/${p.id}`, { method: "DELETE" }));
    };
    return el("li", {}, el("span", { textContent: `${p.name} (${p.item_count})` }), rename, del);
  }));
}
async function run(fn) {
  $("#profile-error").textContent = "";
  try { await fn(); await loadProfiles(); renderProfileList(); }
  catch (err) { $("#profile-error").textContent = err.message; }
}
$("#manage").onclick = () => { renderProfileList(); $("#profiles-dlg").showModal(); };
$("#profiles-close").onclick = () => $("#profiles-dlg").close();
$("#profile-form").onsubmit = async e => {
  e.preventDefault();
  const input = e.target.name;
  await run(async () => {
    const p = await api("/profiles", jsonOpts("POST", { name: input.value }));
    state.pid = p.id; input.value = "";
  });
};

// ----- drag and drop anywhere on the page -----
let dragDepth = 0;
const hasFiles = e => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
window.addEventListener("dragenter", e => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth++; $("#drop").hidden = false;
});
window.addEventListener("dragover", e => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("dragleave", e => {
  if (!hasFiles(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) $("#drop").hidden = true;
});
window.addEventListener("drop", e => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $("#drop").hidden = true;
  if (isOpen("#profiles-dlg") || isOpen("#view-dlg") || isOpen("#outfit-dlg")) return;
  addFiles([...e.dataTransfer.files]);
});

// ----- wiring -----
$("#profile").onchange = e => { state.pid = Number(e.target.value); remember("profile", state.pid); loadContent(); };
document.querySelectorAll("#views button").forEach(b => b.onclick = () => { state.view = b.dataset.view; loadContent(); });
$("#add").onclick = () => {
  if (state.view === "clothes") { state.queue = []; openItem(null); }
  else if (state.view === "outfits") openBuilder(null);
  else { $("#people-error").textContent = ""; $("#people-dlg").showModal(); }
};
$("#pick input:not([capture])").multiple = true;

(async () => {
  try {
    state.meta = await api("/meta");
    await loadProfiles();
    await pollStatus();
    if (!state.profiles.length) $("#profiles-dlg").showModal();
  } catch (err) { $("#empty").hidden = false; $("#empty").textContent = "Cannot reach the server: " + err.message; }
})();
