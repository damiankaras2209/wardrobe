"""Wardrobe backend: profiles, clothing items and photos of people. JSON API under /api."""
import json
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import db
from .images import save_cutout, save_upload

MAX_UPLOAD = 25 * 1024 * 1024
STATIC = Path(__file__).parent / "static"
STALE_SECONDS = 600  # a job claimed this long ago is assumed abandoned and handed out again
ONLINE_SECONDS = 30  # worker counts as online if it asked for work this recently
KINDS = {"cutout", "render"}
WORKER_SEEN = {"t": 0.0, "selection": 0.0, "render": 0.0}
ITEM_SELECT = """SELECT items.*,
  (SELECT status FROM jobs j WHERE j.item_id = items.id AND j.kind = 'cutout' ORDER BY j.id DESC LIMIT 1) AS cutout_status,
  (SELECT error FROM jobs j WHERE j.item_id = items.id AND j.kind = 'cutout' ORDER BY j.id DESC LIMIT 1) AS cutout_error
  FROM items"""


def err(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


async def read_json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Body must be JSON.")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be a JSON object.")
    return body


def clean(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def url(profile_id: int, kind: str, name: str | None) -> str | None:
    return f"/files/{profile_id}/{kind}/{name}" if name else None


def item_out(r) -> dict:
    return {
        "id": r["id"], "profile_id": r["profile_id"], "name": r["name"], "category": r["category"],
        "color": r["color"], "season": r["season"], "notes": r["notes"], "shot": r["shot"],
        "photo_url": url(r["profile_id"], "items", r["photo"]),
        "thumb_url": url(r["profile_id"], "items", r["thumb"]),
        "cutout_url": url(r["profile_id"], "items", r["cutout"]),
        "focus": json.loads(r["focus"]) if r["focus"] else None,
        "cutout_status": r["cutout_status"] or ("done" if r["cutout"] else "none"),
        "cutout_error": r["cutout_error"] or "",
        "created_at": r["created_at"],
    }


def photo_out(r) -> dict:
    return {
        "id": r["id"], "profile_id": r["profile_id"], "created_at": r["created_at"],
        "photo_url": url(r["profile_id"], "people", r["photo"]),
        "thumb_url": url(r["profile_id"], "people", r["thumb"]),
    }


def require_profile(conn, pid: int):
    row = conn.execute("SELECT * FROM profiles WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise HTTPException(404, "Profile not found.")
    return row


async def read_upload(form, field: str = "photo") -> bytes:
    upload = form.get(field)
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(400, "A photo is required.")
    data = await upload.read()
    if not data:
        raise HTTPException(400, "A photo is required.")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Photo is larger than 25 MB.")
    return data


read_photo = read_upload


def remove_files(profile_id: int, kind: str, *names) -> None:
    for n in names:
        if n:
            (db.files_dir() / str(profile_id) / kind / n).unlink(missing_ok=True)


# ---------- meta / profiles ----------

async def health(request):
    return JSONResponse({"ok": True})


async def meta(request):
    return JSONResponse({"categories": db.CATEGORIES, "seasons": db.SEASONS, "shots": db.SHOTS})


async def list_profiles(request):
    conn = db.connect()
    try:
        rows = conn.execute("""
            SELECT p.id, p.name,
              (SELECT COUNT(*) FROM items i WHERE i.profile_id = p.id) AS item_count
            FROM profiles p ORDER BY p.name""").fetchall()
        return JSONResponse([dict(r) for r in rows])
    finally:
        conn.close()


async def create_profile(request):
    name = clean((await read_json(request)).get("name"), 60)
    if not name:
        return err("Name is required.")
    conn = db.connect()
    try:
        try:
            cur = conn.execute("INSERT INTO profiles(name) VALUES (?)", (name,))
        except Exception:
            return err("A profile with that name already exists.", 409)
        conn.commit()
        return JSONResponse({"id": cur.lastrowid, "name": name, "item_count": 0}, status_code=201)
    finally:
        conn.close()


async def update_profile(request):
    pid = int(request.path_params["pid"])
    name = clean((await read_json(request)).get("name"), 60)
    if not name:
        return err("Name is required.")
    conn = db.connect()
    try:
        require_profile(conn, pid)
        try:
            conn.execute("UPDATE profiles SET name = ? WHERE id = ?", (name, pid))
        except Exception:
            return err("A profile with that name already exists.", 409)
        conn.commit()
        return JSONResponse({"id": pid, "name": name})
    finally:
        conn.close()


async def delete_profile(request):
    pid = int(request.path_params["pid"])
    conn = db.connect()
    try:
        require_profile(conn, pid)
        conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
        conn.commit()
    finally:
        conn.close()
    shutil.rmtree(db.files_dir() / str(pid), ignore_errors=True)
    return Response(status_code=204)


# ---------- items ----------

def validated_fields(src: dict, partial: bool = False) -> dict:
    out = {}
    if not partial or "name" in src:
        out["name"] = clean(src.get("name"), 120)
        if not out["name"]:
            raise HTTPException(400, "Name is required.")
    if not partial or "category" in src:
        out["category"] = clean(src.get("category"), 20)
        if out["category"] not in db.CATEGORIES:
            raise HTTPException(400, "Category must be one of: " + ", ".join(db.CATEGORIES))
    if not partial or "season" in src:
        out["season"] = clean(src.get("season") or "all", 20)
        if out["season"] not in db.SEASONS:
            raise HTTPException(400, "Season must be one of: " + ", ".join(db.SEASONS))
    if not partial or "shot" in src:
        out["shot"] = clean(src.get("shot") or "flat", 10)
        if out["shot"] not in db.SHOTS:
            raise HTTPException(400, "Shot must be one of: " + ", ".join(db.SHOTS))
    if not partial or "focus" in src:
        box = src.get("focus")
        if isinstance(box, str):
            try:
                box = json.loads(box)
            except ValueError:
                raise HTTPException(400, "Invalid selection.")
        if box is not None and not (
            isinstance(box, list) and len(box) == 4
            and all(type(v) in (float, int) and 0 <= v <= 1 for v in box)
            and box[2] - box[0] >= .02 and box[3] - box[1] >= .02
        ):
            raise HTTPException(400, "Select a larger area around the garment.")
        out["focus"] = json.dumps(box) if box is not None else None
    if not partial or "color" in src:
        out["color"] = clean(src.get("color"), 40)
    if not partial or "notes" in src:
        out["notes"] = clean(src.get("notes"), 1000)
    return out


async def list_items(request):
    pid = int(request.path_params["pid"])
    category = request.query_params.get("category")
    conn = db.connect()
    try:
        require_profile(conn, pid)
        sql, args = ITEM_SELECT + " WHERE items.profile_id = ?", [pid]
        if category:
            sql, args = sql + " AND items.category = ?", args + [category]
        rows = conn.execute(sql + " ORDER BY items.created_at DESC, items.id DESC", args).fetchall()
        return JSONResponse([item_out(r) for r in rows])
    finally:
        conn.close()


async def create_item(request):
    pid = int(request.path_params["pid"])
    conn = db.connect()
    try:
        require_profile(conn, pid)
    finally:
        conn.close()
    async with request.form() as form:
        fields = validated_fields({k: form.get(k) for k in ("name", "category", "season", "color", "notes", "shot", "focus")})
        data = await read_photo(form)
    try:
        photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(pid) / "items")
    except ValueError as e:
        return err(str(e))
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO items(profile_id, name, category, color, season, notes, shot, focus, photo, thumb) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, fields["name"], fields["category"], fields["color"], fields["season"], fields["notes"], fields["shot"], fields["focus"], photo, thumb))
        conn.execute("INSERT INTO jobs(kind, item_id) VALUES ('cutout', ?)", (cur.lastrowid,))
        conn.commit()
        row = get_item(conn, cur.lastrowid)
        return JSONResponse(item_out(row), status_code=201)
    finally:
        conn.close()


