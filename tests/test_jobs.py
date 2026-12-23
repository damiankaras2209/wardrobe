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
    result = Image.new("RGBA", (50, 60))
    result.paste("red", (10, 10, 40, 50))
    result.save(out, "PNG")
    assert call(base, "POST", job["complete_url"], fields={}, photo=None)[0] == 400
    s, _ = call(base, "POST", job["complete_url"], fields={"x": "1"}, photo=b"x")
    assert s == 400  # field must be called "result"

    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="result"; filename="r.png"\r\n'
            "Content-Type: image/png\r\n\r\n").encode() + out.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + job["complete_url"], data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert urllib.request.urlopen(req).status == 200

    after = call(base, "GET", f"/api/profiles/{item['profile_id']}/items")[1][0]
    assert after["cutout_status"] == "done" and after["cutout_url"].endswith("_cut.png")
    status, data = call(base, "GET", after["cutout_url"])
    assert status == 200 and Image.open(io.BytesIO(data)).mode == "RGBA"
    assert call(base, "POST", job["fail_url"], {"error": "late"})[0] == 404  # done jobs cannot fail
    assert call(base, "POST", "/api/worker/claim")[0] == 204


def test_failure_then_reprocess(base):
    drain(base)
    item = new_item(base, "Fails")
    job = call(base, "POST", "/api/worker/claim")[1]
    assert call(base, "POST", job["fail_url"], {"error": "nothing found"})[0] == 200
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
        next_job = call(base, "POST", "/api/worker/claim")[1]
        assert next_job["id"] == first["id"]
        call(base, "POST", next_job["fail_url"], {"error": "cleanup"})
    finally:
        m.STALE_SECONDS = old


def test_deleting_item_drops_its_job(base):
    drain(base)
    item = new_item(base, "Deleted")
    call(base, "DELETE", f"/api/items/{item['id']}")
    assert call(base, "POST", "/api/worker/claim")[0] == 204


def test_claim_rejects_unknown_kind(base):
    assert call(base, "POST", "/api/worker/claim?kinds=bitcoin")[0] == 400


def test_edits_invalidate_old_selection_and_reject_bad_masks(base):
    drain(base)
    item = new_item(base, "Selection")
    path = f"/api/items/{item['id']}"
    old = call(base, "POST", "/api/worker/claim")[1]
    assert call(base, "PATCH", path, {"focus": [0.8, 0, 0.2, 1]})[0] == 400
    assert call(base, "PATCH", path, {"color": "white"})[1]["cutout_status"] == "running"
    area = [0.1, 0.2, 0.9, 0.8]
    updated = call(base, "PATCH", path, {"focus": area, "category": "bottom"})[1]
    assert updated["cutout_status"] == "pending" and updated["focus"] == area
    assert call(base, "POST", old["complete_url"], photo=png(), field="result")[0] == 404
    assert call(base, "POST", "/api/worker/claim")[0] == 204
    job = call(base, "POST", "/api/worker/claim?selection=1")[1]
    assert job["focus"] == area and job["category"] == "bottom"
    for mode in ("RGB", "RGBA"):
        assert call(base, "POST", job["complete_url"], photo=png(mode=mode), field="result")[0] == 400
    call(base, "POST", job["fail_url"], {"error": "empty"})
    assert call(base, "PATCH", path, {"focus": None})[1]["cutout_status"] == "pending"
    drain(base)


def test_late_worker_cannot_override_new_claim(base, monkeypatch):
    from app import main
    drain(base)
    new_item(base, "Expired")
    first = call(base, "POST", "/api/worker/claim")[1]
    monkeypatch.setattr(main, "STALE_SECONDS", -1)
    second = call(base, "POST", "/api/worker/claim")[1]
    assert first["id"] == second["id"]
    assert call(base, "POST", first["fail_url"], {"error": "late"})[0] == 404
    assert call(base, "POST", first["complete_url"], photo=png(), field="result")[0] == 409
    assert call(base, "POST", second["fail_url"], {"error": "current"})[0] == 200


def test_upgrade_enqueues_existing_worn_photos_once(tmp_path, monkeypatch):
    from app import db
    # Use a separate database so the running server's data directory stays untouched.
    monkeypatch.setattr(db, "data_dir", lambda: tmp_path)
    conn = db.connect()
    version = next(i for i, sql in enumerate(db.MIGRATIONS) if "ADD COLUMN focus" in sql)
    for migration in db.MIGRATIONS[:version]:
        conn.executescript(migration)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO profiles(name) VALUES ('Existing')")
    conn.execute("INSERT INTO items(profile_id, name, category, photo, thumb, shot) "
                 "VALUES (1, 'Jacket', 'outerwear', 'original.jpg', 'thumb.webp', 'worn')")
    conn.commit()
    conn.close()
    db.init()
    db.init()
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0] == 1
        assert conn.execute("SELECT photo FROM items").fetchone()[0] == "original.jpg"
    finally:
        conn.close()
