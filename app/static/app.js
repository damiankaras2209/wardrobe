const $ = (s, r = document) => r.querySelector(s);
const state = {
  profiles: [], pid: null, meta: { categories: [], seasons: [], shots: [] }, view: "studio", cat: "all",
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

let requestId = 0;
async function loadContent(freshItems) {
  const request = ++requestId;
  const { pid, view } = state;
  if (pid == null) { state.items = []; state.photos = []; state.outfits = []; return render(); }
  const base = `/profiles/${pid}/`;
  const [data, outfits] = await Promise.all([
    view === "people" ? api(base + "people") : freshItems || api(base + "items"),
    view === "outfits" || view === "studio" ? api(base + "outfits") : null,
  ]);
  if (request !== requestId) return;
  if (view === "people") state.photos = data;
  else state.items = data;
  if (outfits) state.outfits = outfits;
  render();
}

function render() {
  const view = state.view, clothes = view === "clothes";
  document.querySelectorAll("#views button").forEach(b => b.classList.toggle("on", b.dataset.view === view));
  const studio = view === "studio";
  $("main").hidden = studio;
  $("#studio").hidden = !studio;
  $("#add").hidden = studio || state.pid == null;
  $("#cats").hidden = !clothes;
  updateGuide();
  if (studio) return renderStudio();
  const cats = ["all", ...state.meta.categories];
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

  $("#grid").replaceChildren(...list.map(x => {
    if (view === "outfits") {
      const r = x.render, fresh = r && r.status === "done" && !r.stale && r.thumb_url;
      const beside = alongside(x.items).slice(0, 3);
      const media = fresh ? el("div", { className: "media" }, el("img", { src: r.thumb_url, alt: "Outfit on me", className: "on-me", loading: "lazy" }),
        ...(beside.length ? [pieces(beside, "mini")] : [])) : flatLay(x.items);
      const card = el("button", { className: "card", type: "button" }, media);
      const busy = r && ["pending", "running"].includes(r.status) ? " · rendering…" : "";
      card.append(el("div", { className: "info" }, x.name || "Outfit", el("small", { textContent: x.items.map(i => i.name).join(", ") + busy })));
      card.onclick = () => openBuilder(x);
      return card;
    }
    const img = el("img", { src: x.cutout_url || x.thumb_url, alt: x.name || "Photo of me", loading: "lazy" });
    const card = el("button", { className: "card", type: "button" }, img);
    if (clothes) {
      if (x.cutout_url) img.className = "isolated";
      card.append(el("div", { className: "info" }, x.name,
        el("small", { textContent: [label(x.category), x.color, cutLabel(x)].filter(Boolean).join(" · ") })));
    }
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
// Mirrors the server: which items the try-on model can show (a dress, or a top/jacket plus bottoms).
function planRender(items) {
  const first = c => items.find(i => i.category === c);
  const chosen = [];
  if (first("one-piece")) chosen.push(["one-pieces", first("one-piece")]);
  else {
    const upper = first("top") || first("outerwear");
    if (upper) chosen.push(["tops", upper]);
    if (first("bottom")) chosen.push(["bottoms", first("bottom")]);
  }
  const used = new Set(chosen.map(([, i]) => i.id));
  return { steps: chosen, skipped: items.filter(i => !used.has(i.id)) };
}
// The try-on model cannot dress these, so they are shown next to the render instead.
const ALONGSIDE = ["shoes", "accessory"];
const alongside = items => items.filter(i => ALONGSIDE.includes(i.category));
function pieces(items, className) {
  return el("div", { className }, ...items.map(i => el("img", { src: i.cutout_url || i.thumb_url, alt: i.name, title: i.name })));
}
const sameIds = (a, b) => a.length === b.length && [...a].sort().join() === [...b].sort().join();
const renderBusy = r => !!r && ["pending", "running"].includes(r.status);

async function openBuilder(outfit) {
  const bd = state.build = {
    id: outfit ? outfit.id : null, ids: outfit ? outfit.items.map(i => i.id) : [], savedIds: outfit ? outfit.items.map(i => i.id) : [],
    cat: "all", render: outfit ? outfit.render : null, personId: null, showRender: false, timer: null,
    masked: !!(outfit && outfit.render && outfit.render.masked),
  };
  $("#outfit-title").textContent = outfit ? "Edit outfit" : "New outfit";
  $("#outfit-name").value = outfit ? outfit.name : "";
  $("#outfit-error").textContent = "";
  $("#outfit-delete").hidden = !outfit;
  renderBuilder();
  $("#outfit-dlg").showModal();
  try { state.photos = await api(`/profiles/${state.pid}/people`); } catch (e) { state.photos = []; }
  if (state.build !== bd) return;  // closed or reopened meanwhile
  const r = bd.render;
  bd.personId = r && state.photos.some(p => p.id === r.person_photo_id) ? r.person_photo_id : (state.photos[0] || {}).id ?? null;
  bd.showRender = !!(r && r.status === "done" && r.result_url && !r.stale);
  if (renderBusy(r)) watchRender();
  renderBuilder();
}
function builderItems() {
  return state.build.ids.map(id => state.items.find(i => i.id === id)).filter(Boolean);
}
function renderBuilder() {
  const bd = state.build, chosen = builderItems(), r = bd.render;
  const hasShot = !!(r && r.result_url);
  const beside = alongside(chosen);
  const shot = hasShot ? el("img", { className: "shot", src: r.result_url, alt: "Outfit on me" }) : null;
  $("#outfit-preview").replaceChildren(bd.showRender && hasShot
    ? (beside.length ? el("div", { className: "look" }, shot, pieces(beside, "extras")) : shot) : flatLay(chosen));
  $("#outfit-mode").hidden = !hasShot;
  document.querySelectorAll("#outfit-mode button").forEach(b => b.classList.toggle("on", (b.dataset.mode === "me") === (bd.showRender && hasShot)));
  $("#outfit-cats").replaceChildren(...["all", ...state.meta.categories].map(c => {
    const b = el("button", { type: "button", textContent: c === "all" ? "All" : label(c), className: c === bd.cat ? "on" : "" });
    b.onclick = () => { bd.cat = c; renderBuilder(); };
    return b;
  }));
  const shown = state.items.filter(i => bd.cat === "all" || i.category === bd.cat);
  $("#outfit-picker").replaceChildren(...shown.map(i => {
    const b = el("button", { type: "button", className: "pick" + (bd.ids.includes(i.id) ? " on" : ""), title: i.name },
      el("img", { src: i.cutout_url || i.thumb_url, alt: "" }), el("span", { textContent: i.name }));
    b.onclick = () => {
      bd.ids = bd.ids.includes(i.id) ? bd.ids.filter(x => x !== i.id) : [...bd.ids, i.id];
      renderBuilder();
    };
    return b;
  }));
  if (!shown.length) $("#outfit-picker").append(el("p", { className: "hint", textContent: "Nothing in this category yet." }));
  renderOnMe(chosen);
}
function renderOnMe(chosen) {
  const bd = state.build, r = bd.render, photos = state.photos || [];
  const { steps, skipped } = planRender(chosen);
  const dirty = bd.id == null || !sameIds(bd.ids, bd.savedIds);
  $("#onme-photos").replaceChildren(...(photos.length > 1 ? photos.map(p => {
    const b = el("button", { type: "button", className: "pp" + (p.id === bd.personId ? " on" : ""), title: "Use this photo" }, el("img", { src: p.thumb_url, alt: "" }));
    b.onclick = () => { bd.personId = p.id; renderBuilder(); };
    return b;
  }) : []));
  const mine = r && r.person_photo_id === bd.personId;
  const btn = $("#onme-render");
  btn.disabled = renderBusy(r) || !steps.length || !photos.length;
  btn.textContent = renderBusy(r) ? "Rendering…" : mine && r.status === "done" ? "Render again" : dirty ? "Save and render on me" : "Render on me";
  let text;
  if (!photos.length) text = "Add a full-body photo of yourself under “Photos of me” to see outfits on you.";
  else if (!steps.length) text = "To render, the outfit needs a top (or jacket), bottoms or a dress.";
  else if (renderBusy(r)) text = r.status === "running" ? "Rendering on the desktop, about half a minute…"
    : state.workerOnline ? "Queued for the desktop worker…" : "Waiting for the desktop worker, which is offline.";
  else if (r && r.status === "failed") text = "Render failed: " + r.error;
  else if (mine && r.status === "done" && r.stale) text = "The outfit changed since this render.";
  else text = "";
  const besideNames = skipped.filter(i => ALONGSIDE.includes(i.category)), dropped = skipped.filter(i => !ALONGSIDE.includes(i.category));
  if (steps.length && besideNames.length) text += (text ? " " : "") + "The model cannot dress shoes or accessories, so they appear beside the render.";
  if (steps.length && dropped.length) text += (text ? " " : "") + `Not used in the render: ${dropped.map(i => i.name).join(", ")}.`;
  $("#onme-masked").checked = bd.masked;
  $("#onme-status").textContent = text;
  $("#onme-status").hidden = !text;
}
// Save the outfit as it is on screen (creating it if new). Returns the saved outfit or null.
async function saveBuild() {
  const bd = state.build, err = $("#outfit-error");
  if (!bd.ids.length) { err.textContent = "Pick at least one item."; return null; }
  const body = { name: $("#outfit-name").value, item_ids: bd.ids };
  const o = bd.id ? await api(`/outfits/${bd.id}`, jsonOpts("PATCH", body))
    : await api(`/profiles/${state.pid}/outfits`, jsonOpts("POST", body));
  bd.id = o.id; bd.savedIds = [...bd.ids]; bd.render = o.render;
  $("#outfit-delete").hidden = false; $("#outfit-title").textContent = "Edit outfit";
  return o;
}
function watchRender() {
  const bd = state.build;
  clearInterval(bd.timer);
  bd.timer = setInterval(async () => {
    if (state.build !== bd || !$("#outfit-dlg").open) return clearInterval(bd.timer);
    try {
      const o = (await api(`/profiles/${state.pid}/outfits`)).find(x => x.id === bd.id);
      if (!o) return clearInterval(bd.timer);
      bd.render = o.render;
      if (!renderBusy(o.render)) { clearInterval(bd.timer); if (o.render && o.render.status === "done") bd.showRender = true; }
      renderBuilder();
    } catch (e) { /* server restarting: try again next tick */ }
  }, 3000);
}
$("#onme-render").onclick = async () => {
  const bd = state.build;
  $("#outfit-error").textContent = "";
  try {
    if (!await saveBuild()) return;
    const again = bd.render && bd.render.person_photo_id === bd.personId && bd.render.status === "done" && !bd.render.stale
      && !!bd.render.masked === bd.masked;
    bd.render = await api(`/outfits/${bd.id}/renders`, jsonOpts("POST", { person_photo_id: bd.personId, force: again, masked: bd.masked }));
    bd.showRender = false;
    watchRender(); renderBuilder(); pollStatus();
  } catch (e) { $("#outfit-error").textContent = e.message; }
};
$("#onme-masked").onchange = e => { state.build.masked = e.target.checked; renderBuilder(); };
document.querySelectorAll("#outfit-mode button").forEach(b => b.onclick = () => { state.build.showRender = b.dataset.mode === "me"; renderBuilder(); });
$("#outfit-dlg").addEventListener("close", () => { if (state.build) clearInterval(state.build.timer); });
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
  try {
    if (!await saveBuild()) return;
    $("#outfit-dlg").close();
    await loadContent();
  } catch (e) { $("#outfit-error").textContent = e.message; }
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
    state.workerOnline = s.worker_online;
    box.textContent = !waiting ? "" : !s.worker_online && !s.running
      ? `${waiting} tasks waiting. Start run.bat on the desktop worker.`
      : s.needs_selection_worker && !s.running ? "Selected or worn items are waiting. Start the updated desktop worker."
      : s.needs_render_worker && !s.running ? "Renders are waiting for a worker with try-on enabled."
      : `Desktop worker · ${s.running} processing · ${s.pending} queued`;
    const active = i => ["pending", "running"].includes(i.cutout_status);
    const editing = isOpen("#item-dlg") && state.editing;
    const changed = state.busy !== null && waiting !== state.busy;
    const pending = state.view !== "people" && state.items.some(active);
    if (state.pid != null && !isOpen("#outfit-dlg") && (changed || pending || (editing && active(editing)))) {
      const pid = state.pid, request = requestId;
      const fresh = await api(`/profiles/${pid}/items`);
      if (request !== requestId || state.pid !== pid) return;
      if (editing && state.editing === editing && isOpen("#item-dlg")) {
        const updated = fresh.find(i => i.id === editing.id);
        if (updated) {
          state.editing = updated;
          showCutStatus(updated);
        }
      }
      const same = fresh.length === state.items.length && fresh.every((item, index) => {
        const old = state.items[index];
        return item.id === old.id && item.cutout_status === old.cutout_status && item.cutout_url === old.cutout_url;
      });
      if (!same || (changed && ["studio", "outfits"].includes(state.view))) await loadContent(fresh);
    }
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
const SHOT_LABELS = { flat: "The item on its own", worn: "Worn by a person" };
function fillSelect(sel, values, current, names, placeholder) {
  const opts = values.map(v => el("option", { value: v, textContent: names ? names[v] : label(v), selected: v === current }));
  if (placeholder) opts.unshift(el("option", { value: "", textContent: placeholder, disabled: true, selected: !current }));
  sel.replaceChildren(...opts);
}
function cutLabel(item) {
  return { pending: "Queued", running: "Cutting out…", failed: "Cutout failed · Edit" }[item.cutout_status] || "";
}

const source = $("#source");
let focusBox = null, previewURL = null, dragStart = null;
function setFocus(box) {
  focusBox = box;
  const overlay = $("#selection");
  overlay.hidden = $("#whole").hidden = !box;
  if (box) {
    const [x, y, right, bottom] = box;
    Object.assign(overlay.style, { left: x * 100 + "%", top: y * 100 + "%",
      width: (right - x) * 100 + "%", height: (bottom - y) * 100 + "%" });
  }
  updateShotHelp();
}
function updateShotHelp() {
  const f = $("#item-form"), item = state.editing;
  const modified = item && (item.shot !== f.shot.value || item.category !== f.category.value ||
    JSON.stringify(item.focus) !== JSON.stringify(focusBox));
  $("#shot-help").textContent = f.shot.value === "worn"
    ? "Choose the visible garment. The worker removes the person and other categories. Jackets and tops share a mask."
    : "The worker keeps the main object inside the selection. For shoes, include both.";
  if (modified) {
    $("#cut-status").hidden = false;
    $("#cut-status").textContent = "Save to cut out the new selection.";
    $("#cut-retry").hidden = true;
  }
}
function point(e) {
  const r = source.getBoundingClientRect();
  return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map(v => Math.max(0, Math.min(1, v)));
}
source.onpointerdown = e => {
  if (!e.isPrimary || e.button !== 0) return;
  source.setPointerCapture(e.pointerId);
  dragStart = { point: point(e), previous: focusBox };
};
source.onpointermove = e => {
  if (!dragStart || !e.isPrimary) return;
  const [x, y] = dragStart.point, [u, v] = point(e);
  setFocus([Math.min(x, u), Math.min(y, v), Math.max(x, u), Math.max(y, v)]);
};
source.onpointerup = source.onpointercancel = e => {
  if (!dragStart || !e.isPrimary) return;
  if (e.type === "pointercancel" || !focusBox || focusBox[2] - focusBox[0] < .02 || focusBox[3] - focusBox[1] < .02)
    setFocus(dragStart.previous);
  dragStart = null;
  showCutStatus(state.editing);
};
$("#whole").onclick = () => { setFocus(null); showCutStatus(state.editing); };
$("#item-form").shot.onchange = $("#item-form").category.onchange = () => showCutStatus(state.editing);

function showCutStatus(item) {
  const note = $("#cut-status"), retry = $("#cut-retry"), cut = $("#cutout");
  cut.hidden = !(item && item.cutout_url);
  if (item && item.cutout_url && cut.getAttribute("src") !== item.cutout_url) cut.src = item.cutout_url;
  const text = !item ? "" : {
    pending: "Background removal is waiting for the desktop worker.",
    running: "Background is being removed…",
    failed: "Background removal failed: " + item.cutout_error,
  }[item.cutout_status] || "";
  note.hidden = !text; note.textContent = text;
  retry.hidden = !item || !["failed", "done", "none"].includes(item.cutout_status);
  updateShotHelp();
}
function openItem(item) {
  const dlg = $("#item-dlg"), f = $("#item-form");
  dlg.scrollTop = 0;
  state.editing = item || null; state.file = null;
  $("#item-error").textContent = "";
  $("#item-title").textContent = item ? "Edit clothing" : "Add clothing";
  f.reset();
  // No default category: a forgotten default sends shoes or a watch to the try-on model as a "top".
  const initialCategory = state.view === "studio"
    ? (sections[draft.section].length === 1 ? sections[draft.section][0] : draft.filter) : state.cat;
  fillSelect(f.category, state.meta.categories, item ? item.category : (initialCategory !== "all" ? initialCategory : ""), null, item ? null : "Choose a category…");
  fillSelect(f.season, state.meta.seasons, item ? item.season : "all");
  fillSelect(f.shot, state.meta.shots, item ? item.shot : "flat", SHOT_LABELS);
  if (item) { f.name.value = item.name; f.color.value = item.color; f.notes.value = item.notes; }
  $("#pick").hidden = !!item;
  $("#fields").hidden = !item;
  $("#item-save").hidden = !item;
  $("#item-delete").hidden = !item;
  const pv = $("#preview");
  pv.hidden = source.hidden = $("#selection-tools").hidden = !item;
  setFocus(item?.focus || null);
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
  if (previewURL) URL.revokeObjectURL(previewURL);
  pv.src = previewURL = URL.createObjectURL(file);
  pv.hidden = source.hidden = $("#selection-tools").hidden = false;
  $("#pick").hidden = true; $("#fields").hidden = false; $("#item-save").hidden = false;
  $("#item-form").shot.focus({ preventScroll: true });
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
$("#item-dlg").addEventListener("close", () => {
  state.queue = [];
  if (previewURL) URL.revokeObjectURL(previewURL);
  previewURL = dragStart = state.editing = state.file = null;
  pollStatus();
});
$("#item-form").onsubmit = async e => {
  e.preventDefault();
  const f = e.target, btn = $("#item-save");
  const defaultName = [f.color.value.trim(), label(f.category.value)].filter(Boolean).join(" ");
  const data = { focus: focusBox, name: f.name.value.trim() || defaultName, category: f.category.value, season: f.season.value, shot: f.shot.value, color: f.color.value, notes: f.notes.value };
  btn.disabled = true; $("#item-error").textContent = "";
  try {
    if (state.editing) await api(`/items/${state.editing.id}`, jsonOpts("PATCH", data));
    else {
      const fd = new FormData();
      Object.entries(data).forEach(([k, v]) => fd.append(k, k === "focus" ? JSON.stringify(v) : v));
      fd.append("photo", state.file);
      await api(`/profiles/${state.pid}/items`, { method: "POST", body: fd });
      if (state.view === "studio") {
        draft.section = Object.keys(sections).find(key => sections[key].includes(data.category)) || "Garments";
        draft.filter = "all";
      } else if (state.cat !== data.category) state.cat = "all";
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
    const id = state.editing.id;
    const updated = await api(`/items/${id}/reprocess`, { method: "POST" });
    if (state.editing?.id !== id) return;
    state.editing = updated;
    showCutStatus(updated);
    await loadContent();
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
  if (["studio", "clothes"].includes(state.view)) { state.queue = []; openItem(null); }
  else if (state.view === "outfits") openBuilder(null);
  else { $("#people-error").textContent = ""; $("#people-dlg").showModal(); }
};
$("#pick input:not([capture])").multiple = true;

window.addEventListener("DOMContentLoaded", async () => {
  try {
    state.meta = await api("/meta");
    await loadProfiles();
    await pollStatus();
    if (!state.profiles.length) $("#profiles-dlg").showModal();
  } catch (err) { $("main").hidden = false; $("#empty").hidden = false; $("#empty").textContent = "Cannot reach the server: " + err.message; }
});
