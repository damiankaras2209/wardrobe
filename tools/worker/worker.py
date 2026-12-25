"""Wardrobe desktop worker.

Asks the Wardrobe server for jobs, does the heavy work on this computer (GPU if available),
and uploads the result. Only makes outgoing HTTP requests, so no ports need opening.
Safe to stop at any time: unfinished jobs are handed out again after a few minutes.

Jobs handled:
  analyze  detect items, cut them out, and suggest labels for review
  cutout   redo a single clothing cutout
  render  show an outfit on a photo of the person (needs the try-on model, see setup.bat)
"""
import argparse
import threading
import hashlib
import tempfile
import io
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
import urllib.error
import urllib.request
import uuid
import json

from PIL import Image, ImageChops


class ServerUnavailable(OSError):
    """Transport problems should leave work available for another attempt."""


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.flatlays = False

    def _request(self, method, path, data=None, headers=None, timeout=120):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code >= 500 or e.code == 429:
                raise ServerUnavailable(f"HTTP {e.code}") from e
            return e.code, e.read()
        except OSError as e:
            raise ServerUnavailable(str(e)) from e

    def claim(self, kinds):
        query = "/api/worker/claim?selection=1&flatlays=" + str(int(self.flatlays))
        status, body = self._request("POST", query + "&kinds=" + ",".join(kinds), timeout=30)
        if status == 204:
            return None
        if status != 200:
            raise ServerUnavailable(f"claim failed: HTTP {status} {body[:200]!r}")
        return json.loads(body)

    def download(self, path: str) -> bytes:
        status, body = self._request("GET", path)
        if status != 200:
            raise RuntimeError(f"download failed: HTTP {status}")
        return body

    def upload(self, job, files):
        boundary = uuid.uuid4().hex
        body = bytearray()
        for key, data in files.items():
            body.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{key}.bin"\r\n'
                         'Content-Type: application/octet-stream\r\n\r\n').encode())
            body.extend(data)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode())
        status, resp = self._request("POST", job["complete_url"], bytes(body),
                                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        if status != 200:
            raise RuntimeError(f"upload failed: HTTP {status} {resp[:200]!r}")

    def complete(self, job, png):
        self.upload(job, {"result": png})

    def heartbeat(self, kinds, job, elapsed=None):
        data = {"kinds": list(kinds), "kind": job["kind"], "elapsed": elapsed,
                "id": job["id"], "lease": job.get("lease"), "flatlays": self.flatlays}
        try:
            self._request("POST", "/api/worker/heartbeat", json.dumps(data).encode(),
                          {"Content-Type": "application/json"}, timeout=5)
        except ServerUnavailable:
            pass

    def fail(self, job: dict, message: str):
        self._request("POST", job["fail_url"], json.dumps({"error": message}).encode(),
                      {"Content-Type": "application/json"}, timeout=30)


# ---------- image helpers ----------

def threshold_remover(img: Image.Image) -> Image.Image:
    """Make near-white pixels transparent. No AI: only useful for testing the pipeline."""
    rgb = img.convert("RGB")
    r, g, b = rgb.split()
    darkest = ImageChops.darker(ImageChops.darker(r, g), b)
    out = rgb.convert("RGBA")
    out.putalpha(darkest.point(lambda v: 0 if v >= 235 else 255))
    return out


def flatten(img: Image.Image) -> Image.Image:
    """RGB copy; transparent areas (a cutout) become white, which is what the try-on model expects."""
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB")


def fake_tryon(person: Image.Image, garment: Image.Image, category: str, photo_type: str, masked: bool = False) -> Image.Image:
    """Pastes the garment onto the body area. No AI: only for testing the pipeline without a GPU."""
    person = person.copy()
    person.thumbnail((576, 864))
    w, h = person.size
    box = {"tops": (.25, .20, .75, .48), "bottoms": (.30, .48, .70, .80), "one-pieces": (.25, .20, .75, .80)}[category]
    l, t, r, b = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
    g = garment.convert("RGB")
    g.thumbnail((r - l, b - t))
    mask = ImageChops.darker(ImageChops.darker(*g.split()[:2]), g.split()[2]).point(lambda v: 0 if v >= 235 else 255)
    person.paste(g, (l + (r - l - g.width) // 2, t + (b - t - g.height) // 2), mask)
    return person


def find_weights(preferred: Optional[str]) -> Optional[str]:
    here = Path(__file__).resolve().parent
    for p in [preferred, here / "weights", here.parent / "tryon-test" / "weights"]:
        if p and (Path(p) / "model.safetensors").exists():
            return str(p)
    return None


def make_tryon(weights: str, steps: int):
    from fashn_vton import TryOnPipeline  # imported late: needs torch and the FASHN package

    pipe = TryOnPipeline(weights_dir=weights)

    def run(person, garment, category, photo_type, masked=False):
        # masked=True turns segmentation_free off: the old garment is cut out of the person first. FASHN's advice when
        # the original clothes are not removed properly.
        return pipe(person_image=person, garment_image=garment, category=category, garment_photo_type=photo_type,
                    num_timesteps=steps, segmentation_free=not masked).images[0]
    return run


@dataclass
class Engines:
    """The heavy models this worker has loaded."""
    remove: Callable = None  # image -> RGBA image with the background removed
    tryon: Optional[Callable] = None  # (person, garment, category, photo_type) -> image

    segment: Optional[Callable] = None  # image, optional category -> logits or alpha mask
    analyze: Optional[Callable] = None
    model: str = "rembg"
    renderer: str = "FASHN VTON"
    reconstruct: Optional[Callable] = None


CPU = ["CPUExecutionProvider"]
CUDA = "CUDAExecutionProvider"
_DLL_HANDLES = []


def check_torch():
    """Let PyTorch load its own matched CUDA/cuDNN DLLs before ONNX opens a session."""
    import importlib.util
    if sys.platform == "win32":
        spec = importlib.util.find_spec("torch")
        if not spec or not spec.origin:
            raise RuntimeError("CUDA PyTorch is missing")
        lib = str(Path(spec.origin).parent / "lib")
        if not _DLL_HANDLES:
            # AddDllDirectory alone does not cover LoadLibrary calls inside cuDNN.
            os.environ["PATH"] = lib + os.pathsep + os.environ.get("PATH", "")
            _DLL_HANDLES.append(os.add_dll_directory(lib))
    import torch
    if not torch.cuda.is_available() or not torch.backends.cudnn.is_available():
        raise RuntimeError("PyTorch cannot access CUDA and cuDNN")
    if not str(torch.version.cuda).startswith("12.") or not 90000 <= torch.backends.cudnn.version() < 100000:
        raise RuntimeError("Expected the CUDA 12 and cuDNN 9 PyTorch build")
    # Exercise delayed cuDNN engine loads, which can fail even after import succeeds.
    x = torch.ones((1, 3, 64, 64), device="cuda")
    w = torch.ones((16, 3, 7, 7), device="cuda")
    if torch.nn.functional.conv2d(x, w, stride=4)[0, 0, 0, 0].item() != 147:
        raise RuntimeError("Unexpected CUDA convolution result")
    print(f"PyTorch {torch.__version__} | CUDA {torch.version.cuda} | cuDNN {torch.backends.cudnn.version()} | Conv OK", flush=True)


def providers(device="auto"):
    if device == "cpu":
        return CPU
    try:
        if sys.platform == "win32":
            import ctypes
            if ctypes.WinDLL("nvcuda.dll").cuInit(0) != 0:
                raise RuntimeError("NVIDIA driver initialization failed")
            check_torch()
        import onnxruntime as ort
        if CUDA not in ort.get_available_providers():
            raise RuntimeError("ONNX Runtime CUDA provider missing")
    except Exception as exc:
        print(f"Using CPU for analysis: {str(exc).partition(chr(10))[0] or type(exc).__name__}. Check setup.bat.", flush=True)
        return CPU
    return [CUDA, *CPU]


def check_provider(session, execution):
    if execution[0] == CUDA:
        if session.get_providers()[0] != CUDA:
            raise RuntimeError("ONNX Runtime fell back to CPU during initialization")
        # Never pass the warm-up by silently repeating a failed GPU run on CPU.
        session.disable_fallback()


def make_remover(model: str, execution=None):
    if model == "threshold":
        return threshold_remover
    from rembg import new_session, remove

    execution = execution or providers()
    session = new_session(model, providers=execution)
    check_provider(session.inner_session, execution)
    return lambda img: remove(img, session=session)


def prepare_analysis(model, device, strict=False):
    execution = providers(device)
    if strict and execution[0] != CUDA:
        raise RuntimeError("GPU self-test failed. Check the driver or run setup.bat cpu.")
    if execution[0] == CUDA:
        try:
            segment = make_segmenter(execution)
            remove = make_remover(model, execution)
            sample = Image.new("RGB", (512, 512), "white")
            sample.paste("navy", (96, 80, 416, 432))
            segment(sample)
            remove(sample)
            print(f"SegFormer + {model} | {CUDA} | inference OK", flush=True)
            return remove, segment, True
        except Exception as exc:
            if strict:
                raise
            print(f"GPU inference failed: {str(exc)[:240]}. Restarting both analysis models on CPU.", flush=True)
    print(f"SegFormer + {model} | CPUExecutionProvider", flush=True)
    return make_remover(model, CPU), make_segmenter(CPU), False


# Class IDs from Xenova/segformer_b2_clothes config.json. The model groups jackets and tops.
LABELS = {"top": [4], "outerwear": [4], "bottom": [5, 6], "one-piece": [7],
          "shoes": [9, 10], "accessory": [1, 3, 8, 16, 17]}
MODEL_URL = ("https://huggingface.co/Xenova/segformer_b2_clothes/resolve/"
             "cb6ac44e641faa309f29561c1afe08d87ef52631/onnx/model.onnx")
MODEL_SHA = "12aee5578c95cd43706062d9a37e7359b320c147c92c437681c730a580716ef4"


def download_model(filename, url, checksum):
    directory = Path(os.environ.get("U2NET_HOME", Path.home() / ".u2net"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
        return path
    print(f"Downloading {filename}...", flush=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != checksum:
            raise ValueError("Incomplete or unexpected model download.")
        partial.replace(path)
        return path
    finally:
        partial.unlink(missing_ok=True)


def make_segmenter(execution=None):
    """Load only when a worn shot is requested. Inference stays on the desktop."""
    session = None

    def segment(photo, category=None):
        import numpy as np
        import onnxruntime as ort
        nonlocal session
        if session is None:
            path = download_model("segformer-clothes-b2.onnx", MODEL_URL, MODEL_SHA)
            selected = execution or providers()
            session = ort.InferenceSession(str(path), providers=selected)
            check_provider(session, selected)
        pixels = np.asarray(photo.resize((512, 512), Image.Resampling.BILINEAR), dtype=np.float32) / 255
        pixels -= [0.485, 0.456, 0.406]
        pixels /= [0.229, 0.224, 0.225]
        logits = session.run(None, {session.get_inputs()[0].name: pixels.transpose(2, 0, 1)[None]})[0][0]
        if category is None:
            return logits
        # Resize the margin between target and competing classes to preserve subpixel edges.
        target = LABELS[category]
        other = [i for i in range(len(logits)) if i not in target]
        margin = logits[target].max(axis=0) - logits[other].max(axis=0)
        margin = Image.fromarray(margin).resize(photo.size, Image.Resampling.BILINEAR)
        alpha = np.clip(128 + np.asarray(margin) * 112, 0, 255).astype("uint8")
        return Image.fromarray(alpha)
    return segment


def isolate(photo, alpha, category):
    """Discard detached background objects. Keep a second substantial component for pairs."""
    import numpy as np
    from scipy import ndimage
    mask = np.asarray(alpha)
    regions, count = ndimage.label(mask >= 96, structure=np.ones((3, 3)))
    sizes = np.bincount(regions.ravel())[1:]
    if not count or sizes.max() < max(16, mask.size * .0004):
        raise ValueError("No clothing detected. Check the category and photo type or select the item.")
    if (mask >= 96).mean() > .995:
        raise ValueError("No background detected. Leave a margin around the garment.")
    order = sizes.argsort()[::-1]
    keep = [order[0] + 1]
    if category == "shoes" and count > 1 and sizes[order[1]] >= sizes[order[0]] * .12:
        keep.append(order[1] + 1)
    core = np.isin(regions, keep)
    edge = ndimage.binary_dilation(core, iterations=2)
    clean = Image.fromarray(np.where(edge & (mask > 12), mask, 0).astype("uint8"))
    box = clean.getbbox()
    margin = max(2, round(max(box[2] - box[0], box[3] - box[1]) * .03))
    rgba = photo.convert("RGBA")
    rgba.putalpha(clean)
    rgba.paste((0, 0, 0, 0), mask=clean.point(lambda v: 255 if not v else 0))
    return rgba.crop((box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin))


# ---------- job handlers ----------

def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def analysis_module():
    if __name__ == "__main__" and not __package__:
        import analysis_engine
    else:
        from tools.worker import analysis_engine
    return analysis_engine


def make_analyzer():
    engine = analysis_module()
    classify = None

    def analyze(photo, engines, job):
        nonlocal classify
        print(f"job {job['id']} | SegFormer B2 Clothes | detecting garments and people", flush=True)
        logits = engines.segment(photo)
        if not engine.human(logits.argmax(axis=0)):
            print(f"job {job['id']} | {engines.model} | separating foreground objects", flush=True)
        if classify is None:
            classify = engine.classifier(download_model)
        print(f"job {job['id']} | CLIP ViT-B/32 (CPU) | type and season, Lab color", flush=True)
        return engine.extract(photo, logits, engines.remove, isolate, classify)
    return analyze


def handle_analysis(client, job, engines):
    photo = Image.open(io.BytesIO(client.download(job["photo_url"]))).convert("RGB")
    parts = engines.analyze(photo, engines, job)
    files = {}
    for index, (meta, image) in enumerate(parts):
        files[f"part{index}"] = png_bytes(image)
        add_flatlay(engines, job, image, meta["category"], files, f"flat{index}", meta, photo)
        print(f"job {job['id']} | {index+1}/{len(parts)} | {meta['name']} | {meta['season']}", flush=True)
    files["manifest"] = json.dumps([meta for meta, _ in parts]).encode()
    client.upload(job, files)


def identify(editor, cut, schema, context=None):
    info = editor.describe(cut, schema, context)
    kind = info.get("garment_type")
    if info.get("confident") is not True or kind not in schema["types"]:
        raise ValueError("Uncertain garment type")
    edge = {"skirt": "waistband", "dress": "bodice"}.get(kind)
    if edge and info.get("upper_edge") != edge:
        raise ValueError(f"Cannot confirm {edge} for {kind}")
    category, lengths = schema["types"][kind]
    length = info.get("garment_length")
    pattern = info.get("pattern")
    return dict(category=category, garment_type=kind, garment_length=length if length in lengths else "",
                pattern=pattern if pattern in schema["patterns"] else "")


class SkirtProportionsUncertain(ValueError):
    """The garment passed identity checks but its scale needs visual review."""


def skirt_ratio(mask):
    """Estimate length / waistband width, ignoring hem flare and thin hanger remnants."""
    import numpy as np
    # Use substantial rows to locate the fabric rather than a stray pixel at an edge.
    counts = mask.sum(axis=1)
    rows = np.flatnonzero(counts >= max(2, counts.max() * .10))
    if len(rows) < 12:
        raise SkirtProportionsUncertain("Too few fabric rows to measure the waistband")
    height = rows[-1] - rows[0] + 1
    # Skip the curved top edge. Median span is insensitive to holes in the mask.
    band = mask[rows[0]+round(height*.04):rows[0]+round(height*.13)]
    band = band[band.any(axis=1)]
    if not len(band):
        raise SkirtProportionsUncertain("Waistband not visible")
    spans = band.shape[1] - band.argmax(axis=1) - band[:, ::-1].argmax(axis=1)
    return height / float(np.median(spans))


def verify_flatlay(source, result, expected, actual, worn):
    import numpy as np
    from skimage.color import rgb2lab

    for key in ("garment_type", "garment_length", "pattern"):
        if expected.get(key) and expected[key] != actual[key]:
            raise ValueError(f"{key}: expected {expected[key]}, got {actual[key] or 'unknown'}")

    def fabric(cut):
        pixels = np.asarray(cut)
        mask = pixels[:, :, 3] >= 128
        if not mask.any():
            raise ValueError("Empty garment mask")
        rgb = pixels[mask, :3]
        lab = rgb2lab(rgb[::max(1, len(rgb)//3000)])
        return np.median(lab, axis=0), mask

    color, source_mask = fabric(source)
    rendered, output_mask = fabric(result)
    if np.linalg.norm(color-rendered) > 28:
        raise ValueError("Fabric color changed")
    if worn or expected["category"] != "bottom":
        return
    if expected.get("garment_type") == "skirt":
        ratio, new_ratio = skirt_ratio(source_mask), skirt_ratio(output_mask)
        reading = f"skirt length/waistband {ratio:.2f} -> {new_ratio:.2f}"
        if not .72 <= new_ratio/ratio <= 1.38:
            raise SkirtProportionsUncertain(reading)
        print(f"Proportions OK | {reading}", flush=True)
        return

    def aspect(mask):
        y, x = np.where(mask)
        return (np.ptp(y)+1)/(np.ptp(x)+1)

    ratio, new_ratio = aspect(source_mask), aspect(output_mask)
    if not .72 <= new_ratio/ratio <= 1.38:
        raise ValueError(f"Garment proportions changed: {ratio:.2f} -> {new_ratio:.2f}")


def add_flatlay(engines, job, cut, category, files, key, meta=None, photo=None):
    editor = engines.reconstruct
    if not editor or category not in ("top", "outerwear", "bottom", "one-piece"):
        return
    checked = hasattr(editor, "describe")
    details = {}
    if checked:
        try:
            print(f"job {job['id']} | Qwen3-VL 2B | identify {key}", flush=True)
            schema = job["garments"]
            if meta is not None:
                details = identify(editor, cut, schema, photo)
                meta.update(details)
                category = details["category"]
                meta["name"] = " ".join(filter(None, [meta["color"], details["garment_length"], details["garment_type"]]))
            else:
                # A corrected type is authoritative, even if the source classifier disagreed.
                if not job.get("garment_type") or not job.get("garment_length"):
                    try:
                        guess = identify(editor, cut, schema, photo)
                    except ValueError:
                        if not job.get("garment_type"):
                            raise
                    else:
                        if guess["category"] == category and job.get("garment_type") in ("", None, guess["garment_type"]):
                            details = guess
                        elif not job.get("garment_type"):
                            raise ValueError("Check category and choose the garment type")
                details.update({k: job[k] for k in ("category", "garment_type", "garment_length", "pattern", "length_cm")
                                if job.get(k)})
                files["details"] = json.dumps(details).encode()
            if details.get("garment_type") in ("skirt", "dress") and not details.get("garment_length"):
                raise ValueError("Choose a hem length before reconstruction")
        except Exception as exc:
            print(f"job {job['id']} | keeping original for review: {exc}", flush=True)
            files[key + "_failed"] = b"1"
            return
    for attempt in range(2 if checked else 1):
        try:
            print(f"job {job['id']} | FLUX.2 Klein 4B | {key} | {details or category} | attempt {attempt+1}", flush=True)
            generated = (editor(cut, category, details, bool(attempt)) if checked else editor(cut, category)).convert("RGB")
            if engines.segment:
                print(f"job {job['id']} | SegFormer B2 Clothes | checking generated image", flush=True)
                if analysis_module().human(engines.segment(generated).argmax(axis=0)):
                    raise ValueError("Possible person in generated photo")
            print(f"job {job['id']} | {engines.model} | mask reconstructed garment", flush=True)
            mask = engines.remove(generated).convert("RGBA").getchannel("A")
            result = isolate(generated, mask, category)
            if min(result.size) < min(generated.size) * .1:
                raise ValueError("Reconstructed garment too small")
            if checked:
                print(f"job {job['id']} | Qwen3-VL 2B | validate type, hem, pattern and proportions", flush=True)
                actual = identify(editor, result, schema)
                try:
                    verify_flatlay(cut, result, details, actual, (meta or job).get("shot") == "worn")
                except SkirtProportionsUncertain as exc:
                    # An uncertain geometric estimate alone should not cost another diffusion pass.
                    # A separate upload field prevents older servers from auto-selecting this image.
                    files[key + "_review"] = png_bytes(result)
                    print(f"job {job['id']} | {key} saved for review: {exc}", flush=True)
                    return
            files[key] = png_bytes(result)
            return
        except ValueError as exc:
            print(f"job {job['id']} | {key} rejected: {exc}", flush=True)
        except Exception as exc:
            print(f"job {job['id']} | {key} reconstruction unavailable: {exc}", flush=True)
            break
    files[key + "_failed"] = b"1"


def handle_cutout(client: Client, job: dict, engines: Engines) -> None:
    category = job.get("category", "top")
    if job.get("reference_url"):
        cut = Image.open(io.BytesIO(client.download(job["reference_url"]))).convert("RGBA")
        files = {"result": png_bytes(cut)}
        add_flatlay(engines, job, cut, category, files, "flat")
        client.upload(job, files)
        return
    photo = Image.open(io.BytesIO(client.download(job["photo_url"]))).convert("RGB")
    focus = job.get("focus")
    box = None
    if focus:
        box = tuple(round(v * d) for v, d in zip(focus, photo.size * 2))
    worn = job.get("shot") == "worn"
    alpha = None
    if not worn and engines.analyze:
        print(f"job {job['id']} | SegFormer B2 Clothes | checking for a person", flush=True)
        logits = engines.segment(photo)
        engine = analysis_module()
        worn = engine.human(logits.argmax(axis=0))
        if worn:
            alpha = engine.class_mask(photo, logits, LABELS[category])
    if worn:
        print(f"job {job['id']} | SegFormer B2 Clothes | {category}", flush=True)
        if engines.segment is None:
            raise ValueError("This worker needs the clothing segmentation model.")
        # Keep full body context for parsing, then restrict the mask to the selected area.
        if alpha is None:
            alpha = engines.segment(photo, category)
        if box:
            photo, alpha = photo.crop(box), alpha.crop(box)
    else:
        if box:
            photo = photo.crop(box)
        print(f"job {job['id']} | {engines.model} | foreground", flush=True)
        alpha = engines.remove(photo).convert("RGBA").getchannel("A")
    cut = isolate(photo, alpha, category)
    files = {}
    add_flatlay(engines, job, cut, category, files, "flat", photo=photo)
    if files:
        client.upload(job, dict(files, result=png_bytes(cut)))
    else:
        client.complete(job, png_bytes(cut))


def handle_render(client: Client, job: dict, engines: Engines) -> None:
    """Dress the person one garment at a time (top first, then bottoms), feeding each result into the next step."""
    print(f"job {job['id']} | {engines.renderer} | virtual try-on", flush=True)
    current = flatten(Image.open(io.BytesIO(client.download(job["person_url"]))))
    for step in job["steps"]:
        garment = flatten(Image.open(io.BytesIO(client.download(step["garment_url"]))))
        if step["category"] not in ("tops", "bottoms", "one-pieces"):  # the model has no other categories
            raise ValueError(f"The try-on model cannot dress '{step['category']}'.")
        current = engines.tryon(current, garment, step["category"], step["garment_photo_type"], masked=bool(job.get("masked")))
    client.complete(job, png_bytes(current))


def build_handlers(engines: Engines) -> dict:
    handlers = {"cutout": handle_cutout}
    if engines.analyze:
        handlers["analyze"] = handle_analysis
    if engines.tryon:
        handlers["render"] = handle_render
    return handlers


def run_once(client: Client, engines: Engines, handlers=None) -> bool:
    """Do one job if there is one. Returns False when the queue is empty. Raises ServerUnavailable if the server is unreachable."""
    handlers = handlers or build_handlers(engines)
    if isinstance(client, Client):
        client.flatlays = engines.reconstruct is not None
    job = client.claim(list(handlers))
    if job is None:
        return False
    print(f"job {job['id']} ({job['kind']}) starting", flush=True)
    started = time.monotonic()
    stop = threading.Event()

    def ping():
        while not stop.wait(10):
            client.heartbeat(handlers, job)

    if hasattr(client, "heartbeat"):
        threading.Thread(target=ping, daemon=True).start()
    try:
        handlers[job["kind"]](client, job, engines)
        duration = time.monotonic() - started
        if hasattr(client, "heartbeat"):
            client.heartbeat(handlers, job, duration)
        print(f"job {job['id']} ({job['kind']}) done in {duration:.1f}s", flush=True)
    except ServerUnavailable:
        raise
    except Exception as e:  # report and carry on with the next job
        print(f"job {job['id']} ({job['kind']}) failed: {e}", flush=True)
        try:
            client.fail(job, str(e))
        except Exception as report_error:
            print(f"Could not report failure: {report_error}", flush=True)
    finally:
        stop.set()
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("WARDROBE_URL"), help="e.g. http://192.168.1.50:8080")
    ap.add_argument("--device", choices=["auto", "cpu"], default="auto", help="ONNX segmentation device")
    ap.add_argument("--model", default="isnet-general-use",
                    help="rembg model (isnet-general-use, u2net, ...) or 'threshold' for a no-AI test")
    ap.add_argument("--tryon", choices=["auto", "off", "fake"], default="auto",
                    help="auto: use the FASHN model if installed; fake: paste garments, no AI (pipeline test)")
    ap.add_argument("--tryon-weights", help="folder with model.safetensors (default: ./weights or ../tryon-test/weights)")
    ap.add_argument("--steps", type=int, default=30, help="try-on diffusion steps (20 fast, 50 quality)")
    ap.add_argument("--interval", type=float, default=5, help="seconds between checks when idle")
    ap.add_argument("--reconstruct", choices=["auto", "on", "low", "off"], default="auto",
                    help="Local FLUX.2 Klein reference editing. Low uses sequential CPU offload.")
    ap.add_argument("--check-gpu", action="store_true", help="Run both real analysis models and exit")
    a = ap.parse_args()
    if a.check_gpu:
        prepare_analysis(a.model, a.device, strict=True)
        return
    if not a.server:
        sys.exit("Give the server address with --server http://host:port")

    client = Client(a.server)
    print("Python:", sys.executable, flush=True)
    remove, segment, gpu = prepare_analysis(a.model, a.device)
    engines = Engines(remove=remove, segment=segment, analyze=make_analyzer(), model=a.model)
    if a.reconstruct != "off":
        if __package__:
            from . import reconstruct
        else:
            import reconstruct
        if a.reconstruct != "auto" or (reconstruct.ENV / "ready").exists():
            print("Loading FLUX.2 Klein 4B for local garment reconstruction...", flush=True)
            try:
                if not (reconstruct.ENV / "vision-ready").exists():
                    raise RuntimeError("Run setup.bat all to install Qwen3-VL before reconstructing")
                engines.reconstruct = reconstruct.LocalEditor(a.reconstruct)
            except Exception as exc:
                if a.reconstruct != "auto":
                    sys.exit(f"Reconstruction unavailable: {exc}")
                print(f"Reconstruction unavailable: {exc}", flush=True)
    print("Flat lays:", "FLUX.2 Klein 4B" if engines.reconstruct else "off (setup.bat)", flush=True)
    if a.tryon == "fake":
        engines.tryon = fake_tryon
        engines.renderer = "test compositor"
    elif a.tryon == "auto" and (gpu or a.device == "cpu"):
        # --device cpu only affects segmentation. Try-on still needs the Torch DLLs.
        weights = find_weights(a.tryon_weights)
        if not weights:
            print("Optional try-on disabled. Photo analysis and cutouts are available.", flush=True)
        else:
            try:
                if not gpu and sys.platform == "win32":
                    check_torch()
                print("Loading try-on model...", flush=True)
                engines.tryon = make_tryon(weights, a.steps)
            except Exception as e:
                print(f"Try-on unavailable ({e}): analysis remains available. Run setup.bat.", flush=True)
    print(f"Worker ready ({'analysis, cutouts and try-on' if engines.tryon else 'analysis and cutouts'}), watching {a.server}. Ctrl+C to stop.", flush=True)
    delay = a.interval
    try:
        while True:
            try:
                busy = run_once(client, engines)
                delay = a.interval
            except ServerUnavailable as e:
                print(f"Cannot reach the server ({e}). Retrying in {delay:.0f}s.", flush=True)
                busy = False
                delay = min(delay * 2, 60)
            if not busy:
                time.sleep(delay)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
