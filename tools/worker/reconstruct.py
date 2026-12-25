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
VISION = "Qwen/Qwen3-VL-2B-Instruct"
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


def load_reader(install):
    import torch
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    processor = AutoProcessor.from_pretrained(VISION, local_files_only=not install)
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        VISION, dtype=torch.bfloat16, local_files_only=not install).eval()

    def describe(job):
        schema = job["schema"]
        choices = {k: v[1] for k, v in schema["types"].items()}
        prompt = (
            "Classify the isolated garment in the first photo. A second photo, if present, "
            "is context only for proportions and visible body landmarks. Ignore hangers and clips. "
            "A skirt ends at a waistband. A dress requires an actual bodice above the waist. "
            "Do not interpret a curved waistband or hanger straps as a neckline. "
            "Estimate the hem from the waistband or shoulder to the lower edge, ignoring sleeves. "
            "Mini ends above the knee, knee at the knee, midi below knee to lower calf, maxi near the ankle. "
            "Use the wearer's knees and ankles if visible. Do not invent a physical measurement. "
            "First report the visible upper_edge as waistband, bodice, other or unknown. "
            "Return JSON only with upper_edge, garment_type, garment_length, pattern and confident (boolean). "
            "Choose type and its allowed length from " + json.dumps(choices) +
            ". Patterns: " + json.dumps(schema["patterns"]) +
            ". Use an empty string for unknown fields. "
            "Set confident false if the type is ambiguous or incomplete."
        )
        images = [decode(job[k]) for k in ("image", "context") if k in job]
        for image in images:
            image.thumbnail((640, 640))
        content = [{"type": "image", "image": im} for im in images] + [{"type": "text", "text": prompt}]
        text = processor.apply_chat_template([{"role": "user", "content": content}],
                                             tokenize=False, add_generation_prompt=True)
        inputs = processor(text=[text], images=images, return_tensors="pt")
        # Never leave Qwen resident on the GPU during a diffusion pass.
        device = "cuda" if torch.cuda.mem_get_info()[0] > 6 * 1024**3 else "cpu"
        try:
            model.to(device)
            with torch.inference_mode():
                out = model.generate(**inputs.to(device), max_new_tokens=128, do_sample=False)
            raw = processor.decode(out[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
            return json.loads(raw[raw.index("{"):raw.rindex("}")+1])
        finally:
            model.cpu()
    return describe


def edit(pipe, image, category, generator, details=None, retry=False):
    details = details or {}
    kind = details.get("garment_type") or category
    hem = details.get("garment_length") or "original length"
    pose = POSES[category]
    if kind == "skirt":
        pose = ("A skirt only. A single level waistband is the uppermost edge, one continuous hem below. "
                "Keep the exact waistband-to-hem length relative to waistband width. "
                "Let the fabric open naturally without shortening the skirt or exaggerating the flare. "
                "No bodice, shoulders, neckline, straps, sleeves, trouser legs or dress.")
    constraints = f"Exact type: {kind}. Keep the {hem} hem length. "
    if details.get("pattern"):
        constraints += f"Preserve this pattern: {details['pattern']}. "
    if details.get("length_cm"):
        constraints += f"The original garment length is {details['length_cm']} cm. "
    if retry:
        constraints += ("The previous edit changed the garment. Strictly copy the reference outline, "
                        "relative width, length and print. Make minimal corrections only. ")

    prompt = (
        "Reconstruct this exact garment as one complete front-facing e-commerce flat lay. "
        "Remove the wearer, mannequin, hanger and other objects. Unfold the garment, "
        "restore hidden fabric by continuing the visible construction, straighten the silhouette. "
        + constraints + pose +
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
    from diffusers import Flux2KleinPipeline, __version__ as diffusers_version
    from packaging.version import Version
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("Reconstruction requires a CUDA GPU with bfloat16 support.")
    # Diffusers prior to 0.40 ignores dtype and would load the weights in float32.
    precision_key = "dtype" if Version(diffusers_version).release >= (0, 40) else "torch_dtype"
    pipe = Flux2KleinPipeline.from_pretrained(
        MODEL, local_files_only=mode != "install", **{precision_key: torch.bfloat16}
    )
    if mode == "install":
        del pipe
        load_reader(True)
        return
    reader = load_reader(False) if (ENV / "vision-ready").exists() else None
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
            if "schema" in job:
                if reader is None:
                    raise RuntimeError("Run setup.bat all to install Qwen3-VL")
                reply = {"details": reader(job)}
            else:
                gen = torch.Generator(device="cpu")
                gen.seed()
                result = edit(pipe, decode(job["image"]), job["category"], gen, job.get("details"), job.get("retry"))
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

    def request(self, payload):
        self.child.stdin.write(json.dumps(payload) + "\n")
        self.child.stdin.flush()
        return self.receive()

    def describe(self, cut, schema, context=None):
        payload = {"image": encode(reference(cut)), "schema": schema}
        if context is not None:
            payload["context"] = encode(ImageOps.contain(context, (768, 768)))
        return self.request(payload)["details"]

    def __call__(self, cut, category, details=None, retry=False):
        payload = {"image": encode(reference(cut)), "category": category, "details": details, "retry": retry}
        return decode(self.request(payload)["image"])

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
            self.child.wait()


if __name__ == "__main__":
    serve(sys.argv[1])