def get_item(conn, iid: int):
    row = conn.execute(ITEM_SELECT + " WHERE items.id = ?", (iid,)).fetchone()
    if row is None:
        raise HTTPException(404, "Item not found.")
    return row


def invalidate_renders(conn, iid):
    """Keep the saved render but stop serving it as current when its source changes."""
    conn.execute(
        "UPDATE renders SET signature = '' WHERE status IN ('running','done') "
        "AND outfit_id IN (SELECT outfit_id FROM outfit_items WHERE item_id = ?) "
        "AND EXISTS (SELECT 1 FROM json_each(renders.steps) WHERE json_extract(value, '$.item_id') = ?)",
        (iid, iid))


async def update_item(request):
    iid = int(request.path_params["iid"])
    fields = validated_fields(await read_json(request), partial=True)
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = get_item(conn, iid)
        redo = any(k in fields and fields[k] != old[k] for k in ("category", "shot", "focus"))
        if redo:
            # Supersede any in-flight result for the previous selection.
            conn.execute("DELETE FROM jobs WHERE item_id = ? AND kind = 'cutout'", (iid,))
            conn.execute("INSERT INTO jobs(kind, item_id) VALUES ('cutout', ?)", (iid,))
            fields["cutout"] = None
            invalidate_renders(conn, iid)
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE items SET {sets} WHERE id = ?", [*fields.values(), iid])
            conn.commit()
        if redo:
            remove_files(old["profile_id"], "items", old["cutout"])
        return JSONResponse(item_out(get_item(conn, iid)))
    finally:
        conn.close()


