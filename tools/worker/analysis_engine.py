"""Local garment extraction and zero-shot labeling. No photo leaves the worker."""
import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

CLIP = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/6b7c523703ae26e39be4b03774966f8571c7f523/"
FILES = {
    "tokenizer.json": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
    "onnx/text_model_quantized.onnx": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",
    "onnx/vision_model_quantized.onnx": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
}
TYPES = {
    "top": ["T-shirt", "shirt", "blouse", "sweater", "hoodie", "tank top", "cardigan"],
    "outerwear": ["coat", "long winter coat", "trench coat", "fleece jacket", "denim jacket", "jacket", "blazer", "puffer jacket"],
    "bottom": ["jeans", "trousers", "shorts", "skirt", "leggings"],
    "one-piece": ["dress", "jumpsuit"],
    "shoes": ["sneakers", "boots", "ankle boots", "hiking boots", "sandals", "shoes"],
    "accessory": ["hat", "bag", "scarf", "belt", "sunglasses", "watch"],
}
SEASONS = {"winter": "heavy warm winter clothing", "summer": "light hot summer clothing",
           "spring": "spring clothing", "autumn": "autumn clothing", "all": "everyday year-round clothing"}
COLORS = {"Black": "181818", "Gray": "808080", "White": "eeeeee", "Cream": "eadac1",
          "Beige": "c0a789", "Brown": "784931", "Red": "c83132", "Burgundy": "721e32",
          "Pink": "eb93b4", "Orange": "e87a2a", "Yellow": "e1be37", "Green": "32764d",
          "Olive": "777844", "Teal": "268883", "Navy": "1e2c4e", "Blue": "4169a1",
          "Light blue": "99c2df", "Purple": "754885"}
GROUPS = [([4], ("top", "outerwear")), ([5], ("bottom",)), ([6], ("bottom",)),
          ([7], ("one-piece",)), ([9, 10], ("shoes",))] + [([i], ("accessory",)) for i in (1, 3, 8, 16, 17)]


