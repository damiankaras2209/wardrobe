import io
import json
import urllib.error
import urllib.request
import uuid

from PIL import Image


def call(base, method, path, body=None, fields=None, photo=None, field="photo"):
    headers, data = {}, None
    if body is not None:
        data, headers = json.dumps(body).encode(), {"Content-Type": "application/json"}
    elif fields is not None or photo is not None:
        boundary = uuid.uuid4().hex
        parts = b""
        for k, v in (fields or {}).items():
            parts += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        if photo is not None:
            parts += (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="x.bin"\r\n'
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




def drain(base):
    """Fail every queued cutout and render job so a test starts with an empty queue."""
    while True:
        s, job = call(base, "POST", "/api/worker/claim?selection=1&kinds=cutout,render")
        if s == 204 or not isinstance(job, dict):
            return
        call(base, "POST", job["fail_url"], {"error": "drained by test"})
