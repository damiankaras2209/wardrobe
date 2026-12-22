import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image

from tests.helpers import call, drain

spec = importlib.util.spec_from_file_location("worker", Path(__file__).parent.parent / "tools/worker/worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
ENG = worker.Engines(remove=worker.threshold_remover)


def photo(red_box=True):
    img = Image.new("RGB", (400, 300), (250, 250, 250))
    if red_box:
        img.paste((200, 30, 30), (100, 100, 200, 200))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def add_item(base, name, data):
    pid = call(base, "POST", "/api/profiles", {"name": f"W {name}"})[1]["id"]
    fields = {"name": name, "category": "top"}
    item = call(base, "POST", f"/api/profiles/{pid}/items", fields=fields, photo=data)[1]
    return pid, item


def test_worker_cuts_out_and_uploads(base):
    drain(base)
    pid, item = add_item(base, "Red", photo())
    client = worker.Client(base)
    assert worker.run_once(client, ENG) is True
    assert worker.run_once(client, ENG) is False

    shown = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert shown["cutout_status"] == "done"
    status, png_bytes = call(base, "GET", shown["cutout_url"])
    cut = Image.open(io.BytesIO(png_bytes))
    assert cut.mode == "RGBA" and 100 <= cut.width < 130 and 100 <= cut.height < 130  # trimmed to the garment
    assert cut.getpixel((0, 0))[3] == 0 and cut.getpixel((cut.width // 2, cut.height // 2))[3] == 255


def test_worker_reports_failure(base):
    drain(base)
    pid, item = add_item(base, "Blank", photo(red_box=False))
    assert worker.run_once(worker.Client(base), ENG) is True
    shown = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert shown["cutout_status"] == "failed" and "No clothing" in shown["cutout_error"]


def test_handler_crash_is_reported_not_fatal(base):
    drain(base)
    pid, item = add_item(base, "Crash", photo())

    def boom(client, job, remover):
        raise RuntimeError("model exploded")

    assert worker.run_once(worker.Client(base), ENG, {"cutout": boom}) is True
    assert call(base, "GET", f"/api/profiles/{pid}/items")[1][0]["cutout_error"] == "model exploded"


def test_unreachable_server_raises_oserror():
    with pytest.raises(OSError):
        worker.run_once(worker.Client("http://127.0.0.1:1"), ENG)


def outfit_world(base, name):
    pid = call(base, "POST", "/api/profiles", {"name": name})[1]["id"]
    ids = [call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": n, "category": c}, photo=photo())[1]["id"]
           for n, c in [("Tee", "top"), ("Jeans", "bottom")]]
    person_img = Image.new("RGB", (400, 700), (230, 210, 190))
    buf = io.BytesIO(); person_img.save(buf, "PNG")
    person = call(base, "POST", f"/api/profiles/{pid}/people", fields={}, photo=buf.getvalue())[1]
    o = call(base, "POST", f"/api/profiles/{pid}/outfits", {"item_ids": ids})[1]
    return pid, o, person


def test_worker_renders_outfit_with_stand_in_model(base):
    drain(base)
    pid, o, person = outfit_world(base, "WR render")
    client = worker.Client(base)
    while worker.run_once(client, ENG):  # cutouts first
        pass
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"]})
    assert worker.run_once(client, ENG) is False  # this worker has no try-on model, so it leaves the render alone
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]["status"] == "pending"

    with_tryon = worker.Engines(remove=worker.threshold_remover, tryon=worker.fake_tryon)
    assert worker.run_once(client, with_tryon) is True
    render = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]
    assert render["status"] == "done"
    img = Image.open(io.BytesIO(call(base, "GET", render["result_url"])[1]))
    assert img.size == (400, 700)  # the person photo, dressed


def test_render_step_order_and_failure_reporting(base):
    drain(base)
    pid, o, person = outfit_world(base, "WR steps")
    client = worker.Client(base)
    while worker.run_once(client, ENG):
        pass
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"]})
    seen = []

    def spy(person_img, garment, category, photo_type, masked=False):
        seen.append((category, photo_type, person_img.size, garment.mode))
        if len(seen) == 2:
            raise RuntimeError("CUDA out of memory")
        return person_img

    worker.run_once(client, worker.Engines(remove=worker.threshold_remover, tryon=spy))
    assert [s[0] for s in seen] == ["tops", "bottoms"]  # top first, then bottoms on the result
    assert all(s[1] == "flat-lay" and s[3] == "RGB" for s in seen)  # cutouts are flattened on white
    shown = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]
    assert shown["status"] == "failed" and shown["error"] == "CUDA out of memory"


