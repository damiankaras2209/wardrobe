// The draft belongs to the active profile. Saved looks use the existing outfit API.
const sections = { Garments: ["top", "bottom", "one-piece", "outerwear"], Shoes: ["shoes"], Accessories: ["accessory"] };
const draft = { pid: null, ids: [], section: "Garments", filter: "all" };
const selection = () => state.items.filter(i => draft.ids.includes(i.id));
const hint = textContent => el("p", { className: "hint", textContent });

function renderStudio() {
  if (draft.pid !== state.pid) {
    draft.pid = state.pid;
    draft.section = "Garments";
    draft.filter = "all";
    clearLook();
  }
  draft.ids = selection().map(i => i.id);
  $("#upload").textContent = state.pid ? "＋ Add item" : "Create profile";
  $("#total").textContent = state.outfits.length;
  $("#favorites").replaceChildren(...state.outfits.map(o => {
    const card = el("button", { onclick: () => openBuilder(o) }, flatLay(o.items),
      el("span", {}, o.name || "Untitled", el("small", { textContent: o.items.length + " pieces" })), "›");
    return card;
  }));
  if (!state.outfits.length) $("#favorites").append(hint("Your saved looks will appear here."));
  renderCloset();
}

function filterButton(value, current, action) {
  const b = el("button", { textContent: label(value), onclick: action, className: value === current ? "on" : "" });
  b.setAttribute("aria-pressed", value === current);
  return b;
}

function renderCloset() {
  $("#sections").replaceChildren(...Object.keys(sections).map(s => filterButton(s, draft.section, () => {
    draft.section = s;
    draft.filter = "all";
    renderCloset();
  })));
  const cats = sections[draft.section];
  $("#filters").hidden = cats.length === 1;
  $("#filters").replaceChildren(...["all", ...cats].map(c => filterButton(c, draft.filter, () => {
    draft.filter = c;
    renderCloset();
  })));
  const rail = $("#rail");
  rail.className = draft.section === "Garments" ? "hanging" : "shelves";
  const items = state.items.filter(i => cats.includes(i.category) && (draft.filter === "all" || draft.filter === i.category));
  rail.replaceChildren(...items.map((i, index) => {
    const b = el("button", { title: i.name, onclick: () => toggleItem(i) },
      el("img", { src: garmentURL(i), alt: "", loading: index < 12 ? "eager" : "lazy" }), el("span", { textContent: i.name }));
    if (cutLabel(i)) b.append(el("small", { textContent: cutLabel(i) }));
    if (i.cutout_status === "failed") b.onclick = () => openItem(i);
    b.dataset.id = i.id;
    const image = $("img", b);
    if (rail.className === "hanging") hangGarment(b, image, i);
    const zoom = el("button", { className: "magnify", ariaLabel: "Zoom " + i.name,
      title: "Zoom", onclick: () => zoomPicture(image) });
    return el("div", { className: "rail-item" }, b, zoom);
  }));
  if (!items.length) rail.append(hint(state.items.length ? "No items here yet." : "Add a photo or drop it here to start your closet."));
  showLook();
}

function toggleItem(item) {
  const existing = draft.ids.includes(item.id);
  const conflict = c => c === item.category || (item.category === "one-piece" && ["top", "bottom"].includes(c))
    || (["top", "bottom"].includes(item.category) && c === "one-piece");
  draft.ids = selection().filter(i => !conflict(i.category)).map(i => i.id);
  if (!existing) draft.ids.push(item.id);
  showLook();
}

function showLook(message = "") {
  const chosen = selection();
  const preview = flatLay(chosen);
  if (!chosen.length) $(".hint", preview).textContent = "Pick a piece from your closet";
  $("#composition").replaceChildren(preview);
  $("#feedback").textContent = message;
  $("#save-look").disabled = !chosen.length || saving;
  $("#suggest").disabled = !state.items.length;
  document.querySelectorAll("#rail button[data-id]").forEach(b => b.setAttribute("aria-pressed", draft.ids.includes(Number(b.dataset.id))));
  updateGuide();
}

function clearLook() {
  draft.ids = [];
  $("#look-name").value = "";
}
let saving = false;
$("#reset").onclick = () => { clearLook(); showLook(); };
$("#upload").onclick = () => state.pid ? $("#add").click() : $("#manage").click();
$("#save-look").onclick = async () => {
  const pid = state.pid;
  const body = { name: $("#look-name").value, item_ids: [...draft.ids] };
  saving = true;
  $("#save-look").disabled = true;
  try {
    const saved = await api(`/profiles/${pid}/outfits`, jsonOpts("POST", body));
    if (state.pid !== pid || state.view !== "studio") return;
    state.outfits = [saved, ...state.outfits.filter(o => o.id !== saved.id)];
    if (body.name === $("#look-name").value && body.item_ids.join() === draft.ids.join()) clearLook();
    renderStudio();
    $("#feedback").textContent = "Look saved";
  } catch (e) { $("#feedback").textContent = e.message; }
  finally { saving = false; $("#save-look").disabled = !draft.ids.length; }
};

