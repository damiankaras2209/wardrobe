"""Try every garment on every person photo and time it.

Folders (next to this file):
  person/                 full-body photos of you (jpg/png/webp)
  garments/tops/          garment photos
  garments/bottoms/
  garments/one-pieces/
Results go to results/. Add --outfits to also render top + bottom together.
"""
import argparse
import itertools
import sys
import time
from pathlib import Path

import torch
from PIL import Image

HERE = Path(__file__).resolve().parent
EXT = {".jpg", ".jpeg", ".png", ".webp"}


def images(folder):
    return sorted(p for p in folder.glob("*") if p.suffix.lower() in EXT) if folder.exists() else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=30, help="diffusion steps (20 fast, 50 quality)")
    ap.add_argument("--flat-lay", action="store_true", help="garment photos are flat on a plain background (default: worn by a person)")
    ap.add_argument("--outfits", action="store_true", help="also render each top + bottom pair (top first, then bottom on that result)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    persons = images(HERE / "person")
    cats = {c: images(HERE / "garments" / c) for c in ("tops", "bottoms", "one-pieces")}
    if not persons or not any(cats.values()):
        sys.exit("Put at least one photo in person/ and one in garments/tops (or bottoms) first.")

    print("GPU:", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "NONE - running on CPU, will be very slow")
    from fashn_vton import TryOnPipeline

    t0 = time.time()
    pipe = TryOnPipeline(weights_dir=str(HERE / "weights"))
    print(f"Models loaded in {time.time() - t0:.1f}s")
    kind = "flat-lay" if a.flat_lay else "model"
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    times = []

    def tryon(person_img, garment_path, cat):
        g = Image.open(garment_path).convert("RGB")
        t = time.time()
        r = pipe(person_image=person_img, garment_image=g, category=cat,
                 garment_photo_type=kind, num_timesteps=a.steps, seed=a.seed).images[0]
        torch.cuda.synchronize() if torch.cuda.is_available() else None
        times.append(time.time() - t)
        return r

    for pp in persons:
        person = Image.open(pp).convert("RGB")
        for cat, files in cats.items():
            for g in files:
                name = f"{pp.stem}__{cat}__{g.stem}.png"
                try:
                    tryon(person, g, cat).save(out / name)
                    print(f"{name}: {times[-1]:.1f}s")
                except Exception as e:
                    print(f"{name}: FAILED ({e})")
        if a.outfits:
            for tp, bp in itertools.product(cats["tops"], cats["bottoms"]):
                name = f"{pp.stem}__outfit__{tp.stem}__{bp.stem}.png"
                try:
                    step1 = tryon(person, tp, "tops")
                    tryon(step1, bp, "bottoms").save(out / name)
                    print(f"{name}: {times[-1] + times[-2]:.1f}s")
                except Exception as e:
                    print(f"{name}: FAILED ({e})")

    if times:
        print(f"\n{len(times)} renders, average {sum(times) / len(times):.1f}s each (excluding model load)")
        print(f"Peak GPU memory: {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB" if torch.cuda.is_available() else "")
    print("Results in:", out)


if __name__ == "__main__":
    main()
