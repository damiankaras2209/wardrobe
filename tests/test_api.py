"""End-to-end tests: start the real server on a free port and talk to it over HTTP."""
import io
import json
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

import pytest
from PIL import Image


@pytest.fixture(scope="module")
def base():
    os.environ["WARDROBE_DATA"] = tempfile.mkdtemp()
    import uvicorn
    from app.main import app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)


def call(base, method, path, body=None, fields=None, photo=None):
    headers, data = {}, None
    if body is not None:
        data, headers = json.dumps(body).encode(), {"Content-Type": "application/json"}
    elif fields is not None or photo is not None:
        boundary = uuid.uuid4().hex
        parts = b""
        for k, v in (fields or {}).items():
            parts += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        if photo is not None:
            parts += (f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="x.bin"\r\n'
                      "Content-Type: application/octet-stream\r\n\r\n").encode() + photo + b"\r\n"
        data = parts + f"--{boundary}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw and r.headers["content-type"].startswith("application/json") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw else None)


def png(w=300, h=200, mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, (w, h), (200, 30, 30) if mode == "RGB" else (200, 30, 30, 0)).save(buf, "PNG")
    return buf.getvalue()


ITEM = {"name": "Blue shirt", "category": "top", "season": "summer", "color": "blue", "notes": "cotton"}


def test_frontend_and_health(base):
    assert call(base, "GET", "/api/health")[1] == {"ok": True}
    status, html = call(base, "GET", "/")
    assert status == 200 and b"<html" in html.lower()


def test_profiles_crud_and_validation(base):
    s, p = call(base, "POST", "/api/profiles", {"name": "Anna"})
    assert s == 201 and p["name"] == "Anna"
    assert call(base, "POST", "/api/profiles", {"name": "anna"})[0] == 409  # case-insensitive
    assert call(base, "POST", "/api/profiles", {"name": "  "})[0] == 400
    assert call(base, "PATCH", f"/api/profiles/{p['id']}", {"name": "Anna K"})[1]["name"] == "Anna K"
    assert call(base, "PATCH", "/api/profiles/9999", {"name": "x"})[0] == 404
    assert "Anna K" in [x["name"] for x in call(base, "GET", "/api/profiles")[1]]


def test_item_lifecycle_and_image_processing(base):
    pid = call(base, "POST", "/api/profiles", {"name": "Items"})[1]["id"]
    s, item = call(base, "POST", f"/api/profiles/{pid}/items", fields=ITEM, photo=png(3000, 2000, "RGBA"))
    assert s == 201, item
    assert item["thumb_url"].endswith(".webp") and item["cutout_url"] is None

    status, jpg = call(base, "GET", item["photo_url"])
    assert status == 200 and max(Image.open(io.BytesIO(jpg)).size) == 2000  # shrunk
    assert call(base, "GET", item["thumb_url"])[0] == 200

    s, upd = call(base, "PATCH", f"/api/items/{item['id']}", {"name": "Navy shirt", "season": "winter"})
    assert s == 200 and upd["name"] == "Navy shirt" and upd["color"] == "blue"

    call(base, "POST", f"/api/profiles/{pid}/items", fields={**ITEM, "name": "Jeans", "category": "bottom"}, photo=png())
    assert len(call(base, "GET", f"/api/profiles/{pid}/items")[1]) == 2
    assert [i["name"] for i in call(base, "GET", f"/api/profiles/{pid}/items?category=bottom")[1]] == ["Jeans"]

    assert call(base, "DELETE", f"/api/items/{item['id']}")[0] == 204
    assert call(base, "GET", item["photo_url"])[0] == 404  # file removed too
    assert call(base, "DELETE", f"/api/items/{item['id']}")[0] == 404


def test_rejects_bad_input(base):
    pid = call(base, "POST", "/api/profiles", {"name": "Bad"})[1]["id"]
    path = f"/api/profiles/{pid}/items"
    assert call(base, "POST", path, fields=ITEM, photo=b"not an image")[0] == 400
    assert call(base, "POST", path, fields=ITEM)[0] == 400  # no photo
    assert call(base, "POST", path, fields={**ITEM, "category": "hat"}, photo=png())[0] == 400
    assert call(base, "POST", path, fields={**ITEM, "name": ""}, photo=png())[0] == 400
    assert call(base, "POST", "/api/profiles/9999/items", fields=ITEM, photo=png())[0] == 404
    assert call(base, "GET", path)[1] == []  # nothing half-saved


def test_profiles_are_isolated_and_delete_cascades(base):
    a = call(base, "POST", "/api/profiles", {"name": "Iso A"})[1]["id"]
    b = call(base, "POST", "/api/profiles", {"name": "Iso B"})[1]["id"]
    item = call(base, "POST", f"/api/profiles/{a}/items", fields=ITEM, photo=png())[1]
    assert call(base, "GET", f"/api/profiles/{b}/items")[1] == []
    person = call(base, "POST", f"/api/profiles/{a}/people", fields={}, photo=png(400, 800))[1]
    assert len(call(base, "GET", f"/api/profiles/{a}/people")[1]) == 1
    assert call(base, "GET", person["photo_url"])[0] == 200

    assert call(base, "DELETE", f"/api/profiles/{a}")[0] == 204
    assert call(base, "GET", item["photo_url"])[0] == 404
    assert call(base, "GET", f"/api/profiles/{a}/items")[0] == 404
    assert call(base, "GET", f"/api/profiles/{b}/items")[0] == 200


def test_person_photo_delete(base):
    pid = call(base, "POST", "/api/profiles", {"name": "Photos"})[1]["id"]
    ph = call(base, "POST", f"/api/profiles/{pid}/people", fields={}, photo=png())[1]
    assert call(base, "DELETE", f"/api/people/{ph['id']}")[0] == 204
    assert call(base, "GET", ph["photo_url"])[0] == 404