def test_worker_passes_masking_and_refuses_unsupported_categories(base):
    drain(base)
    pid, o, person = outfit_world(base, "WR masked")
    client = worker.Client(base)
    while worker.run_once(client, ENG):
        pass
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"], "masked": True})
    flags = []

    def spy(person_img, garment, category, photo_type, masked=False):
        flags.append(masked)
        return person_img

    worker.run_once(client, worker.Engines(remove=worker.threshold_remover, tryon=spy))
    assert flags == [True, True]

    boom = {"id": 1, "kind": "render", "person_url": "/x", "complete_url": "/x", "fail_url": "/x",
            "steps": [{"category": "shoes", "garment_url": "/x", "garment_photo_type": "flat-lay"}]}

    class Stub:
        def download(self, url):
            return photo()

        def complete(self, job, data):
            raise AssertionError("an unsupported category must not produce a result")

    import pytest
    with pytest.raises(ValueError, match="cannot dress 'shoes'"):
        worker.handle_render(Stub(), boom, worker.Engines(tryon=spy))
    assert flags == [True, True]  # the model was never called for the shoes


def test_worn_selection_uses_context_then_excludes_second_person(base):
    drain(base)
    pid, item = add_item(base, "Two people", photo())
    path = f"/api/items/{item['id']}"
    call(base, "PATCH", path, {"shot": "worn", "focus": [.5, 0, 1, 1], "category": "bottom"})

    def segment(img, category):
        assert img.size == (400, 300) and category == "bottom"
        mask = Image.new("L", img.size)
        mask.paste(255, (20, 40, 165, 250))
        mask.paste(255, (260, 100, 360, 250))
        mask.paste(255, (220, 100, 230, 120))
        return mask

    client = worker.Client(base)
    worker.run_once(client, worker.Engines(segment=segment))
    original = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert original["cutout_status"] == "done"
    cut = Image.open(io.BytesIO(client.download(original["cutout_url"])))
    assert cut.getchannel("A").histogram()[255] == 100 * 150
    pending = call(base, "POST", path + "/reprocess")[1]
    assert pending["cutout_url"] == original["cutout_url"] and pending["cutout_status"] == "pending"
    worker.run_once(client, worker.Engines(segment=lambda img, cat: Image.new("L", img.size)))
    failed = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert failed["cutout_status"] == "failed" and failed["cutout_url"] == original["cutout_url"]
    assert call(base, "PATCH", path, {"shot": "flat"})[1]["cutout_url"] is None
    assert call(base, "GET", original["cutout_url"])[0] == 404
    drain(base)


def test_pair_and_background_noise():
    mask = Image.new("L", (200, 200))
    mask.paste(255, (25, 30, 65, 110))
    mask.paste(255, (120, 35, 155, 110))
    mask.paste(255, (190, 160, 199, 180))
    rgb = Image.new("RGB", mask.size)
    assert worker.isolate(rgb, mask, "shoes").getchannel("A").histogram()[255] == 5825
    assert worker.isolate(rgb, mask, "top").getchannel("A").histogram()[255] == 3200


def test_local_decoder_error_is_reported(base):
    drain(base)
    pid, _ = add_item(base, "Decoder", photo())

    def bad_image(img):
        raise OSError("Decoder failed")

    assert worker.run_once(worker.Client(base), worker.Engines(remove=bad_image))
    row = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert row["cutout_status"] == "failed" and row["cutout_error"] == "Decoder failed"
