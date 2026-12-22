"""Wardrobe desktop worker.

Asks the Wardrobe server for jobs, does the heavy work on this computer (GPU if available),
and uploads the result. Only makes outgoing HTTP requests, so no ports need opening.
Safe to stop at any time: unfinished jobs are handed out again after a few minutes.

Jobs handled:
  cutout  remove the background from a clothing photo
  render  show an outfit on a photo of the person (needs the try-on model, see setup-tryon.bat)
"""
import argparse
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
        status, body = self._request("POST", "/api/worker/claim?selection=1&kinds=" + ",".join(kinds), timeout=30)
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

    def complete(self, job: dict, png: bytes):
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="result"; filename="result.png"\r\n'
                "Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
        status, resp = self._request("POST", job["complete_url"], body,
                                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        if status != 200:
            raise RuntimeError(f"upload failed: HTTP {status} {resp[:200]!r}")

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

    segment: Optional[Callable] = None  # image, category -> alpha mask


def preload_cuda() -> None:
    """Let onnxruntime find the CUDA 12 libraries that PyTorch ships, instead of needing a system-wide CUDA install."""
    try:
        import torch  # noqa: F401  loading it puts its CUDA libraries into the process
    except ImportError:
        pass
    try:
        import onnxruntime

        if hasattr(onnxruntime, "preload_dlls"):
            onnxruntime.preload_dlls()
    except Exception as e:  # no onnxruntime, or an old one: not fatal, it will fall back to the CPU
        print(f"(CUDA preload skipped: {e})", flush=True)


def make_remover(model: str):
    if model == "threshold":
        return threshold_remover
    from rembg import new_session, remove  # imported late so tests and --help work without it

    import onnxruntime as ort
    providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in ort.get_available_providers()]
    session = new_session(model, providers=providers)
    try:
        print("Running on:", session.inner_session.get_providers()[0])
    except Exception:
        pass
    return lambda img: remove(img, session=session)


# Class IDs from Xenova/segformer_b2_clothes config.json. The model groups jackets and tops.
LABELS = {"top": [4], "outerwear": [4], "bottom": [5, 6], "one-piece": [7],
          "shoes": [9, 10], "accessory": [1, 3, 8, 16, 17]}
MODEL_URL = ("https://huggingface.co/Xenova/segformer_b2_clothes/resolve/"
             "cb6ac44e641faa309f29561c1afe08d87ef52631/onnx/model.onnx")
MODEL_SHA = "12aee5578c95cd43706062d9a37e7359b320c147c92c437681c730a580716ef4"


