// Measure a small copy once per immutable cutout. Keep the full resolution PNG for display.
const silhouettes = new Map();
function silhouette(img) {
  const key = img.currentSrc || img.src;
  if (silhouettes.has(key)) return silhouettes.get(key);
  const W = img.naturalWidth || 1, H = img.naturalHeight || 1;
  const full = { x: 0, y: 0, w: 1, h: 1, aspect: W/H, waist: .82, waistCenter: .5, shoulders: .72, band: .9, bandCenter: .5 };
  if (!img.naturalWidth || img.classList.contains("raw")) return full;
  const canvas = document.createElement("canvas");
  const scale = 192 / Math.max(W, H);
  const w = canvas.width = Math.max(1, Math.round(W * scale));
  const h = canvas.height = Math.max(1, Math.round(H * scale));
  const ctx = canvas.getContext("2d");
  ctx.drawImage(img, 0, 0, w, h);
  const data = ctx.getImageData(0, 0, w, h).data;
  let left = w, top = h, right = 0, bottom = 0;
  const widths = [], centers = [];
  for (let y = 0; y < h; y++) {
    let run = 0, longest = 0, center = 0;
    for (let x = 0; x < w; x++) {
      if (data[(y*w+x)*4+3] < 80) { run = 0; continue; }
      left = Math.min(left, x); right = Math.max(right, x+1);
      top = Math.min(top, y); bottom = y+1;
      if (++run > longest) {
        longest = run;
        center = x+1-run/2;
      }
    }
    widths.push(longest);
    centers.push(center);
  }
  if (right <= left) return full;
  const bw = right-left, bh = bottom-top;
  // Longest continuous span excludes sleeves that extend below the hem.
  const span = (a,b) => Math.max(0, ...widths.slice(top+Math.floor(bh*a), top+Math.ceil(bh*b))) / bw;
  // Sample the median span near each edge so a belt loop or cuff can't set the scale.
  function edge(start, end) {
    const rows = [];
    for (let y = top+Math.floor(bh*start); y < top+Math.ceil(bh*end); y++) {
      if (widths[y] >= bw*.2) rows.push(y);
    }
    if (!rows.length) return { width: Math.max(.45, span(start,end)), center: .5 };
    rows.sort((a,b) => widths[a]-widths[b]);
    const row = rows[Math.floor(rows.length/2)];
    return { width: widths[row]/bw, center: (centers[row]-left)/bw };
  }
  const band = edge(.01,.08), hem = edge(.84,.97);
  const shape = { x: left/w, y: top/h, w: bw/w, h: bh/h, aspect: W/H * (bw/w) / (bh/h),
    band: band.width, bandCenter: band.center,
    waist: hem.width, waistCenter: hem.center, shoulders: Math.max(.38, span(.06,.16)) };
  if (silhouettes.size >= 600) silhouettes.delete(silhouettes.keys().next().value);
  silhouettes.set(key, shape);
  return shape;
}

function measured(img, ready) {
  const read = () => ready(silhouette(img));
  if (img.complete) read();
  else img.onload = img.onerror = read;
}

// Remove transparent padding by positioning the original within the measured box.
function frame(img, shape) {
  Object.assign(img.style, { position: "absolute", width: 100/shape.w+"%", height: 100/shape.h+"%",
    left: -100*shape.x/shape.w+"%", top: -100*shape.y/shape.h+"%", objectFit: "fill" });
}

// Display estimates only. No absolute measurement is inferred from camera pixels.
function garmentCm(item) {
  if (item.length_cm) return item.length_cm;
  const hem = item.garment_length;
  const skirt = {mini:42, knee:59, midi:79, maxi:102};
  if (item.garment_type === "skirt") return skirt[hem];
  if (item.garment_type === "dress") return skirt[hem] && skirt[hem]+42;
  if (["one-piece", "bottom"].includes(item.category)) {
    const inseam = {short:35, knee:57, cropped:80, ankle:95, full:105}[hem];
    return inseam && inseam + (item.category === "one-piece" ? 42 : 0);
  }
  return {cropped:44, waist:54, hip:68, longline:82, knee:100, midi:118, maxi:143}[hem];
}