def dominant_color(cut):
    rgba = np.asarray(cut)
    rgb = rgba[:, :, :3][rgba[:, :, 3] >= 128][::4]
    if not len(rgb):
        raise ValueError("No solid pixels in garment.")
    # Vote over garment pixels only. Lab distances separate dark blues from black.
    from skimage.color import rgb2lab
    palette = np.array([list(bytes.fromhex(value)) for value in COLORS.values()], dtype=np.uint8)
    distances = rgb2lab(rgb[::max(1, len(rgb)//4000)])[:, None] - rgb2lab(palette)
    votes = np.square(distances).sum(axis=2).argmin(axis=1)
    return list(COLORS)[np.bincount(votes).argmax()]


def classifier(download):
    """Quantized CLIP runs on CPU. Cache text embeddings for subsequent photos."""
    import onnxruntime as ort
    from tokenizers import Tokenizer
    files = [str(download("clip-" + name.split("/")[-1], CLIP + name, sha)) for name, sha in FILES.items()]
    tokenizer = Tokenizer.from_file(files[0])
    tokenizer.enable_padding(pad_id=49407)
    types = [(cat, name) for cat, names in TYPES.items() for name in names]
    templates = ["a product photo of a {}", "a photo of a {} on a white background", "a cutout of a {} with the background removed"]
    prompts = [template.format(name) for template in templates for _, name in types] + list(SEASONS.values())
    tokens = tokenizer.encode_batch(prompts)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    text = ort.InferenceSession(files[1], opts, providers=["CPUExecutionProvider"])
    embeddings = text.run(None, {"input_ids": np.array([x.ids for x in tokens], dtype=np.int64)})[0]
    embeddings /= np.linalg.norm(embeddings, axis=1, keepdims=True)
    classes = embeddings[:-len(SEASONS)].reshape(len(templates), len(types), -1).mean(axis=0)
    classes /= np.linalg.norm(classes, axis=1, keepdims=True)
    embeddings = np.vstack([classes, embeddings[-len(SEASONS):]])
    del text
    vision = ort.InferenceSession(files[2], opts, providers=["CPUExecutionProvider"])

    def classify(cut, allowed):
        canvas = Image.new("RGB", cut.size, "white")
        canvas.paste(cut, mask=cut.getchannel("A"))
        # Combine the silhouette with a close view of the fabric and fastening.
        views = [ImageOps.pad(canvas, (224, 224), color="white"), ImageOps.fit(canvas, (224, 224))]
        pixels = np.stack([np.asarray(view, dtype=np.float32) for view in views]) / 255
        pixels -= [0.48145466, 0.4578275, 0.40821073]
        pixels /= [0.26862954, 0.26130258, 0.27577711]
        vectors = vision.run(None, {"pixel_values": pixels.transpose(0, 3, 1, 2)})[0]
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        scores = embeddings @ vectors.mean(axis=0)
        index = max((i for i, (cat, _) in enumerate(types) if cat in allowed), key=lambda i: scores[i])
        cat, name = types[index]
        # Prefer a broad garment name when specific styles score almost identically.
        if cat in ("outerwear", "shoes"):
            close = [i for i, (c, _) in enumerate(types) if c == cat and scores[index] - scores[i] < .006]
            if len(close) >= 3:
                name = "outerwear" if cat == "outerwear" else "shoes"
        seasons = scores[len(types):]
        ranked = seasons.argsort()
        season = list(SEASONS)[ranked[-1]] if seasons[ranked[-1]] - seasons[ranked[-2]] > .008 else "all"
        color = dominant_color(cut)
        kind = {"long winter coat": "coat", "denim jacket": "jacket", "fleece jacket": "jacket"}.get(name, name)
        if cat in ("shoes", "accessory") or kind == "outerwear":
            kind = ""
        return dict(category=cat, name=color + " " + name, color=color, season=season, garment_type=kind)
    return classify


def human(labels):
    # Hair, face, arms or legs. Never pass a detected person to a general foreground remover.
    return np.isin(labels, [2, 11, 12, 13, 14, 15]).mean() >= .003


def components(alpha, minimum, group):
    regions, count = ndimage.label(alpha >= 110, structure=np.ones((3, 3)))
    if not count:
        return
    sizes = np.bincount(regions.ravel())[1:]
    ids = [idx for idx in sizes.argsort()[::-1][:12]
           if sizes[idx] >= max(24, alpha.size * minimum, sizes.max() * (.22 if group == "shoes" else .05))]
    boxes = ndimage.find_objects(regions)
    while ids:
        first = ids.pop(0)
        chosen = [first + 1]
        if group in ("legs", "shoes"):
            y, x = boxes[first]
            height, width = y.stop - y.start, x.stop - x.start
            candidates = []
            for other in ids:
                v, u = boxes[other]
                h, w = v.stop - v.start, u.stop - u.start
                # A coat can hide the waistband. Merge two narrow legs at similar heights.
                if group == "legs" and (width > .68 * height or w > .68 * h):
                    continue
                gap = max(x.start - u.stop, u.start - x.stop, 0)
                offset = abs(y.stop - v.stop)
                if (min(height, h) >= max(height, h)*.48 and offset < .55*max(height, h)
                        and gap < (max(height, h)*.65 if group == "legs" else max(width, w)*3)):
                    candidates.append((gap + offset, other))
            if candidates:
                second = min(candidates)[1]
                chosen.append(second + 1)
                ids.remove(second)
        core = np.isin(regions, chosen)
        yield ndimage.binary_dilation(core, iterations=2), len(chosen) == 2


def class_mask(photo, logits, ids):
    margin = logits[ids].max(axis=0) - np.delete(logits, ids, axis=0).max(axis=0)
    full = Image.fromarray(margin).resize(photo.size, Image.Resampling.BILINEAR)
    return Image.fromarray(np.clip(128 + np.asarray(full)*112, 0, 255).astype("uint8"))


def extract(photo, logits, remove, isolate, classify):
    labels = logits.argmax(axis=0)
    worn = human(labels)
    groups = []
    if worn:
        for ids, allowed in GROUPS:
            if np.isin(labels, ids).mean() < .001:
                continue
            alpha = np.asarray(class_mask(photo, logits, ids))
            groups.append((alpha, allowed, "legs" if ids == [6] else "shoes" if 9 in ids else ""))
    else:
        alpha = np.asarray(remove(photo).getchannel("A"))
        groups.append((alpha, tuple(TYPES), ""))
    results = []
    for alpha, allowed, group in groups:
        for part, pair in components(alpha, .001 if worn else .006, group):
            mask = Image.fromarray(np.where(part, alpha, 0).astype("uint8"))
            try:
                cut = isolate(photo, mask, "shoes" if pair else "top")
            except ValueError:
                continue
            meta = classify(cut, allowed)
            x, y, r, b = mask.point(lambda v: 255 if v >= 110 else 0).getbbox()
            meta["focus"] = [max(0, x/photo.width-.025), max(0, y/photo.height-.025),
                             min(1, r/photo.width+.025), min(1, b/photo.height+.025)]
            meta["shot"] = "worn" if worn else "flat"
            results.append((meta, cut))
            if len(results) >= 12:
                return results
    if not results:
        raise ValueError("No clear garment found. Try a closer photo or select an item manually.")
    return results