async def delete_item(request):
    iid = int(request.path_params["iid"])
    conn = db.connect()
    try:
        row = get_item(conn, iid)
        conn.execute("DELETE FROM items WHERE id = ?", (iid,))
        conn.commit()
    finally:
        conn.close()
    remove_files(row["profile_id"], "items", row["photo"], row["thumb"], row["cutout"])
    return Response(status_code=204)


async def reprocess_item(request):
    """Queue background removal again (after a failure, or to redo a bad result)."""
    iid = int(request.path_params["iid"])
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        get_item(conn, iid)
        active = conn.execute(
            "SELECT 1 FROM jobs WHERE item_id = ? AND kind = 'cutout' AND status IN ('pending','running')", (iid,)
        ).fetchone()
        if not active:
            conn.execute("INSERT INTO jobs(kind, item_id) VALUES ('cutout', ?)", (iid,))
            conn.commit()
        return JSONResponse(item_out(get_item(conn, iid)))
    finally:
        conn.close()


# ---------- worker API (used by tools/worker on the desktop) ----------

async def status(request):
    conn = db.connect()
    try:
        counts = {}
        for table in ("jobs", "renders"):
            for r in conn.execute(f"SELECT status, COUNT(*) AS n FROM {table} GROUP BY status"):
                counts[r["status"]] = counts.get(r["status"], 0) + r["n"]
        selection = conn.execute(
            "SELECT count(*) FROM jobs j JOIN items i ON i.id = j.item_id "
            "WHERE j.status = 'pending' AND (i.shot = 'worn' OR i.focus IS NOT NULL)"
        ).fetchone()[0]
        renders = conn.execute("SELECT count(*) FROM renders WHERE status = 'pending'").fetchone()[0]
    finally:
        conn.close()
    now = time.time()
    return JSONResponse({"worker_online": now - WORKER_SEEN["t"] < ONLINE_SECONDS,
                         "needs_selection_worker": bool(selection and now - WORKER_SEEN["selection"] >= ONLINE_SECONDS),
                         "needs_render_worker": bool(renders and now - WORKER_SEEN["render"] >= ONLINE_SECONDS),
                         "pending": counts.get("pending", 0), "running": counts.get("running", 0)})


def fail_render_row(conn, rid: int, message: str) -> None:
    conn.execute("UPDATE renders SET status = 'failed', error = ? WHERE id = ?", (message, rid))