def clothes_weights():
    directory = Path(os.environ.get("U2NET_HOME", Path.home() / ".u2net"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "segformer-clothes-b2.onnx"
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == MODEL_SHA:
        return path
    print("Downloading clothing segmentation model (105 MiB)...", flush=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with urllib.request.urlopen(MODEL_URL, timeout=120) as response, partial.open("wb") as out:
            digest = hashlib.sha256()
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != MODEL_SHA:
            raise ValueError("Incomplete or unexpected clothing model download.")
        partial.replace(path)
        return path
    finally:
        partial.unlink(missing_ok=True)


def make_segmenter():
    """Load only when a worn shot is requested. Inference stays on the desktop."""
    session = None

    def segment(photo, category):
        import numpy as np
        import onnxruntime as ort
        nonlocal session
        if session is None:
            providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider")
                         if p in ort.get_available_providers()]
            session = ort.InferenceSession(str(clothes_weights()), providers=providers)
            print("Clothing segmentation:", session.get_providers()[0], flush=True)
        pixels = np.asarray(photo.resize((512, 512), Image.Resampling.BILINEAR), dtype=np.float32) / 255
        pixels -= [0.485, 0.456, 0.406]
        pixels /= [0.229, 0.224, 0.225]
        logits = session.run(None, {session.get_inputs()[0].name: pixels.transpose(2, 0, 1)[None]})[0][0]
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
    return rgba.crop((box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin))


# ---------- job handlers ----------

def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def handle_cutout(client: Client, job: dict, engines: Engines) -> None:
    photo = Image.open(io.BytesIO(client.download(job["photo_url"]))).convert("RGB")
    category = job.get("category", "top")
    focus = job.get("focus")
    box = None
    if focus:
        box = tuple(round(v * d) for v, d in zip(focus, photo.size * 2))
    if job.get("shot") == "worn":
        if engines.segment is None:
            raise ValueError("This worker needs the clothing segmentation model.")
        # Keep full body context for parsing, then restrict the mask to the selected area.
        alpha = engines.segment(photo, category)
        if box:
            photo, alpha = photo.crop(box), alpha.crop(box)
    else:
        if box:
            photo = photo.crop(box)
        alpha = engines.remove(photo).convert("RGBA").getchannel("A")
    client.complete(job, png_bytes(isolate(photo, alpha, category)))


def handle_render(client: Client, job: dict, engines: Engines) -> None:
    """Dress the person one garment at a time (top first, then bottoms), feeding each result into the next step."""
    current = flatten(Image.open(io.BytesIO(client.download(job["person_url"]))))
    for step in job["steps"]:
        garment = flatten(Image.open(io.BytesIO(client.download(step["garment_url"]))))
        if step["category"] not in ("tops", "bottoms", "one-pieces"):  # the model has no other categories
            raise ValueError(f"The try-on model cannot dress '{step['category']}'.")
        current = engines.tryon(current, garment, step["category"], step["garment_photo_type"], masked=bool(job.get("masked")))
    client.complete(job, png_bytes(current))


def build_handlers(engines: Engines) -> dict:
    handlers = {"cutout": handle_cutout}
    if engines.tryon:
        handlers["render"] = handle_render
    return handlers


def run_once(client: Client, engines: Engines, handlers=None) -> bool:
    """Do one job if there is one. Returns False when the queue is empty. Raises ServerUnavailable if the server is unreachable."""
    handlers = handlers or build_handlers(engines)
    job = client.claim(list(handlers))
    if job is None:
        return False
    print(f"job {job['id']} ({job['kind']}) starting", flush=True)
    started = time.time()
    try:
        handlers[job["kind"]](client, job, engines)
        print(f"job {job['id']} ({job['kind']}) done in {time.time() - started:.1f}s", flush=True)
    except ServerUnavailable:
        raise
    except Exception as e:  # report and carry on with the next job
        print(f"job {job['id']} ({job['kind']}) failed: {e}", flush=True)
        try:
            client.fail(job, str(e))
        except Exception as report_error:
            print(f"Could not report failure: {report_error}", flush=True)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("WARDROBE_URL"), help="e.g. http://192.168.1.50:8080")
    ap.add_argument("--model", default="isnet-general-use",
                    help="rembg model (isnet-general-use, u2net, ...) or 'threshold' for a no-AI test")
    ap.add_argument("--tryon", choices=["auto", "off", "fake"], default="auto",
                    help="auto: use the FASHN model if installed; fake: paste garments, no AI (pipeline test)")
    ap.add_argument("--tryon-weights", help="folder with model.safetensors (default: ./weights or ../tryon-test/weights)")
    ap.add_argument("--steps", type=int, default=30, help="try-on diffusion steps (20 fast, 50 quality)")
    ap.add_argument("--interval", type=float, default=5, help="seconds between checks when idle")
    a = ap.parse_args()
    if not a.server:
        sys.exit("Give the server address with --server http://host:port")

    client = Client(a.server)
    preload_cuda()
    print("Loading background removal model (first run downloads it)...", flush=True)
    engines = Engines(remove=make_remover(a.model), segment=make_segmenter())
    if a.tryon == "fake":
        engines.tryon = fake_tryon
    elif a.tryon == "auto":
        weights = find_weights(a.tryon_weights)
        if not weights:
            print("Try-on model not found: only background removal. Run setup-tryon.bat to add try-on renders.", flush=True)
        else:
            try:
                print("Loading try-on model...", flush=True)
                engines.tryon = make_tryon(weights, a.steps)
            except Exception as e:
                print(f"Try-on unavailable ({e}): only background removal. Run setup-tryon.bat.", flush=True)
    print(f"Worker ready ({'cutouts and try-on' if engines.tryon else 'cutouts only'}), watching {a.server}. Ctrl+C to stop.", flush=True)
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
