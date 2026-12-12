"""Wardrobe desktop worker.

Asks the Wardrobe server for jobs, does the heavy work on this computer (GPU if available),
and uploads the result. Only makes outgoing HTTP requests, so no ports need opening.
Safe to stop at any time: unfinished jobs are handed out again after a few minutes.

Jobs handled today:
  cutout  remove the background from a clothing photo
"""
import argparse
import io
import os
import sys
import time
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

    def complete(self, job_id: int, png: bytes):
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="result"; filename="result.png"\r\n'
                "Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
        status, resp = self._request("POST", f"/api/worker/jobs/{job_id}/complete", body,
                                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        if status != 200:
            raise RuntimeError(f"upload failed: HTTP {status} {resp[:200]!r}")

    def fail(self, job_id: int, message: str):
        self._request("POST", f"/api/worker/jobs/{job_id}/fail", json.dumps({"error": message}).encode(),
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

def handle_cutout(client: Client, job: dict, remover) -> None:
    photo = Image.open(io.BytesIO(client.download(job["photo_url"]))).convert("RGB")
    result = trim(remover(photo).convert("RGBA"))
    buf = io.BytesIO()
    result.save(buf, "PNG")
    client.complete(job["id"], buf.getvalue())


HANDLERS = {"cutout": handle_cutout}


def run_once(client: Client, remover, handlers=HANDLERS) -> bool:
    """Do one job if there is one. Returns False when the queue is empty. Raises OSError if the server is unreachable."""
    job = client.claim(list(handlers))
    if job is None:
        return False
    started = time.time()
    try:
        handlers[job["kind"]](client, job, remover)
        print(f"job {job['id']} ({job['kind']}) done in {time.time() - started:.1f}s", flush=True)
    except OSError:
        raise
    except Exception as e:  # report and carry on with the next job
        print(f"job {job['id']} ({job['kind']}) failed: {e}", flush=True)
        try:
            client.fail(job["id"], str(e))
        except Exception:
            pass
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", default=os.environ.get("WARDROBE_URL"), help="e.g. http://192.168.1.50:8080")
    ap.add_argument("--model", default="isnet-general-use",
                    help="rembg model (isnet-general-use, u2net, ...) or 'threshold' for a no-AI test")
    ap.add_argument("--interval", type=float, default=5, help="seconds between checks when idle")
    a = ap.parse_args()
    if not a.server:
        sys.exit("Give the server address with --server http://host:port")

    client = Client(a.server)
    print("Loading background removal model (first run downloads it)...", flush=True)
    remover = make_remover(a.model)
    print(f"Worker ready, watching {a.server}. Press Ctrl+C to stop.", flush=True)
    delay = a.interval
    try:
        while True:
            try:
                busy = run_once(client, remover)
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