def render_job(conn, r):
    """Build what the worker needs for a render, or mark it failed and return None."""
    out_steps = []
    for step in json.loads(r["steps"]):
        it = conn.execute("SELECT * FROM items WHERE id = ?", (step["item_id"],)).fetchone()
        if it is None:
            fail_render_row(conn, r["id"], "An item of this outfit was deleted. Render again.")
            return None
        if it["focus"] and not it["cutout"]:
            fail_render_row(conn, r["id"], "Finish the selected cutout before rendering.")
            return None
        use_cutout = (it["shot"] == "flat" or it["focus"]) and it["cutout"]
        out_steps.append({
            "item_id": it["id"], "category": step["category"],
            "garment_url": url(it["profile_id"], "items", it["cutout"] if use_cutout else it["photo"]),
            "garment_photo_type": "flat-lay" if use_cutout or it["shot"] == "flat" else "model",
        })
    person = conn.execute("SELECT * FROM person_photos WHERE id = ?", (r["person_photo_id"],)).fetchone()
    return {
        "id": r["id"], "kind": "render", "steps": out_steps, "masked": bool(r["masked"]),
        "person_url": url(person["profile_id"], "people", person["photo"]),
        "complete_url": f"/api/worker/renders/{r['id']}/complete",
        "fail_url": f"/api/worker/renders/{r['id']}/fail",
    }


async def claim_job(request):
    kinds = [k for k in request.query_params.get("kinds", "cutout").split(",") if k in KINDS]
    if not kinds:
        return err("No supported job kinds requested.")
    selection = request.query_params.get("selection") == "1"
    WORKER_SEEN["t"] = time.time()
    if selection and "cutout" in kinds:
        WORKER_SEEN["selection"] = time.time()
    if "render" in kinds:
        WORKER_SEEN["render"] = time.time()
    stale = time.time() - STALE_SECONDS
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")  # two workers must never get the same job
        if "cutout" in kinds:  # quick jobs first
            job = conn.execute(
                "SELECT * FROM jobs WHERE kind = 'cutout' AND (status = 'pending' OR (status = 'running' AND claimed_at < ?))"
                " AND (? OR item_id IN (SELECT id FROM items WHERE shot = 'flat' AND focus IS NULL))"
                " ORDER BY id LIMIT 1", (stale, selection)).fetchone()
            if job is not None:
                lease = time.time()
                conn.execute("UPDATE jobs SET status = 'running', claimed_at = ? WHERE id = ?", (lease, job["id"]))
                suffix = f"?lease={lease}"
                item = conn.execute("SELECT * FROM items WHERE id = ?", (job["item_id"],)).fetchone()
                conn.commit()
                return JSONResponse({
                    "id": job["id"], "kind": job["kind"], "item_id": item["id"],
                    "shot": item["shot"], "category": item["category"],
                    "focus": json.loads(item["focus"]) if item["focus"] else None,
                    "photo_url": url(item["profile_id"], "items", item["photo"]),
                    "complete_url": f"/api/worker/jobs/{job['id']}/complete" + suffix,
                    "fail_url": f"/api/worker/jobs/{job['id']}/fail" + suffix,
                })
        if "render" in kinds:
            while True:
                r = conn.execute(
                    "SELECT * FROM renders WHERE status = 'pending' OR (status = 'running' AND claimed_at < ?)"
                    " ORDER BY id LIMIT 1", (stale,)).fetchone()
                if r is None:
                    break
                payload = render_job(conn, r)
                if payload is None:
                    continue
                conn.execute("UPDATE renders SET status = 'running', claimed_at = ? WHERE id = ?", (time.time(), r["id"]))
                conn.commit()
                return JSONResponse(payload)
        conn.commit()  # keeps any renders marked failed above
        return Response(status_code=204)
    finally:
        conn.close()


def current_claim(request, job):
    return job["status"] == "running" and request.query_params.get("lease") == str(job["claimed_at"])


