import io

from PIL import Image

from tests.helpers import call, drain, png


def make_world(base, name):
    """A profile with a person photo, a top, bottoms, shoes, a jacket and a dress."""
    pid = call(base, "POST", "/api/profiles", {"name": name})[1]["id"]
    ids = {}
    for n, cat in [("Tee", "top"), ("Jeans", "bottom"), ("Boots", "shoes"), ("Jacket", "outerwear"), ("Dress", "one-piece")]:
        ids[n] = call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": n, "category": cat}, photo=png())[1]["id"]
    person = call(base, "POST", f"/api/profiles/{pid}/people", fields={}, photo=png(400, 600))[1]
    return pid, ids, person


def outfit(base, pid, ids, *names):
    return call(base, "POST", f"/api/profiles/{pid}/outfits", {"name": "o", "item_ids": [ids[n] for n in names]})[1]


def result_png():
    buf = io.BytesIO()
    Image.new("RGB", (576, 864), (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def test_render_plan_and_skipped_items(base):
    drain(base)
    pid, ids, _ = make_world(base, "R plan")
    o = outfit(base, pid, ids, "Tee", "Jeans", "Boots", "Jacket")
    assert o["render_plan"] == {"can_render": True, "skipped": ["Boots", "Jacket"]}  # jacket only if there is no top
    assert o["render"] is None
    only_jacket = outfit(base, pid, ids, "Jacket", "Jeans")
    assert only_jacket["render_plan"]["skipped"] == []
    shoes_only = outfit(base, pid, ids, "Boots")
    assert shoes_only["render_plan"]["can_render"] is False
    dress = outfit(base, pid, ids, "Dress", "Tee", "Jeans")
    assert dress["render_plan"]["skipped"] == ["Tee", "Jeans"]


def test_full_render_cycle(base):
    drain(base)
    pid, ids, person = make_world(base, "R cycle")
    drain(base)  # the items above queued cutout jobs
    o = outfit(base, pid, ids, "Tee", "Jeans", "Boots")
    path = f"/api/outfits/{o['id']}/renders"

    assert call(base, "POST", path, {})[0] == 400  # no person photo chosen
    assert call(base, "POST", path, {"person_photo_id": 99999})[0] == 400
    s, r = call(base, "POST", path, {"person_photo_id": person["id"]})
    assert s == 201 and r["status"] == "pending" and r["result_url"] is None and r["stale"] is False
    s, again = call(base, "POST", path, {"person_photo_id": person["id"]})
    assert s == 200 and again["id"] == r["id"]  # asking twice does not queue twice
    assert call(base, "GET", "/api/status")[1]["pending"] == 1

    s, job = call(base, "POST", "/api/worker/claim?kinds=cutout,render")
    assert s == 200 and job["kind"] == "render" and job["id"] == r["id"]
    assert [x["category"] for x in job["steps"]] == ["tops", "bottoms"]  # boots are not rendered
    assert all(x["garment_photo_type"] == "flat-lay" for x in job["steps"])
    assert call(base, "GET", job["person_url"])[0] == 200 and call(base, "GET", job["steps"][0]["garment_url"])[0] == 200
    assert call(base, "POST", "/api/worker/claim?kinds=render")[0] == 204
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]["status"] == "running"

    assert call(base, "POST", job["complete_url"], fields={}, photo=b"junk", field="result")[0] == 400
    assert call(base, "POST", job["complete_url"], fields={}, photo=result_png(), field="result")[0] == 200
    shown = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]
    assert shown["status"] == "done" and shown["stale"] is False
    assert call(base, "GET", shown["result_url"])[0] == 200 and call(base, "GET", shown["thumb_url"])[0] == 200
    assert call(base, "POST", job["complete_url"], fields={}, photo=result_png(), field="result")[0] == 409

    # cached: same outfit and photo gives the finished render back; force makes a new one
    assert call(base, "POST", path, {"person_photo_id": person["id"]})[1]["id"] == r["id"]
    new = call(base, "POST", path, {"person_photo_id": person["id"], "force": True})[1]
    assert new["id"] != r["id"] and new["status"] == "pending"
    assert call(base, "GET", shown["result_url"])[0] == 404  # replaced render's files are gone


def test_changing_the_outfit_makes_the_render_stale(base):
    drain(base)
    pid, ids, person = make_world(base, "R stale")
    drain(base)
    o = outfit(base, pid, ids, "Tee", "Jeans")
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"]})
    assert call(base, "PATCH", f"/api/outfits/{o['id']}", {"item_ids": [ids["Tee"], ids["Jeans"], ids["Boots"]]})[1]["render"]["stale"] is False  # shoes are not rendered
    changed = call(base, "PATCH", f"/api/outfits/{o['id']}", {"item_ids": [ids["Jacket"], ids["Jeans"]]})[1]
    assert changed["render"]["stale"] is True


def test_failure_and_deleted_items(base):
    drain(base)
    pid, ids, person = make_world(base, "R fail")
    drain(base)
    o = outfit(base, pid, ids, "Tee", "Jeans")
    path = f"/api/outfits/{o['id']}/renders"
    call(base, "POST", path, {"person_photo_id": person["id"]})
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    assert call(base, "POST", job["fail_url"], {"error": "out of memory"})[0] == 200
    shown = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]
    assert shown["status"] == "failed" and shown["error"] == "out of memory"

    retry = call(base, "POST", path, {"person_photo_id": person["id"]})[1]  # a failed render is retried without force
    assert retry["status"] == "pending"
    call(base, "DELETE", f"/api/items/{ids['Tee']}")  # item vanishes before the worker gets to it
    assert call(base, "POST", "/api/worker/claim?kinds=render")[0] == 204
    after = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]
    assert after["render"]["status"] == "failed" and "deleted" in after["render"]["error"]


