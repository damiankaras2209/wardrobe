const $ = (s, r = document) => r.querySelector(s);
const state = { profiles: [], pid: null, meta: { categories: [], seasons: [] }, view: "clothes", cat: "all", items: [], photos: [], editing: null, file: null };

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
  if (state.pid == null) { state.items = []; state.photos = []; return render(); }
  if (state.view === "clothes") state.items = await api(`/profiles/${state.pid}/items`);
  else state.photos = await api(`/profiles/${state.pid}/people`);
  render();
}

function render() {
  const clothes = state.view === "clothes";
  document.querySelectorAll("#views button").forEach(b => b.classList.toggle("on", b.dataset.view === state.view));
  const cats = ["all", ...state.meta.categories];
  $("#cats").hidden = !clothes;
  $("#cats").replaceChildren(...cats.map(c => {
    const b = el("button", { textContent: c === "all" ? "All" : label(c), className: c === state.cat ? "on" : "" });
    b.onclick = () => { state.cat = c; render(); };
    return b;
  }));
  const list = clothes ? state.items.filter(i => state.cat === "all" || i.category === state.cat) : state.photos;
  const empty = $("#empty");
  empty.hidden = list.length > 0;
  empty.textContent = state.pid == null ? "Create a profile to start (⚙ at the top)."
    : clothes ? "No clothes here yet. Tap + to add the first one." : "No photos yet. Tap + to add a full-body photo of yourself.";
  $("#add").hidden = state.pid == null;
  $("#grid").replaceChildren(...list.map(x => {
    const img = el("img", { src: x.thumb_url, alt: x.name || "Photo of me", loading: "lazy" });
    const card = el("button", { className: "card", type: "button" }, img);
    if (clothes) card.append(el("div", {}, x.name, el("small", { textContent: [label(x.category), x.color].filter(Boolean).join(" · ") })));
    card.onclick = () => clothes ? openItem(x) : openBig(x);
    return card;
  }));
}

// ----- clothing dialog -----
function bindPick(root, onFile) {
  root.querySelectorAll('input[type=file]').forEach(inp => inp.onchange = () => {
    if (inp.files[0]) onFile(inp.files[0]);
    inp.value = "";
  });
}
function fillSelect(sel, values, current) {
  sel.replaceChildren(...values.map(v => el("option", { value: v, textContent: label(v), selected: v === current })));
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
  dlg.showModal();
}
bindPick($("#pick"), file => {
  state.file = file;
  const pv = $("#preview");
  pv.src = URL.createObjectURL(file); pv.hidden = false;
  $("#pick").hidden = true; $("#fields").hidden = false; $("#item-save").hidden = false;
  $("#item-form").name.focus();
});
$("#item-cancel").onclick = () => $("#item-dlg").close();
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
    $("#item-dlg").close();
    await loadProfiles();
  } catch (err) { $("#item-error").textContent = err.message; }
  btn.disabled = false;
};
$("#item-delete").onclick = async () => {
  if (!confirm(`Delete "${state.editing.name}"?`)) return;
  try { await api(`/items/${state.editing.id}`, { method: "DELETE" }); $("#item-dlg").close(); await loadProfiles(); }
  catch (err) { $("#item-error").textContent = err.message; }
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
bindPick($("#people-dlg"), async file => {
  $("#people-error").textContent = "Uploading…";
  try {
    const fd = new FormData(); fd.append("photo", file);
    await api(`/profiles/${state.pid}/people`, { method: "POST", body: fd });
    $("#people-dlg").close(); await loadContent();
  } catch (err) { $("#people-error").textContent = err.message; }
});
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

// ----- wiring -----
$("#profile").onchange = e => { state.pid = Number(e.target.value); remember("profile", state.pid); loadContent(); };
document.querySelectorAll("#views button").forEach(b => b.onclick = () => { state.view = b.dataset.view; loadContent(); });
$("#add").onclick = () => state.view === "clothes" ? openItem(null) : ($("#people-error").textContent = "", $("#people-dlg").showModal());

(async () => {
  try {
    state.meta = await api("/meta");
    await loadProfiles();
    if (!state.profiles.length) $("#profiles-dlg").showModal();
  } catch (err) { $("#empty").hidden = false; $("#empty").textContent = "Cannot reach the server: " + err.message; }
})();
