// The worker supplies two independent masks. Never smooth a reconstructed image.
const finishes = { original: "Original", flatlay: "AI flat lay", studio: "Studio", pressed: "Pressed" };
const finishNotes = {
  original: "Untouched cutout.",
  flatlay: "AI reconstruction. Check the shape, prints and details against the original.",
  studio: "Softens crease shadows while retaining texture.",
  pressed: "Stronger smoothing. Check prints, seams and pleats."
};

function catalogURL(item, finish, variant = "preview") {
  const source = finish === "flatlay" ? item.flatlay_url : item.cutout_url;
  if (finish === "flatlay") finish = "original";
  if (finish === "original" && variant !== "product") return source;
  const [name, bucket, pid] = source.split("/").reverse();
  return `/catalog/${pid}/${bucket}/${finish}/${variant}/${name}`;
}

function garmentURL(item, fallback = item.thumb_url) {
  return item.cutout_url ? catalogURL(item, item.finish || "original") : fallback;
}

function finishButtons(item, input, onChange) {
  const box = el("div", { className: "finishes", role: "group", ariaLabel: "Photo finish" });
  for (const [value, title] of Object.entries(finishes)) {
    if (value === "flatlay" && !item.flatlay_url) continue;
    if (["studio", "pressed"].includes(value) && item.finish !== value) continue;
    const button = el("button", { type: "button", textContent: title, value });
    button.onclick = () => {
      input.value = value;
      markFinish(box, value);
      onChange();
    };
    box.append(button);
  }
  box.hidden = box.children.length < 2;
  markFinish(box, input.value);
  return box;
}

function markFinish(box, value) {
  for (const button of box.children) button.setAttribute("aria-pressed", button.value === value);
}

function photoControls(item, image) {
  const input = el("input", { type: "hidden", name: "finish", value: item.finish || "original" });
  const note = el("small", { className: "finish-note" });
  function description(value) {
    if (item.review_proportions && item.flatlay_url) {
      return value === "flatlay" ? "Check the skirt length and waistband against the original before saving."
        : "AI flat lay ready for review. Compare the skirt length before choosing it.";
    }
    if (item.reconstruction_failed && item.flatlay_url) return "Regeneration failed. Previous flat lay retained.";
    if (item.reconstruction_failed) return "Original retained. Check garment type and length before regenerating.";
    if (!item.flatlay_url && value === "original" && !["shoes", "accessory"].includes(item.category))
      return "Original only. Enable reconstruction on the worker and retry from Clothes.";
    return finishNotes[value];
  }
  function preview() {
    image.src = catalogURL(item, input.value);
    note.textContent = description(input.value);
    image.classList.toggle("studio-light", input.value !== "original");
  }
  const buttons = finishButtons(item, input, preview);
  const compare = el("button", { type: "button", className: "compare-button", textContent: item.flatlay_url || input.value !== "original" ? "Compare & export" : "Export photo" });
  compare.onclick = () => {
    const dlg = $("#catalog");
    const chosen = { value: item.review_proportions && item.flatlay_url ? "flatlay" : input.value };
    const filename = (item.name || "garment").replace(/[^a-z0-9_-]+/gi, "-").slice(0, 60);
    $("#before-photo").parentElement.hidden = buttons.hidden;
    $("#before-photo").src = catalogURL(item, "original", "product");
    function refresh() {
      const finish = chosen.value;
      const product = catalogURL(item, finish, "product");
      $("#after-photo").src = product;
      $("#finish-caption").textContent = finishes[finish];
      $("#catalog-note").textContent = description(finish);
      $("#product-download").href = product;
      $("#product-download").download = filename + "-" + finish + "-store.png";
      $("#transparent-download").href = catalogURL(item, finish, "transparent");
      $("#transparent-download").download = filename + "-" + finish + ".png";
    }
    $("#catalog-choice").replaceChildren(finishButtons(item, chosen, refresh));
    $("#apply-finish").onclick = () => {
      input.value = chosen.value;
      markFinish(buttons, input.value);
      preview();
      dlg.close();
    };
    refresh();
    dlg.showModal();
  };
  preview();
  return el("div", { className: "photo-controls" }, input, buttons, note, compare);
}

