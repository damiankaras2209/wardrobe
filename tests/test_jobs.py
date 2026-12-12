import io
import urllib.request
import uuid

from PIL import Image

from tests.helpers import call, drain, png


def new_item(base, name="Job item"):
    pid = call(base, "POST", "/api/profiles", {"name": f"P {name} {id(name)}"})[1]["id"]
    fields = {"name": name, "category": "top", "season": "all"}
    return call(base, "POST", f"/api/profiles/{pid}/items", fields=fields, photo=png())[1]


def test_new_item_is_queued_and_worker_can_complete_it(base):
    drain(base)
    item = new_item(base)
    assert item["cutout_status"] == "pending" and item["cutout_url"] is None
    assert call(base, "GET", "/api/status")[1]["pending"] == 1

    s, job = call(base, "POST", "/api/worker/claim?kinds=cutout")
    assert s == 200 and job["item_id"] == item["id"] and job["photo_url"] == item["photo_url"]
    assert call(base, "POST", "/api/worker/claim")[0] == 204  # nothing else to hand out
    status = call(base, "GET", "/api/status")[1]
    assert status["worker_online"] and status["running"] == 1
    assert call(base, "GET", f"/api/profiles/{item['profile_id']}/items")[1][0]["cutout_status"] == "running"

    out = io.BytesIO()
    Image.new("RGBA", (50, 60), (0, 0, 0, 0)).save(out, "PNG")
    assert call(base, "POST", f"/api/worker/jobs/{job['id']}/complete", fields={}, photo=None)[0] == 400
    s, _ = call(base, "POST", f"/api/worker/jobs/{job['id']}/complete", fields={"x": "1"}, photo=b"x")
    assert s == 400  # field must be called "result"

    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="result"; filename="r.png"\r\n'
            "Content-Type: image/png\r\n\r\n").encode() + out.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + f"/api/worker/jobs/{job['id']}/complete", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert urllib.request.urlopen(req).status == 200

    after = call(base, "GET", f"/api/profiles/{item['profile_id']}/items")[1][0]
    assert after["cutout_status"] == "done" and after["cutout_url"].endswith("_cut.png")
    status, data = call(base, "GET", after["cutout_url"])
    assert status == 200 and Image.open(io.BytesIO(data)).mode == "RGBA"
    assert call(base, "POST", f"/api/worker/jobs/{job['id']}/fail", {"error": "late"})[0] == 404  # done jobs cannot fail
    assert call(base, "POST", "/api/worker/claim")[0] == 204


def test_failure_then_reprocess(base):
    drain(base)
    item = new_item(base, "Fails")
    job = call(base, "POST", "/api/worker/claim")[1]
    assert call(base, "POST", f"/api/worker/jobs/{job['id']}/fail", {"error": "nothing found"})[0] == 200
    shown = call(base, "GET", f"/api/profiles/{item['profile_id']}/items")[1][0]
    assert shown["cutout_status"] == "failed" and shown["cutout_error"] == "nothing found"

    again = call(base, "POST", f"/api/items/{item['id']}/reprocess")[1]
    assert again["cutout_status"] == "pending"
    call(base, "POST", f"/api/items/{item['id']}/reprocess")  # asking twice must not queue twice
    assert call(base, "GET", "/api/status")[1]["pending"] == 1
    assert call(base, "POST", "/api/items/9999/reprocess")[0] == 404


def test_abandoned_job_is_handed_out_again(base):
    import app.main as m
    drain(base)
    new_item(base, "Stale")
    first = call(base, "POST", "/api/worker/claim")[1]
    assert call(base, "POST", "/api/worker/claim")[0] == 204
    old, m.STALE_SECONDS = m.STALE_SECONDS, -1
    try:
        assert call(base, "POST", "/api/worker/claim")[1]["id"] == first["id"]
    finally:
        m.STALE_SECONDS = old


def test_deleting_item_drops_its_job(base):
    drain(base)
    item = new_item(base, "Deleted")
    call(base, "DELETE", f"/api/items/{item['id']}")
    assert call(base, "POST", "/api/worker/claim")[0] == 204


def test_claim_rejects_unknown_kind(base):
    assert call(base, "POST", "/api/worker/claim?kinds=bitcoin")[0] == 400