async def complete_job(request):
    jid = int(request.path_params["jid"])
    async with request.form() as form:
        data = await read_upload(form, "result")
    conn = db.connect()
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if job is None:
            raise HTTPException(404, "Job not found (the item may have been deleted).")
        if not current_claim(request, job):
            raise HTTPException(409, "This job is no longer assigned to this worker.")
        item = get_item(conn, job["item_id"])
        try:
            name = await run_in_threadpool(save_cutout, data, db.files_dir() / str(item["profile_id"]) / "items")
        except ValueError as e:
            return err(str(e))
        changed = conn.execute(
            "UPDATE jobs SET status = 'done', error = '' WHERE id = ? AND status = 'running' AND claimed_at = ?",
            (jid, job["claimed_at"])).rowcount
        if changed:
            conn.execute("UPDATE items SET cutout = ? WHERE id = ?", (name, item["id"]))
            if item["shot"] == "flat" or item["focus"]:
                invalidate_renders(conn, item["id"])
        conn.commit()
    finally:
        conn.close()
    if not changed:
        remove_files(item["profile_id"], "items", name)
        raise HTTPException(409, "This selection changed during processing.")
    else:
        remove_files(item["profile_id"], "items", item["cutout"])  # the replaced one, if any
    return JSONResponse({"ok": True})


