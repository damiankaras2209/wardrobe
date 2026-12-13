"""Wardrobe desktop worker.

Asks the Wardrobe server for jobs, does the heavy work on this computer (GPU if available),
and uploads the result. Only makes outgoing HTTP requests, so no ports need opening.
Safe to stop at any time: unfinished jobs are handed out again after a few minutes.

Jobs handled:
  cutout  remove the background from a clothing photo
  render  show an outfit on a photo of the person (needs the try-on model, see setup-tryon.bat)
"""
import argparse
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


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def _request(self, method, path, data=None, headers=None, timeout=120):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def claim(self, kinds):
        status, body = self._request("POST", "/api/worker/claim?kinds=" + ",".join(kinds), timeout=30)
        if status == 204:
            return None
        if status != 200:
            raise RuntimeError(f"claim failed: HTTP {status} {body[:200]!r}")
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

    session = new_session(model, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    try:
        print("Running on:", session.inner_session.get_providers()[0])
    except Exception:
        pass
    return lambda img: remove(img, session=session)


def trim(img: Image.Image, pad: float = 0.03) -> Image.Image:
    """Crop to the visible part, with a little margin."""
    box = img.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()
    if box is None:
        raise ValueError("No clothing detected in the photo.")
    m = int(max(img.size) * pad)
    l, t, r, b = box
    return img.crop((max(0, l - m), max(0, t - m), min(img.width, r + m), min(img.height, b + m)))


# ---------- job handlers ----------

def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def handle_cutout(client: Client, job: dict, engines: Engines) -> None:
    photo = Image.open(io.BytesIO(client.download(job["photo_url"]))).convert("RGB")
    client.complete(job, png_bytes(trim(engines.remove(photo).convert("RGBA"))))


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
    """Do one job if there is one. Returns False when the queue is empty. Raises OSError if the server is unreachable."""
    handlers = handlers or build_handlers(engines)
    job = client.claim(list(handlers))
    if job is None:
        return False
    started = time.time()
    try:
        handlers[job["kind"]](client, job, engines)
        print(f"job {job['id']} ({job['kind']}) done in {time.time() - started:.1f}s", flush=True)
    except OSError:
        raise
    except Exception as e:  # report and carry on with the next job
        print(f"job {job['id']} ({job['kind']}) failed: {e}", flush=True)
        try:
            client.fail(job, str(e))
        except Exception:
            pass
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
    engines = Engines(remove=make_remover(a.model))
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
            except ImportError as e:
                print(f"Try-on package missing ({e}): only background removal. Run setup-tryon.bat.", flush=True)
    print(f"Worker ready ({'cutouts and try-on' if engines.tryon else 'cutouts only'}), watching {a.server}. Ctrl+C to stop.", flush=True)
    delay = a.interval
    try:
        while True:
            try:
                busy = run_once(client, engines)
                delay = a.interval
            except OSError as e:
                print(f"Cannot reach the server ({e}). Retrying in {delay:.0f}s.", flush=True)
                busy = False
                delay = min(delay * 2, 60)
            if not busy:
                time.sleep(delay)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