def test_render_cleanup_and_ownership(base):
    drain(base)
    pid, ids, person = make_world(base, "R clean")
    other_pid, _, other_person = make_world(base, "R other")
    drain(base)
    o = outfit(base, pid, ids, "Tee", "Jeans")
    path = f"/api/outfits/{o['id']}/renders"
    assert call(base, "POST", path, {"person_photo_id": other_person["id"]})[0] == 400  # someone else's photo
    call(base, "POST", path, {"person_photo_id": person["id"]})
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    call(base, "POST", job["complete_url"], fields={}, photo=result_png(), field="result")
    url = call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]["result_url"]
    assert call(base, "GET", url)[0] == 200
    call(base, "DELETE", f"/api/people/{person['id']}")  # removing the photo removes renders made from it
    assert call(base, "GET", url)[0] == 404
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"] is None
    assert call(base, "POST", "/api/outfits/9999/renders", {"person_photo_id": 1})[0] == 404


def test_worn_photos_use_original_for_tryon_and_queue_segmentation(base):
    drain(base)
    pid = call(base, "POST", "/api/profiles", {"name": "R worn"})[1]["id"]
    item = call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": "Worn tee", "category": "top", "shot": "worn"}, photo=png())[1]
    assert item["shot"] == "worn" and item["cutout_status"] == "pending"
    assert call(base, "POST", "/api/worker/claim?kinds=cutout")[0] == 204  # legacy workers cannot parse worn photos
    job = call(base, "POST", "/api/worker/claim?kinds=cutout&selection=1")[1]
    assert job["shot"] == "worn" and job["category"] == "top"
    call(base, "POST", job["fail_url"], {"error": "test"})
    person = call(base, "POST", f"/api/profiles/{pid}/people", fields={}, photo=png())[1]
    o = call(base, "POST", f"/api/profiles/{pid}/outfits", {"item_ids": [item["id"]]})[1]
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"]})
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    assert job["steps"][0]["garment_photo_type"] == "model" and job["steps"][0]["garment_url"] == item["photo_url"]
    assert call(base, "POST", f"/api/pid", {})[0] in (404, 405)
    bad = call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": "x", "category": "top", "shot": "flying"}, photo=png())
    assert bad[0] == 400


def test_masked_mode_is_a_separate_render_and_reaches_the_worker(base):
    drain(base)
    pid, ids, person = make_world(base, "R masked")
    drain(base)
    o = outfit(base, pid, ids, "Tee", "Jeans")
    path = f"/api/outfits/{o['id']}/renders"
    plain = call(base, "POST", path, {"person_photo_id": person["id"]})[1]
    assert plain["masked"] is False
    masked = call(base, "POST", path, {"person_photo_id": person["id"], "masked": True})[1]
    assert masked["id"] != plain["id"] and masked["masked"] is True  # not mistaken for the cached plain render
    assert call(base, "POST", path, {"person_photo_id": person["id"], "masked": True})[1]["id"] == masked["id"]
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    assert job["id"] == masked["id"] and job["masked"] is True
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]["stale"] is False


def test_shoes_and_accessories_never_reach_the_model(base):
    drain(base)
    pid = call(base, "POST", "/api/profiles", {"name": "R never"})[1]["id"]
    ids = {}
    for n, cat in [("Boots", "shoes"), ("Watch", "accessory"), ("Tee", "top")]:
        ids[n] = call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": n, "category": cat}, photo=png())[1]["id"]
    person = call(base, "POST", f"/api/profiles/{pid}/people", fields={}, photo=png())[1]
    drain(base)
    o = outfit(base, pid, ids, "Boots", "Watch", "Tee")
    call(base, "POST", f"/api/outfits/{o['id']}/renders", {"person_photo_id": person["id"]})
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    assert [s["item_id"] for s in job["steps"]] == [ids["Tee"]]
    only = outfit(base, pid, ids, "Boots", "Watch")
    assert call(base, "POST", f"/api/outfits/{only['id']}/renders", {"person_photo_id": person["id"]})[0] == 400


def test_selected_photo_uses_only_cutout_for_tryon(base):
    drain(base)
    pid, ids, person = make_world(base, "Focused")
    drain(base)
    path = f"/api/items/{ids['Tee']}"
    call(base, "PATCH", path, {"focus": [.2, .2, .8, .8], "shot": "worn"})
    o = outfit(base, pid, ids, "Tee")
    render = f"/api/outfits/{o['id']}/renders"
    body = {"person_photo_id": person["id"]}
    assert call(base, "POST", render, body)[0] == 400
    job = call(base, "POST", "/api/worker/claim?selection=1")[1]
    result = Image.new("RGBA", (60, 60))
    result.paste("red", (10, 10, 50, 50))
    buf = io.BytesIO()
    result.save(buf, "PNG")
    assert call(base, "POST", job["complete_url"], photo=buf.getvalue(), field="result")[0] == 200
    assert call(base, "POST", render, body)[0] == 201
    job = call(base, "POST", "/api/worker/claim?kinds=render")[1]
    assert job["steps"][0]["garment_url"].endswith("_cut.png")
    assert job["steps"][0]["garment_photo_type"] == "flat-lay"
    call(base, "POST", job["complete_url"], photo=result_png(), field="result")
    assert call(base, "PATCH", path, {"focus": None})[0] == 200
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["render"]["stale"]
    drain(base)
