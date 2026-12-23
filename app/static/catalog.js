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
    if (item.reconstruction_failed && item.flatlay_url) return "Regeneration failed. Previous flat lay retained.";
    if (item.reconstruction_failed) return "AI reconstruction failed. Original retained. Retry from Clothes.";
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
    const chosen = { value: input.value };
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
