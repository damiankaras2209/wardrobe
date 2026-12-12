import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image

from tests.helpers import call, drain

spec = importlib.util.spec_from_file_location("worker", Path(__file__).parent.parent / "tools/worker/worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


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
    assert worker.run_once(client, worker.threshold_remover) is True
    assert worker.run_once(client, worker.threshold_remover) is False

    shown = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert shown["cutout_status"] == "done"
    status, png_bytes = call(base, "GET", shown["cutout_url"])
    cut = Image.open(io.BytesIO(png_bytes))
    assert cut.mode == "RGBA" and 100 <= cut.width < 130 and 100 <= cut.height < 130  # trimmed to the garment
    assert cut.getpixel((0, 0))[3] == 0 and cut.getpixel((cut.width // 2, cut.height // 2))[3] == 255


def test_worker_reports_failure(base):
    drain(base)
    pid, item = add_item(base, "Blank", photo(red_box=False))
    assert worker.run_once(worker.Client(base), worker.threshold_remover) is True
    shown = call(base, "GET", f"/api/profiles/{pid}/items")[1][0]
    assert shown["cutout_status"] == "failed" and "No clothing" in shown["cutout_error"]


def test_handler_crash_is_reported_not_fatal(base):
    drain(base)
    pid, item = add_item(base, "Crash", photo())

    def boom(client, job, remover):
        raise RuntimeError("model exploded")

    assert worker.run_once(worker.Client(base), None, {"cutout": boom}) is True
    assert call(base, "GET", f"/api/profiles/{pid}/items")[1][0]["cutout_error"] == "model exploded"


def test_unreachable_server_raises_oserror():
    with pytest.raises(OSError):
        worker.run_once(worker.Client("http://127.0.0.1:1"), None)