async def complete_render(request):
    rid = int(request.path_params["rid"])
    async with request.form() as form:
        data = await read_upload(form, "result")
    conn = db.connect()
    try:
        r = conn.execute("SELECT r.*, o.profile_id FROM renders r JOIN outfits o ON o.id = r.outfit_id WHERE r.id = ?", (rid,)).fetchone()
        if r is None:
            raise HTTPException(404, "Render not found (the outfit may have been changed or deleted).")
        if r["status"] == "done":
            raise HTTPException(409, "Render is already done.")
        try:
            photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(r["profile_id"]) / "renders")
        except ValueError as e:
            return err(str(e))
        changed = conn.execute("UPDATE renders SET status = 'done', result = ?, thumb = ?, error = '' WHERE id = ?",
                               (photo, thumb, rid)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not changed:
        remove_files(r["profile_id"], "renders", photo, thumb)
    return JSONResponse({"ok": True})


async def fail_render(request):
    rid = int(request.path_params["rid"])
    message = clean((await read_json(request)).get("error"), 300) or "Unknown error"
    conn = db.connect()
    try:
        done = conn.execute("UPDATE renders SET status = 'failed', error = ? WHERE id = ? AND status != 'done'", (message, rid)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not done:
        raise HTTPException(404, "Render not found.")
    return JSONResponse({"ok": True})


async def fail_job(request):
    jid = int(request.path_params["jid"])
    message = clean((await read_json(request)).get("error"), 300) or "Unknown error"
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if not job or not current_claim(request, job):
            raise HTTPException(404, "Job not found or reassigned.")
        done = conn.execute("UPDATE jobs SET status = 'failed', error = ? WHERE id = ?", (message, jid)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not done:
        raise HTTPException(404, "Job not found.")
    return JSONResponse({"ok": True})


# ---------- outfits ----------

MAX_OUTFIT_ITEMS = 20


def plan_render(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """Which items the try-on model can show: a dress, or a top (or jacket) plus bottoms. Returns (steps, skipped)."""
    first = lambda cat: next((i for i in items if i["category"] == cat), None)
    if first("one-piece"):
        chosen = [("one-pieces", first("one-piece"))]
    else:
        upper = first("top") or first("outerwear")
        chosen = ([("tops", upper)] if upper else []) + ([("bottoms", first("bottom"))] if first("bottom") else [])
    steps = [{"item_id": i["id"], "category": c} for c, i in chosen]
    used = {s["item_id"] for s in steps}
    return steps, [i for i in items if i["id"] not in used]


# FASHN VTON only knows tops, bottoms and one-pieces. Shoes and accessories are never sent to it:
# the UI shows them beside the render instead.
ALONGSIDE = ("shoes", "accessory")


def render_signature(person_photo_id: int, steps: list[dict], masked: bool = False) -> str:
    return f"{person_photo_id}|{'masked' if masked else 'free'}|" + ",".join(f"{s['category']}:{s['item_id']}" for s in steps)


def render_out(r, pid: int, current_signature: str) -> dict:
    return {
        "id": r["id"], "person_photo_id": r["person_photo_id"], "status": r["status"], "error": r["error"], "masked": bool(r["masked"]),
        "result_url": url(pid, "renders", r["result"]), "thumb_url": url(pid, "renders", r["thumb"]),
        "stale": r["signature"] != current_signature, "created_at": r["created_at"],
    }


def load_outfits(conn, pid: int, oid: int | None = None) -> list[dict]:
    sql, args = "SELECT * FROM outfits WHERE profile_id = ?", [pid]
    if oid is not None:
        sql, args = sql + " AND id = ?", args + [oid]
    outfits = conn.execute(sql + " ORDER BY created_at DESC, id DESC", args).fetchall()
    if not outfits:
        return []
    items = {r["id"]: item_out(r) for r in conn.execute(ITEM_SELECT + " WHERE items.profile_id = ?", (pid,))}
    marks = ",".join("?" * len(outfits))
    links = conn.execute(
        f"SELECT outfit_id, item_id FROM outfit_items WHERE outfit_id IN ({marks}) ORDER BY rowid",
        [o["id"] for o in outfits]).fetchall()
    by_outfit: dict[int, list] = {o["id"]: [] for o in outfits}
    for link in links:
        if link["item_id"] in items:
            by_outfit[link["outfit_id"]].append(items[link["item_id"]])
    latest = {r["outfit_id"]: r for r in conn.execute(
        f"SELECT * FROM renders WHERE outfit_id IN ({marks}) ORDER BY id", [o["id"] for o in outfits])}
    result = []
    for o in outfits:
        its = by_outfit[o["id"]]
        steps, skipped = plan_render(its)
        r = latest.get(o["id"])
        result.append({
            "id": o["id"], "profile_id": pid, "name": o["name"], "created_at": o["created_at"], "items": its,
            "render_plan": {"can_render": bool(steps), "skipped": [i["name"] for i in skipped]},
            "render": render_out(r, pid, render_signature(r["person_photo_id"], steps, bool(r["masked"]))) if r else None,
        })
    return result


def checked_item_ids(conn, pid: int, raw) -> list[int]:
    if not isinstance(raw, list) or not raw:
        raise HTTPException(400, "Pick at least one item.")
    if len(raw) > MAX_OUTFIT_ITEMS:
        raise HTTPException(400, f"An outfit can have at most {MAX_OUTFIT_ITEMS} items.")
    try:
        ids = list(dict.fromkeys(int(i) for i in raw))
    except (TypeError, ValueError):
        raise HTTPException(400, "Item ids must be numbers.")
    marks = ",".join("?" * len(ids))
    found = conn.execute(f"SELECT COUNT(*) FROM items WHERE profile_id = ? AND id IN ({marks})", [pid, *ids]).fetchone()[0]
    if found != len(ids):
        raise HTTPException(400, "Some items do not exist in this profile.")
    return ids


async def list_outfits(request):
    pid = int(request.path_params["pid"])
    conn = db.connect()
    try:
        require_profile(conn, pid)
        return JSONResponse(load_outfits(conn, pid))
    finally:
        conn.close()


async def create_outfit(request):
    pid = int(request.path_params["pid"])
    body = await read_json(request)
    conn = db.connect()
    try:
        require_profile(conn, pid)
        ids = checked_item_ids(conn, pid, body.get("item_ids"))
        cur = conn.execute("INSERT INTO outfits(profile_id, name) VALUES (?, ?)", (pid, clean(body.get("name"), 120)))
        conn.executemany("INSERT INTO outfit_items(outfit_id, item_id) VALUES (?, ?)", [(cur.lastrowid, i) for i in ids])
        conn.commit()
        return JSONResponse(load_outfits(conn, pid, cur.lastrowid)[0], status_code=201)
    finally:
        conn.close()


async def update_outfit(request):
    oid = int(request.path_params["oid"])
    body = await read_json(request)
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM outfits WHERE id = ?", (oid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Outfit not found.")
        pid = row["profile_id"]
        if "item_ids" in body:
            ids = checked_item_ids(conn, pid, body["item_ids"])
            conn.execute("DELETE FROM outfit_items WHERE outfit_id = ?", (oid,))
            conn.executemany("INSERT INTO outfit_items(outfit_id, item_id) VALUES (?, ?)", [(oid, i) for i in ids])
        if "name" in body:
            conn.execute("UPDATE outfits SET name = ? WHERE id = ?", (clean(body["name"], 120), oid))
        conn.commit()
        return JSONResponse(load_outfits(conn, pid, oid)[0])
    finally:
        conn.close()


def render_files(conn, where: str, args) -> list[tuple]:
    return [(r["profile_id"], r["result"], r["thumb"]) for r in conn.execute(
        "SELECT o.profile_id, r.result, r.thumb FROM renders r JOIN outfits o ON o.id = r.outfit_id WHERE " + where, args)]


def remove_render_files(files) -> None:
    for pid, *names in files:
        remove_files(pid, "renders", *names)


async def delete_outfit(request):
    oid = int(request.path_params["oid"])
    conn = db.connect()
    try:
        files = render_files(conn, "r.outfit_id = ?", (oid,))
        if conn.execute("DELETE FROM outfits WHERE id = ?", (oid,)).rowcount == 0:
            raise HTTPException(404, "Outfit not found.")
        conn.commit()
    finally:
        conn.close()
    remove_render_files(files)
    return Response(status_code=204)


async def create_render(request):
    """Ask for the outfit to be rendered on a photo of the person. Reuses a matching earlier render."""
    oid = int(request.path_params["oid"])
    body = await read_json(request)
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM outfits WHERE id = ?", (oid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Outfit not found.")
        pid = row["profile_id"]
        try:
            person_id = int(body.get("person_photo_id"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Choose a photo of yourself first.")
        if conn.execute("SELECT 1 FROM person_photos WHERE id = ? AND profile_id = ?", (person_id, pid)).fetchone() is None:
            raise HTTPException(400, "That photo does not belong to this profile.")
        items = load_outfits(conn, pid, oid)[0]["items"]
        steps, skipped = plan_render(items)
        if any(i["focus"] and not i["cutout_url"] and i not in skipped for i in items):
            raise HTTPException(400, "Finish the selected cutout before rendering.")
        if not steps:
            raise HTTPException(400, "Nothing in this outfit can be rendered. It needs a top, bottoms or a dress.")
        masked = bool(body.get("masked"))
        sig = render_signature(person_id, steps, masked)
        last = conn.execute("SELECT * FROM renders WHERE outfit_id = ? AND person_photo_id = ? ORDER BY id DESC LIMIT 1",
                            (oid, person_id)).fetchone()
        if last and last["signature"] == sig and (last["status"] in ("pending", "running") or (last["status"] == "done" and not body.get("force"))):
            return JSONResponse(render_out(last, pid, sig))
        old = render_files(conn, "r.outfit_id = ? AND r.person_photo_id = ?", (oid, person_id))
        conn.execute("DELETE FROM renders WHERE outfit_id = ? AND person_photo_id = ?", (oid, person_id))
        cur = conn.execute("INSERT INTO renders(outfit_id, person_photo_id, steps, signature, masked) VALUES (?,?,?,?,?)",
                           (oid, person_id, json.dumps(steps), sig, int(masked)))
        conn.commit()
        created = conn.execute("SELECT * FROM renders WHERE id = ?", (cur.lastrowid,)).fetchone()
    finally:
        conn.close()
    remove_render_files(old)
    return JSONResponse(render_out(created, pid, sig), status_code=201)


# ---------- photos of the person (used later for try-on) ----------

async def list_people(request):
    pid = int(request.path_params["pid"])
    conn = db.connect()
    try:
        require_profile(conn, pid)
        rows = conn.execute("SELECT * FROM person_photos WHERE profile_id = ? ORDER BY id DESC", (pid,)).fetchall()
        return JSONResponse([photo_out(r) for r in rows])
    finally:
        conn.close()


async def create_person_photo(request):
    pid = int(request.path_params["pid"])
    conn = db.connect()
    try:
        require_profile(conn, pid)
    finally:
        conn.close()
    async with request.form() as form:
        data = await read_photo(form)
    try:
        photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(pid) / "people")
    except ValueError as e:
        return err(str(e))
    conn = db.connect()
    try:
        cur = conn.execute("INSERT INTO person_photos(profile_id, photo, thumb) VALUES (?,?,?)", (pid, photo, thumb))
        conn.commit()
        row = conn.execute("SELECT * FROM person_photos WHERE id = ?", (cur.lastrowid,)).fetchone()
        return JSONResponse(photo_out(row), status_code=201)
    finally:
        conn.close()


async def delete_person_photo(request):
    phid = int(request.path_params["phid"])
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM person_photos WHERE id = ?", (phid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Photo not found.")
        files = render_files(conn, "r.person_photo_id = ?", (phid,))
        conn.execute("DELETE FROM person_photos WHERE id = ?", (phid,))
        conn.commit()
    finally:
        conn.close()
    remove_files(row["profile_id"], "people", row["photo"], row["thumb"])
    remove_render_files(files)
    return Response(status_code=204)


async def api_error(request, exc: HTTPException):
    return err(exc.detail, exc.status_code)


@asynccontextmanager
async def lifespan(app):
    db.init()
    yield


db.init()  # also at import so StaticFiles below finds the directory
app = Starlette(
    lifespan=lifespan,
    exception_handlers={HTTPException: api_error},
    routes=[
        Route("/api/health", health),
        Route("/api/meta", meta),
        Route("/api/profiles", list_profiles, methods=["GET"]),
        Route("/api/profiles", create_profile, methods=["POST"]),
        Route("/api/profiles/{pid:int}", update_profile, methods=["PATCH"]),
        Route("/api/profiles/{pid:int}", delete_profile, methods=["DELETE"]),
        Route("/api/profiles/{pid:int}/items", list_items, methods=["GET"]),
        Route("/api/profiles/{pid:int}/items", create_item, methods=["POST"]),
        Route("/api/items/{iid:int}", update_item, methods=["PATCH"]),
        Route("/api/items/{iid:int}", delete_item, methods=["DELETE"]),
        Route("/api/items/{iid:int}/reprocess", reprocess_item, methods=["POST"]),
        Route("/api/status", status),
        Route("/api/worker/claim", claim_job, methods=["POST"]),
        Route("/api/worker/jobs/{jid:int}/complete", complete_job, methods=["POST"]),
        Route("/api/worker/jobs/{jid:int}/fail", fail_job, methods=["POST"]),
        Route("/api/worker/renders/{rid:int}/complete", complete_render, methods=["POST"]),
        Route("/api/worker/renders/{rid:int}/fail", fail_render, methods=["POST"]),
        Route("/api/outfits/{oid:int}/renders", create_render, methods=["POST"]),
        Route("/api/profiles/{pid:int}/outfits", list_outfits, methods=["GET"]),
        Route("/api/profiles/{pid:int}/outfits", create_outfit, methods=["POST"]),
        Route("/api/outfits/{oid:int}", update_outfit, methods=["PATCH"]),
        Route("/api/outfits/{oid:int}", delete_outfit, methods=["DELETE"]),
        Route("/api/profiles/{pid:int}/people", list_people, methods=["GET"]),
        Route("/api/profiles/{pid:int}/people", create_person_photo, methods=["POST"]),
        Route("/api/people/{phid:int}", delete_person_photo, methods=["DELETE"]),
        Mount("/files", StaticFiles(directory=db.files_dir()), name="files"),
        Mount("/", StaticFiles(directory=STATIC, html=True), name="static"),
    ],
)