function hangGarment(button, img, item) {
  const box = el("div", { className: "hanging-piece" });
  const scene = el("div", { className: "hanger" }, box);
  button.prepend(scene);
  box.append(img);
  if (!item.cutout_url) img.classList.add("raw");
  measured(img, shape => {
    frame(img, shape);
    const trousers = item.category === "bottom";
    const top = trousers ? 25 : 15;
    const relative = Math.min(1, (garmentCm(item) || 110)/110);
    box.style.cssText = "top:" + top + "px;aspect-ratio:" + shape.aspect +
      ";width:min(96%,calc((var(--hang-height) - " + (top+5) + "px) * " + (shape.aspect * relative) + "))";
    const wire = trousers ? shape.band*1.03 : Math.min(.84, shape.shoulders*.9);
    box.style.setProperty("--wire", wire*100 + "%");
    if (trousers) box.style.setProperty("--hook", shape.bandCenter*100 + "%");
    box.classList.add(trousers ? "clips" : "shoulders");
  });
}

// Lay garments out in 300 x 400 design units. The waist and floor are shared anchors.
function flatLay(items) {
  const root = el("div", { className: "flat" });
  if (!items.length) { root.append(el("p", { className: "hint", textContent: "Pick items below" })); return root; }
  let remaining = items.length;
  const parts = items.map(item => {
    const img = el("img", { alt: item.name, className: item.cutout_url ? "" : "raw" });
    const slot = el("div", { className: "slot", hidden: true }, img);
    slot.dataset.category = item.category;
    root.append(slot);
    img.src = garmentURL(item, item.photo_url);
    return { img, slot, category: item.category, cm: garmentCm(item), measuredLength: !!item.length_cm };
  });
  for (const part of parts) measured(part.img, shape => {
    part.shape = shape;
    frame(part.img, shape);
    if (!--remaining) arrangeLook(parts);
  });
  return root;
}

function arrangeLook(parts) {
  const by = cat => parts.find(p => p.category === cat);
  const dress = by("one-piece"), upper = dress || by("top") || by("outerwear");
  const lower = !dress && by("bottom"), shoes = by("shoes");
  const extras = parts.filter(p => ![upper, lower, shoes].includes(p));
  function fit(p, maxW, maxH) {
    if (!p) return;
    p.w = Math.min(maxW, maxH*p.shape.aspect);
    p.h = p.w / p.shape.aspect;
  }
  function place(p, x, y, z) {
    p.slot.style.cssText = "left:"+(x-p.w/2)/3+"%;top:"+y/4+"%;width:"+p.w/3+"%;height:"+p.h/4+"%;z-index:"+z;
    p.slot.hidden = false;
  }
  if (parts.length === 1) {
    const p = parts[0];
    fit(p, 228, p.cm ? Math.min(312, p.cm*1.94) : 312);
    place(p, 150, (400-p.h)/2, 1);
    return;
  }
  const side = extras.length && (upper || lower || shoes);
  const center = side ? 100 : 150;
  const mainWidth = side ? 184 : 252;
  function size(p, width, height) {
    if (p?.cm) {
      p.h = p.cm*1.94;
      p.w = p.h*p.shape.aspect;
    } else fit(p, width, height);
  }
  size(lower, 108, 205);
  const waist = lower && !lower.cm ? Math.min(108, Math.max(75, lower.w*lower.shape.band)) : 97;
  if (!lower) size(upper, Math.min(mainWidth, dress ? 224 : waist*1.12 / (upper?.shape.waist || .7)), dress ? 308 : 149);
  const paired = upper && lower;
  const upperCenter = paired ? upper.shape.waistCenter : .5;
  const lowerCenter = lower ? lower.shape.bandCenter : .5;
  if (paired) {
    // Prefer a measured length over an estimate. Break ties at the waistband.
    if ((upper.measuredLength && !lower.measuredLength) || (upper.cm && !lower.cm)) {
      size(upper, mainWidth, 149);
      lower.w = upper.w * upper.shape.waist / lower.shape.band;
      lower.h = lower.w / lower.shape.aspect;
    } else {
      upper.w = lower.w * lower.shape.band / upper.shape.waist;
      upper.h = upper.w / upper.shape.aspect;
    }
  }
  fit(shoes, waist*1.14, 50);
  const waistGap = upper && lower ? 6 : 0;
  // Preserve the ankle position when swapping long trousers for a skirt or shorts.
  const legSpace = shoes && lower?.cm ? Math.max(0, 198-lower.h) :
                   shoes && dress?.cm ? Math.max(0, 280-dress.h) : 0;
  const height = (upper?.h || 0) + (lower?.h || 0) + waistGap + legSpace + (shoes ? shoes.h+4 : 0);
  // Allow for asymmetric sleeves and flares on either side of the waist.
  const extent = (p, anchor) => p ? p.w * 2 * Math.max(anchor, 1-anchor) : 1;
  const factor = Math.min(1, 382/height, mainWidth/extent(upper, upperCenter), mainWidth/extent(lower, lowerCenter));
  for (const p of [upper, lower, shoes]) {
    if (p) { p.w *= factor; p.h *= factor; }
  }
  let y = paired && shoes && lower.cm ? 391-height*factor : (400-height*factor)/2;
  if (upper) { place(upper, center + (.5-upperCenter)*upper.w, y, 3); y += upper.h + waistGap * factor; }
  if (lower) { place(lower, center + (.5-lowerCenter)*lower.w, y, 2); y += lower.h; }
  if (shoes) place(shoes, center, y+(4+legSpace)*factor, 1);
  if (!extras.length) return;
  const step = Math.min(172, 360 / extras.length);
  extras.forEach((p, index) => {
    fit(p, side ? 94 : 210, Math.min(step-8, (p.cm || 160)*1.94*factor));
    place(p, side ? 247 : 150, 200+(index-(extras.length-1)/2)*step-p.h/2, 1);
  });
}