$("#catalog-close").onclick = () => $("#catalog").close();

// Types are grouped by category but selecting a type can also correct the category.
function garmentDetails(form, item, anchor) {
  form.detailEvents?.abort();
  form.detailEvents = new AbortController();
  form.querySelector(".garment-details")?.remove();
  const { types, patterns } = state.meta.garments;
  const category = form.elements.category;
  const group = el("div", { className: "garment-details" });
  const type = el("select", { name: "garment_type" });
  const length = el("select", { name: "garment_length" });
  const pattern = el("select", { name: "pattern" });
  const cm = el("input", { type:"number", min:"1", max:"300", step:"0.1", name:"length_cm",
    inputMode:"decimal", placeholder:"Optional", value:item.length_cm ?? "" });
  const note = el("small", { className:"hint" });
  const field = (title, control) => el("label", {}, title, control);
  group.append(field("Garment type",type), field("Length",length), field("Pattern",pattern),
    field("Measured length (cm)",cm), note);
  anchor.after(group);
  type.append(new Option("Unspecified", ""));
  for (const cat of state.meta.categories) {
    const choices = el("optgroup", { label:label(cat) });
    for (const [name,[parent]] of Object.entries(types)) {
      if (cat === parent) choices.append(new Option(label(name),name));
    }
    if (choices.children.length) type.append(choices);
  }
  type.value = item.garment_type || "";
  const options = (select, values, value) => {
    select.replaceChildren(new Option("Unspecified", ""), ...values.map(v => new Option(label(v),v)));
    select.value = values.includes(value) ? value : "";
  };
  options(pattern, patterns, item.pattern);
  function refresh(previous) {
    const lengths = types[type.value]?.[1] || [];
    options(length, lengths, previous);
    length.disabled = !lengths.length;
    group.hidden = ["shoes","accessory"].includes(category.value);
    note.textContent = category.value === "bottom"
      ? "Measure waistband to hem. Leave blank for estimated proportions."
      : "Measure shoulder to hem. Leave blank for estimated proportions.";
  }
  refresh(item.garment_length);
  category.addEventListener("change", () => {
    if (types[type.value]?.[0] !== category.value) type.value = "";
    if (["shoes","accessory"].includes(category.value)) { cm.value = ""; pattern.value = ""; }
    refresh(length.value);
  }, {signal:form.detailEvents.signal});
  type.onchange = () => {
    if (type.value) {
      category.value = types[type.value][0];
      const name = form.elements.namedItem("name");
      if (item.garment_type && name.value === item.name && item.name.endsWith(item.garment_type)) {
        name.value = item.name.slice(0, -item.garment_type.length) + type.value;
      }
    }
    refresh(length.value);
  };
  const changed = e => {
    if (!group.contains(e.target) && e.target !== category) return;
    const modified = detailsChanged(form, item);
    if (modified && form.elements.finish?.value === "flatlay") {
      form.querySelector('.photo-controls button[value="original"]')?.click();
    }
    if (form.id === "item-form") showCutStatus(state.editing);
    else note.textContent = modified ? "Saving will request a new flat lay using your corrections." :
      "Measured length is optional. Leave blank to use estimated proportions.";
  };
  form.addEventListener("input", changed, {signal:form.detailEvents.signal});
  form.addEventListener("change", changed, {signal:form.detailEvents.signal});
}

function detailValues(form) {
  return Object.fromEntries(["garment_type", "garment_length", "pattern", "length_cm"].map(k => [k,form.elements[k].value]));
}

function detailsChanged(form, item) {
  if (!item || !form.elements.garment_type) return false;
  return form.elements.category.value !== item.category ||
    Object.entries(detailValues(form)).some(([key,value]) => key === "length_cm"
      ? Number(value) !== Number(item[key] || 0) : value !== (item[key] || ""));
}
