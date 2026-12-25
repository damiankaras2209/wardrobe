import io
from types import SimpleNamespace

import pytest
from PIL import Image

from tools.worker import reconstruct, worker
from .helpers import call, drain
from .test_imports import queue, proposals
from .test_worker import add_item, photo


def fake_edit(cut, category):
    assert cut.mode == "RGBA" and category in reconstruct.POSES
    result = Image.new("RGB", (240, 240), "white")
    result.paste("blue", (60, 30, 180, 210))
    return result


def test_reference_and_edit_contract():
    cut = Image.new("RGBA", (90, 60), (255, 0, 0, 0))
    cut.paste("blue", (40, 10, 80, 50))
    ref = reconstruct.decode(reconstruct.encode(reconstruct.reference(cut)))
    assert ref.getpixel((0, 0)) == (255, 255, 255)
    assert ref.getpixel((512, 512)) == (0, 0, 255)

    def pipe(**kwargs):
        assert kwargs["image"] is ref
        assert "waistband" in kwargs["prompt"] and "Relight evenly" in kwargs["prompt"]
        assert kwargs["num_inference_steps"] == 4 and kwargs["guidance_scale"] == 1
        return SimpleNamespace(images=[ref])

    assert reconstruct.edit(pipe, ref, "bottom", None) is ref


def test_batch_with_one_failed_reconstruction(base):
    root, path = queue(base, "Reconstruction")
    client = worker.Client(base)

    def partial(cut, category):
        if category == "bottom":
            raise RuntimeError("out of memory")
        return fake_edit(cut, category)

    assert worker.run_once(client, worker.Engines(analyze=proposals, reconstruct=partial,
                                                  remove=worker.threshold_remover))
    top, bottom = call(base, "GET", root + "/imports")[1][0]["parts"]
    assert top["finish"] == "flatlay" and top["flatlay_url"] != top["cutout_url"]
    assert bottom["reconstruction_failed"] and not bottom["flatlay_url"]
    assert bottom["finish"] == "original" and bottom["cutout_url"]
    assert call(base, "POST", path + "/approve", {"items": [dict(bottom, index=1, finish="flatlay")]})[0] == 400
    assert call(base, "POST", path + "/approve", {"items": [dict(top, index=0, finish="original")]})[0] == 200
    assert call(base, "GET", top["flatlay_url"])[0] == 404
    saved = call(base, "GET", root + "/items")[1][0]
    assert saved["finish"] == "original" and saved["flatlay_url"]
    item = "/api/items/" + str(saved["id"])
    assert call(base, "PATCH", item, {"finish": "flatlay"})[1]["finish"] == "flatlay"
    assert client.claim(["cutout"]) is None
    assert call(base, "DELETE", item)[0] == 204
    assert call(base, "GET", saved["flatlay_url"])[0] == 404


def test_manual_reconstruction_and_new_selection(base):
    drain(base)
    pid, item = add_item(base, "Manual", photo())
    client = worker.Client(base)
    engines = worker.Engines(remove=worker.threshold_remover, reconstruct=fake_edit)
    assert worker.run_once(client, engines)
    saved = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert saved["finish"] == "flatlay"
    original = Image.open(io.BytesIO(client.download(saved["cutout_url"])))
    flat = Image.open(io.BytesIO(client.download(saved["flatlay_url"])))
    assert original.width == original.height and flat.height > flat.width
    assert flat.getpixel((0, 0))[3] == 0
    edit = "/api/items/" + str(saved["id"])
    changed = call(base, "PATCH", edit, {"category": "bottom"})[1]
    assert not changed["flatlay_url"] and changed["finish"] == "original"
    assert call(base, "GET", saved["flatlay_url"])[0] == 404
    call(base, "DELETE", edit)


def test_running_editor_renews_lease(base, monkeypatch):
    from app import main
    root, path = queue(base, "Slow edit")
    client = worker.Client(base)
    job = client.claim(["analyze"])
    now = job["lease"] + main.STALE_SECONDS + 1
    monkeypatch.setattr(main, "time", SimpleNamespace(time=lambda: now))
    client.heartbeat(["analyze"], job)
    assert client.claim(["analyze"]) is None
    now += main.STALE_SECONDS + 1
    assert client.claim(["analyze"])["lease"] != job["lease"]
    call(base, "DELETE", root)


def test_reject_person_and_skip_shoes():
    import numpy as np
    # Channel 11 is the face class.
    logits = np.zeros((18, 8, 8))
    logits[11] = 1
    engines = worker.Engines(reconstruct=fake_edit, segment=lambda image: logits,
                             remove=worker.threshold_remover)
    files = {}
    cut = Image.new("RGBA", (90, 90), "blue")
    worker.add_flatlay(engines, {"id": 1}, cut, "shoes", files, "shoes")
    worker.add_flatlay(engines, {"id": 1}, cut, "top", files, "top")
    assert files == {"top_failed": b"1"}


@pytest.mark.parametrize("version, keyword", [("0.39.0", "torch_dtype"), ("0.40.0", "dtype")])
def test_persistent_local_editor_protocol(tmp_path, monkeypatch, version, keyword):
    import os
    import sys
    # Exercise the actual subprocess, pipes and full-sized PNG transport without downloading weights.
    (tmp_path / "torch.py").write_text("""
from types import SimpleNamespace
cuda = SimpleNamespace(is_available=lambda: True, is_bf16_supported=lambda: True, empty_cache=lambda: None)
bfloat16 = "bf16"
def Generator(device):
    return SimpleNamespace(seed=lambda: None)
""")
    (tmp_path / "diffusers.py").write_text(f"""
__version__ = "{version}"
from types import SimpleNamespace
class Flux2KleinPipeline:
    vae = None
    @classmethod
    def from_pretrained(cls, name, *, {keyword}, local_files_only):
        assert {keyword} == "bf16"
        assert local_files_only and name.endswith('klein-4B')
        return cls()
    def enable_sequential_cpu_offload(self):
        print('diagnostic')
    def __call__(self, image, **kwargs):
        return SimpleNamespace(images=[image])
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.setattr(reconstruct, "PYTHON", sys.executable)
    editor = reconstruct.LocalEditor("low")
    try:
        for color in ("blue", "red"):
            cut = Image.new("RGBA", (120, 80), color)
            assert editor(cut, "top").getpixel((512, 512)) == cut.getpixel((1, 1))[:3]
    finally:
        editor.close()