// The same viewer works inside an already open review, editor or comparison dialog.
const zoomDialog = $("#zoom"), area = $("#zoom-area");
const touches = new Map();
let scale = 1, dx = 0, dy = 0;
const clamp = (v, limit) => Math.max(-limit, Math.min(limit, v));

function zoomPicture(img) {
  const full = el("img", { src: img.currentSrc || img.src, alt: img.alt, draggable: false });
  area.replaceChildren(full);
  touches.clear();
  scale = 1;
  dx = dy = 0;
  zoomDialog.showModal();
  drawZoom();
}
function drawZoom() {
  dx = clamp(dx, (scale-1)*area.clientWidth/2);
  dy = clamp(dy, (scale-1)*area.clientHeight/2);
  area.firstChild.style.transform = "translate("+dx+"px,"+dy+"px) scale("+scale+")";
  $("#actual").textContent = Math.round(scale*100)+"%";
  $("#smaller").disabled = scale <= 1;
  $("#larger").disabled = scale >= 6;
}
function changeZoom(factor, point) {
  const next = Math.min(6, Math.max(1, scale*factor));
  const rect = area.getBoundingClientRect();
  const x = point ? point.clientX-rect.left-rect.width/2 : 0;
  const y = point ? point.clientY-rect.top-rect.height/2 : 0;
  dx = x+(dx-x)*next/scale;
  dy = y+(dy-y)*next/scale;
  scale = next;
  drawZoom();
}
$("#larger").onclick = () => changeZoom(1.5);
$("#smaller").onclick = () => changeZoom(1/1.5);
$("#actual").onclick = () => changeZoom(1/scale);
$("#zoom-close").onclick = () => zoomDialog.close();
zoomDialog.onclose = () => { area.replaceChildren(); touches.clear(); };
zoomDialog.onkeydown = e => {
  if (["+", "=", "-", "0"].includes(e.key)) changeZoom(e.key === "0" ? 1/scale : e.key === "-" ? 1/1.5 : 1.5);
};
area.onwheel = e => { e.preventDefault(); changeZoom(Math.exp(-e.deltaY*.002), e); };
area.ondblclick = e => changeZoom(scale > 1 ? 1/scale : 2, e);
function gesture() {
  const [a,b=a] = touches.values();
  return { clientX:(a.clientX+b.clientX)/2, clientY:(a.clientY+b.clientY)/2,
    distance:Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY) || 1 };
}
area.onpointerdown = e => {
  area.setPointerCapture(e.pointerId);
  touches.set(e.pointerId,e);
};
area.onpointermove = e => {
  if (!touches.has(e.pointerId)) return;
  const before = gesture();
  touches.set(e.pointerId,e);
  const after = gesture();
  dx += after.clientX-before.clientX;
  dy += after.clientY-before.clientY;
  changeZoom(after.distance/before.distance, after);
};
area.onlostpointercapture = e => touches.delete(e.pointerId);

const zoomTargets = "#imgs img, .proposal img, .batch-title img, #catalog img, #big, #composition img, #outfit-preview img";
function prepareZoomTargets() {
  document.querySelectorAll(zoomTargets).forEach(img => {
    if (img.tabIndex === 0) return;
    img.tabIndex = 0;
    img.setAttribute("role","button");
    img.setAttribute("aria-label","Zoom " + img.alt);
    img.title = "Zoom";
    img.onclick = () => zoomPicture(img);
    img.onkeydown = e => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zoomPicture(img); }
    };
  });
}
prepareZoomTargets();
for (const node of document.querySelectorAll("#batches,#composition,#outfit-preview")) {
  new MutationObserver(prepareZoomTargets).observe(node, { childList:true, subtree:true });
}
