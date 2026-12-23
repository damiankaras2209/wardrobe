import io
import math

from PIL import Image, ImageStat

from app.catalog import soften_creases
from tools.worker import worker
from .helpers import call
from .test_imports import queue, proposals


def test_smoothing_reduces_shading_preserving_mask_and_print():
    cut = Image.new("RGBA", (300, 360))
    for x in range(20, 280):
        shade = round(130 + 20 * math.sin(x * .25))
        cut.paste((shade,) * 3 + (255,), (x, 20, x + 1, 340))
    cut.paste("black", (100, 50, 180, 90))
    original = cut.tobytes()
    deviations = []
    for finish in ("original", "studio", "pressed"):
        result = soften_creases(cut, finish)
        assert result.getchannel("A").tobytes() == cut.getchannel("A").tobytes()
        assert result.getpixel((100, 70)) == (0, 0, 0, 255)
        deviations.append(ImageStat.Stat(result.crop((80, 170, 220, 270))).stddev[0])
    assert deviations[2] < deviations[1] < deviations[0]
    assert cut.tobytes() == original


def test_finish_survives_review_and_can_be_reversed_without_worker(base):
    root, path = queue(base, "Product shots")
    client = worker.Client(base)
    assert worker.run_once(client, worker.Engines(analyze=proposals))
    part = call(base, "GET", root + "/imports")[1][0]["parts"][0]
    assert part["finish"] == "original"

    def image_url(item, variant):
        _, _, pid, bucket, name = item["cutout_url"].split("/")
        return f"/catalog/{pid}/{bucket}/pressed/{variant}/{name}"

    product = image_url(part, "product")
    photo = Image.open(io.BytesIO(call(base, "GET", product)[1]))
    assert photo.size == (1200, 1500) and photo.getpixel((0, 0)) == (255, 255, 255)
    assert photo.getpixel((600, 750)) == (0, 0, 255)
    assert call(base, "GET", image_url(part, "unknown"))[0] == 404
    selected = dict(part, index=0, finish="pressed")
    assert call(base, "POST", path + "/approve", {"items": [selected]})[0] == 200
    assert call(base, "GET", product)[0] == 404
    item = call(base, "GET", root + "/items")[1][0]
    assert item["finish"] == "pressed"
    url = image_url(item, "transparent")
    export = Image.open(io.BytesIO(call(base, "GET", url)[1]))
    assert export.mode == "RGBA" and export.getpixel((0, 0))[3] == 0
    edit = "/api/items/" + str(item["id"])
    assert call(base, "PATCH", edit, {"finish": "invalid"})[0] == 400
    assert call(base, "PATCH", edit, {"finish": "original"})[0] == 200
    restored = call(base, "GET", root + "/items")[1][0]
    assert restored["finish"] == "original" and restored["cutout_url"] == item["cutout_url"]
    assert client.claim(["cutout"]) is None
    call(base, "DELETE", root)
    assert call(base, "GET", url)[0] == 404