let forecast = null;
function updateGuide() {
  const name = state.profiles.find(p => p.id === state.pid)?.name;
  const hour = new Date().getHours();
  $("#hello").textContent = "Good " + (hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening") + (name ? ", " + name : "") + "!";
  const chosen = selection();
  const has = c => chosen.some(i => i.category === c);
  let advice = "Let’s put a look together.";
  if (!name) advice = "Create a profile to get started.";
  else if (state.view !== "studio") advice = "Open Styling to plan your look.";
  else if (!state.items.length) advice = "Add your first piece to the closet.";
  else if (forecast?.rain && !has("outerwear")) advice = "Rain expected. Pack a waterproof layer.";
  else if (forecast?.temp < 14 && !has("outerwear")) advice = "It’s chilly. Add a warm layer.";
  else if (forecast?.temp >= 24 && has("outerwear")) advice = "It’s warm. Try a lighter layer.";
  else if (chosen.length && !has("one-piece") && !(has("top") && has("bottom"))) advice = "Try a top and bottom or a one-piece.";
  else if (chosen.length && !has("shoes")) advice = "Which shoes would go with this?";
  else if (chosen.length) advice = forecast?.rain ? "Remember your umbrella!" : "Your look is ready to save.";
  $("#advice").textContent = advice;
}

$("#suggest").onclick = () => {
  const temp = forecast?.temp;
  const season = temp == null ? null : temp < 10 ? "winter" : temp >= 23 ? "summer" : "mild";
  function pick(category) {
    const pool = state.items.filter(i => i.category === category);
    const matching = pool.filter(i => !season || i.season === "all" ||
      (season === "mild" ? ["spring", "autumn"].includes(i.season) : i.season === season));
    const choices = matching.length ? matching : pool;
    return choices[Math.floor(Math.random() * choices.length)];
  }
  const dress = pick("one-piece"), top = pick("top"), bottom = pick("bottom");
  const look = dress && (!top || !bottom || Math.random() < 0.4) ? [dress] : [top, bottom];
  look.push(pick("shoes"), pick("accessory"));
  if (temp < 14 || forecast?.rain || !look.some(Boolean)) look.push(pick("outerwear"));
  draft.ids = look.filter(Boolean).map(i => i.id);
  showLook();
};

function clock() {
  const now = new Date();
  $("#clock").textContent = now.toTimeString().slice(0, 5);
  $("#date").textContent = now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  updateGuide();
}
clock();
setInterval(clock, 30000);

const locationDialog = $("#location");
$("#weather").onclick = () => locationDialog.showModal();
$("#dismiss").onclick = () => locationDialog.close();
$("#forget").onclick = () => { remember("weatherCity", null); locationDialog.close(); refreshWeather(); };
async function weatherData(url) {
  const res = await fetch(url, { signal: AbortSignal.timeout(10000) });
  if (!res.ok) throw new Error("Weather unavailable");
  return res.json();
}
$("#city-form").onsubmit = async e => {
  e.preventDefault();
  const city = $("#city").value.trim();
  $("#matches").replaceChildren();
  $("#city-error").textContent = "Searching…";
  try {
    const { results = [] } = await weatherData("https://geocoding-api.open-meteo.com/v1/search?count=5&name=" + encodeURIComponent(city));
    if (city !== $("#city").value.trim()) return;
    $("#city-error").textContent = results.length ? "" : "No matching city.";
    $("#matches").replaceChildren(...results.map(({ name, country, admin1, latitude, longitude }) =>
      el("button", { type: "button", className: "ghost", textContent: [name, admin1, country].filter(Boolean).join(", "),
        onclick: () => {
          remember("weatherCity", JSON.stringify({ name, latitude, longitude }));
          locationDialog.close();
          refreshWeather();
        } })));
  } catch { $("#city-error").textContent = "City search unavailable. Try again later."; }
};

async function refreshWeather() {
  const key = recall("weatherCity");
  const button = $("#weather");
  forecast = null;
  button.textContent = key ? "Loading…" : "Set city";
  updateGuide();
  if (!key) return;
  try {
    const { name, latitude, longitude } = JSON.parse(key);
    const { current, daily } = await weatherData(`https://api.open-meteo.com/v1/forecast?latitude=${latitude}&longitude=${longitude}&current=temperature_2m&daily=precipitation_probability_max&timezone=auto&forecast_days=1`);
    if (key !== recall("weatherCity")) return;
    if (!Number.isFinite(current.temperature_2m)) throw new Error();
    forecast = { temp: Math.round(current.temperature_2m), rain: daily.precipitation_probability_max[0] >= 50 };
    button.textContent = `${forecast.rain ? "☂ " : ""}${forecast.temp}°C\n${name}`;
    updateGuide();
  } catch { if (key === recall("weatherCity")) button.textContent = "Weather offline"; }
}
refreshWeather();
setInterval(refreshWeather, 1800000);
