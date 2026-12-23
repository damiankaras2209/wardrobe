"""Local reference-conditioned flat lays. The model runs in its own Python environment."""
import atexit
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageOps

MODEL = "black-forest-labs/FLUX.2-klein-4B"
ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv-reconstruct"
PYTHON = ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
POSES = {
    "top": "Level the shoulders and hem. Lay any sleeves out symmetrically, uncrossed.",
    "outerwear": "Straighten the placket, collar and hem. Extend both sleeves gently outward.",
    "bottom": "Place the waistband level at the top. Straighten the hem and any legs, side by side.",
    "one-piece": "Center the neckline above the waist. Spread the lower half evenly, hem level.",
}


def reference(cut):
    box = cut.getchannel("A").getbbox()
    if not box:
        raise ValueError("Empty garment reference")
    piece = ImageOps.contain(cut.crop(box), (896, 896), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (1024, 1024), "white")
    canvas.paste(piece, ((1024-piece.width)//2, (1024-piece.height)//2), piece)
    return canvas


def edit(pipe, image, category, generator):
    prompt = (
        "Reconstruct this exact garment as one complete front-facing e-commerce flat lay. "
        "Remove the wearer, mannequin, hanger and other objects. Unfold the garment, "
        "restore hidden fabric by continuing the visible construction, straighten the silhouette. "
        + POSES[category] +
        " Photograph directly from above, perfectly centered with clear space on every side. "
        "Steam out wrinkles and creases. Relight evenly with soft diffuse neutral studio light, "
        "no directional shadows, on seamless pure white. Keep the same color, proportions, "
        "fabric grain, intentional pleats, pattern, lettering, logos, seams, pockets and fasteners. "
        "Do not add styling, labels or decorations."
    )
    return pipe(image=image, prompt=prompt, height=1024, width=1024, num_inference_steps=4,
                guidance_scale=1.0, generator=generator).images[0]


def encode(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def decode(data):
    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        return image.convert("RGB")


def serve(mode):
    # Reserve stdout for one JSON reply per line. Model diagnostics go to the console.
    output = sys.stdout
    sys.stdout = sys.stderr
    import torch
    from diffusers import Flux2KleinPipeline
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("Reconstruction requires a CUDA GPU with bfloat16 support.")
    pipe = Flux2KleinPipeline.from_pretrained(MODEL, torch_dtype=torch.bfloat16,
                                               local_files_only=mode != "install")
    if mode == "install":
        return
    if mode == "auto" and torch.cuda.mem_get_info()[0] < 13 * 1024**3:
        mode = "low"
    print("FLUX.2 offload:", "sequential" if mode == "low" else "model", flush=True)
    if mode == "low":
        pipe.enable_sequential_cpu_offload()
    else:
        pipe.enable_model_cpu_offload()
    if hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    print('{"ready":true}', file=output, flush=True)
    for line in sys.stdin:
        try:
            job = json.loads(line)
            gen = torch.Generator(device="cpu")
            gen.seed()
            result = edit(pipe, decode(job["image"]), job["category"], gen)
            reply = {"image": encode(result)}
        except Exception as exc:
            reply = {"error": str(exc)[:500]}
        torch.cuda.empty_cache()
        print(json.dumps(reply), file=output, flush=True)


class LocalEditor:
    """One persistent model per desktop worker. No network listener or photo files."""
    def __init__(self, mode):
        env = os.environ.copy()
        if sys.platform == "win32":
            # Never inherit the main worker's Torch DLL search path.
            lib = ENV / "Lib" / "site-packages" / "torch" / "lib"
            paths = [entry for entry in env.get("PATH", "").split(os.pathsep)
                     if not entry.lower().rstrip("/\\").endswith("torch\\lib")]
            env["PATH"] = os.pathsep.join([str(lib), *paths])
        self.child = subprocess.Popen([str(PYTHON), "-u", str(Path(__file__).resolve()), mode],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True, encoding="ascii", env=env)
        atexit.register(self.close)
        if not self.receive().get("ready"):
            raise RuntimeError("Editor failed to start")

    def receive(self):
        line = self.child.stdout.readline()
        if not line:
            raise RuntimeError("Editor stopped. Check CUDA, GPU memory and model setup.")
        reply = json.loads(line)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply

    def __call__(self, cut, category):
        payload = {"image": encode(reference(cut)), "category": category}
        self.child.stdin.write(json.dumps(payload) + "\n")
        self.child.stdin.flush()
        return decode(self.receive()["image"])

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
            self.child.wait()


if __name__ == "__main__":
    serve(sys.argv[1])
