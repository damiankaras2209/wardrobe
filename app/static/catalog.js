// The server stores one untouched cutout. The finish is a reversible display choice.
const finishes = { original: "Original", studio: "Studio", pressed: "Pressed" };
const finishNotes = {
  original: "Untouched cutout.",
  studio: "Softens crease shadows while retaining texture.",
  pressed: "Stronger smoothing. Check prints, seams and pleats."
};

function catalogURL(source, finish, variant = "preview") {
  if (finish === "original" && variant !== "product") return source;
  const [name, bucket, pid] = source.split("/").reverse();
  return `/catalog/${pid}/${bucket}/${finish}/${variant}/${name}`;
}

function garmentURL(item, fallback = item.thumb_url) {
  return item.cutout_url ? catalogURL(item.cutout_url, item.finish || "original") : fallback;
}

function finishButtons(input, onChange) {
  const box = el("div", { className: "finishes", role: "group", ariaLabel: "Photo finish" });
  for (const [value, title] of Object.entries(finishes)) {
    const button = el("button", { type: "button", textContent: title, value });
    button.onclick = () => {
      input.value = value;
      markFinish(box, value);
      onChange();
    };
    box.append(button);
  }
  markFinish(box, input.value);
  return box;
}

function markFinish(box, value) {
  for (const button of box.children) button.setAttribute("aria-pressed", button.value === value);
}

function photoControls(item, image) {
  const input = el("input", { type: "hidden", name: "finish", value: item.finish || "original" });
  const note = el("small", { className: "finish-note" });
  function preview() {
    image.src = catalogURL(item.cutout_url, input.value);
    note.textContent = finishNotes[input.value];
    image.classList.toggle("studio-light", input.value !== "original");
  }
  const buttons = finishButtons(input, preview);
  const compare = el("button", { type: "button", className: "compare-button", textContent: "Compare & export" });
  compare.onclick = () => {
    const dlg = $("#catalog");
    const chosen = { value: input.value };
    const source = item.cutout_url;
    const filename = (item.name || "garment").replace(/[^a-z0-9_-]+/gi, "-").slice(0, 60);
    $("#before-photo").src = catalogURL(source, "original", "product");
    function refresh() {
      const finish = chosen.value;
      const product = catalogURL(source, finish, "product");
      $("#after-photo").src = product;
      $("#finish-caption").textContent = finishes[finish];
      $("#catalog-note").textContent = finishNotes[finish];
      $("#product-download").href = product;
      $("#product-download").download = filename + "-" + finish + "-store.png";
      $("#transparent-download").href = catalogURL(source, finish, "transparent");
      $("#transparent-download").download = filename + "-" + finish + ".png";
    }
    $("#catalog-choice").replaceChildren(finishButtons(chosen, refresh));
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
