from types import SimpleNamespace
import pytest
from PIL import Image

from app.garments import SCHEMA
from tools.worker import reconstruct, worker
from .helpers import call
from .test_imports import queue, proposals


SKIRT = dict(garment_type="skirt", upper_edge="waistband", garment_length="midi",
             pattern="polka dots", confident=True)
DRESS = dict(SKIRT, garment_type="dress", upper_edge="bodice")


class Editor:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    def describe(self, cut, schema, context=None):
        return next(self.answers)

    def __call__(self, cut, category, details, retry):
        self.calls.append((category, details.copy(), retry))
        image = Image.new("RGB", (240, 240), "white")
        image.paste("blue", (30, 30, 210, 210))
        return image


def test_reject_dress_retry_skirt_and_correct_saved_item(base):
    root, path = queue(base, "Skirt review")
    client = worker.Client(base)
    editor = Editor(SKIRT, DRESS, SKIRT)
    engines = worker.Engines(analyze=lambda *args: proposals(*args)[:1],
                             remove=worker.threshold_remover, reconstruct=editor)
    assert worker.run_once(client, engines)
    part = call(base, "GET", root + "/imports")[1][0]["parts"][0]
    assert [r for _, _, r in editor.calls] == [False, True]
    assert part["category"] == "bottom" and part["name"] == "Blue midi skirt"
    assert part["flatlay_url"] and part["length_cm"] is None
    corrected = dict(part, index=0, garment_length="maxi", length_cm="96.5")
    assert call(base, "POST", path + "/approve", {"items": [corrected]})[0] == 200
    def saved():
        return call(base, "GET", root + "/items")[1][0]
    item = saved()
    assert item["length_cm"] == 96.5 and item["pattern"] == "polka dots"
    assert item["cutout_status"] == "pending" and not item["flatlay_url"]
    assert item["finish"] == "original" and item["cutout_url"]
    engines.reconstruct = Editor(dict(SKIRT, garment_length="maxi"))
    assert worker.run_once(client, engines)
    assert engines.reconstruct.calls[0][1]["length_cm"] == 96.5
    assert saved()["cutout_url"] == item["cutout_url"] and saved()["flatlay_url"]
    url = f"/api/items/{item['id']}"
    for bad in ({"garment_type": "dress"}, {"garment_length": "ankle"}, {"length_cm": "nan"}):
        assert call(base, "PATCH", url, bad)[0] == 400
    assert call(base, "PATCH", url, {"category": "one-piece", "garment_type": "dress",
                                     "garment_length": "knee", "length_cm": ""})[0] == 200
    job = client.claim(["cutout"])
    assert job["reference_url"] == item["cutout_url"] and job["garment_type"] == "dress"
    assert not job["length_cm"] and not saved()["flatlay_url"]
    call(base, "DELETE", root)


@pytest.mark.parametrize("wrong", [DRESS, dict(SKIRT, garment_length="mini"),
                                   dict(SKIRT, pattern="solid"), dict(SKIRT, upper_edge="bodice")])
def test_two_bad_edits_keep_original(wrong):
    editor = Editor(SKIRT, wrong, wrong)
    files = {}
    worker.add_flatlay(worker.Engines(reconstruct=editor, remove=worker.threshold_remover),
                       dict(id=1, garments=SCHEMA), Image.new("RGBA", (90, 90), "blue"),
                       "bottom", files, "flat0", dict(color="Blue"))
    assert len(editor.calls) == 2 and files == {"flat0_failed": b"1"}


def test_skirt_prompt_and_shape_checks():
    def pipe(**kwargs):
        prompt = kwargs["prompt"]
        assert "skirt only" in prompt and "midi" in prompt and "polka dots" in prompt
        assert "waistband" in prompt and "No bodice" in prompt and "Strictly copy" in prompt
        return SimpleNamespace(images=["ok"])
    assert reconstruct.edit(pipe, None, "bottom", None, SKIRT, True) == "ok"
    original = Image.new("RGBA", (60, 120), "navy")
    for image in [Image.new("RGBA", (60, 120), "red"), Image.new("RGBA", (60, 48), "navy")]:
        with pytest.raises(ValueError):
            worker.verify_flatlay(original, image, dict(SKIRT, category="bottom"), SKIRT, False)


def test_existing_item_gets_missing_details_without_losing_measurement(base):
    from .test_worker import photo
    from .helpers import drain
    drain(base)
    client = worker.Client(base)
    pid = call(base, "POST", "/api/profiles", {"name": "Older garment"})[1]["id"]
    root = f"/api/profiles/{pid}"
    call(base, "POST", root + "/items", fields={"name":"Polka", "category":"bottom", "length_cm":"76"}, photo=photo())
    worker.run_once(client, worker.Engines(remove=worker.threshold_remover))
    old = call(base, "GET", root + "/items")[1][0]
    call(base, "POST", f"/api/items/{old['id']}/reprocess?flatlay=1")
    worker.run_once(client, worker.Engines(remove=worker.threshold_remover, reconstruct=Editor(SKIRT, DRESS, DRESS)))
    saved = call(base, "GET", root + "/items")[1][0]
    assert saved["cutout_url"] == old["cutout_url"] and saved["reconstruction_failed"]
    assert saved["garment_length"] == "midi" and saved["length_cm"] == 76
    call(base, "DELETE", root)
