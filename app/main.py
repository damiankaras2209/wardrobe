"""Wardrobe backend: profiles, clothing items and photos of people. JSON API under /api."""
import io
import json
import zipfile
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import db, garments
from .catalog import FINISHES, catalog_image
from .images import save_cutout, save_upload

MAX_UPLOAD = 25 * 1024 * 1024
STATIC = Path(__file__).parent / "static"
STALE_SECONDS = 600  # a job claimed this long ago is assumed abandoned and handed out again
ONLINE_SECONDS = 30  # worker counts as online if it asked for work this recently
KINDS = {"cutout", "render", "analyze"}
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
        **{k: r[k] for k in garments.DETAILS},
        "finish": r["finish"],
        "flatlay_url": url(r["profile_id"], "items", r["flatlay"]),
        "reconstruction_failed": bool(r["reconstruction_failed"]),
        "review_proportions": bool(r["review_proportions"]),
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
    return JSONResponse({"garments": garments.SCHEMA, "categories": db.CATEGORIES, "seasons": db.SEASONS, "shots": db.SHOTS})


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

def validated_fields(src: dict, partial: bool = False, has_flatlay: bool = False) -> dict:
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
    if not partial or "finish" in src:
        finish = src.get("finish")
        if finish is None and not partial:
            finish = "flatlay" if has_flatlay else "original"
        if finish not in FINISHES and not (finish == "flatlay" and has_flatlay):
            raise HTTPException(400, "Unknown photo finish.")
        out["finish"] = finish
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
        fields = validated_fields({k: form.get(k) for k in ("name", "category", "season", "color", "notes", "shot", "focus", "finish")})
        measurements = garments.details(form, fields["category"])
        data = await read_photo(form)
    try:
        photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(pid) / "items")
    except ValueError as e:
        return err(str(e))
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO items(profile_id, name, category, color, season, notes, shot, focus, finish, photo, thumb) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, fields["name"], fields["category"], fields["color"], fields["season"], fields["notes"], fields["shot"], fields["focus"], fields["finish"], photo, thumb))
        garments.store(conn, cur.lastrowid, measurements)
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
    body = await read_json(request)
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        old = get_item(conn, iid)
        fields = validated_fields(body, partial=True, has_flatlay=bool(old["flatlay"]))
        fields.update(garments.details(body, fields.get("category", old["category"]), old))
        correction = any(fields[k] != old[k] for k in garments.DETAILS)
        redo = "shot" in fields and fields["shot"] != old["shot"]
        # Browsers serialize 0.0 as 0 when saving unchanged crop coordinates.
        if "focus" in fields:
            redo |= json.loads(fields["focus"] or "null") != json.loads(old["focus"] or "null")
        category_changed = fields.get("category", old["category"]) != old["category"]
        reuse = bool(old["cutout"] and not redo and correction and (not category_changed or fields["garment_type"]))
        redo |= category_changed or correction
        if redo:
            # Supersede any in-flight result for the previous selection.
            conn.execute("DELETE FROM jobs WHERE item_id = ? AND kind = 'cutout'", (iid,))
            conn.execute("INSERT INTO jobs(kind, item_id, reuse_cutout) VALUES ('cutout', ?, ?)", (iid, reuse))
            fields.update(cutout=old["cutout"] if reuse else None, flatlay=None, reconstruction_failed=0, review_proportions=0, finish="original")
            invalidate_renders(conn, iid)
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE items SET {sets} WHERE id = ?", [*fields.values(), iid])
            conn.commit()
        if redo:
            remove_files(old["profile_id"], "items", None if reuse else old["cutout"], old["flatlay"])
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
    remove_files(row["profile_id"], "items", row["photo"], row["thumb"], row["cutout"], row["flatlay"])
    return Response(status_code=204)


async def reprocess_item(request):
    """Queue background removal again (after a failure, or to redo a bad result)."""
    iid = int(request.path_params["iid"])
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        item = get_item(conn, iid)
        reuse = bool(item["cutout"] and request.query_params.get("flatlay") == "1")
        active = conn.execute(
            "SELECT 1 FROM jobs WHERE item_id = ? AND kind = 'cutout' AND status IN ('pending','running')", (iid,)
        ).fetchone()
        if not active:
            conn.execute("INSERT INTO jobs(kind, item_id, reuse_cutout) VALUES ('cutout', ?, ?)", (iid, reuse))
            conn.commit()
        return JSONResponse(item_out(get_item(conn, iid)))
    finally:
        conn.close()


# ---------- worker API (used by tools/worker on the desktop) ----------

# Photo imports are temporary. Only a reviewed batch creates wardrobe items.
def import_out(row):
    pid = row["profile_id"]
    parts = json.loads(row["parts"])
    for part in parts:
        part["flatlay_url"] = url(pid, "imports", part.pop("flatlay", None))
        part["cutout_url"] = url(pid, "imports", part.pop("file"))
    return {"id": row["id"], "status": row["status"], "error": row["error"],
            "photo_url": url(pid, "imports", row["photo"]), "parts": parts}


def remove_import_files(row):
    remove_files(row["profile_id"], "imports", row["photo"], row["thumb"],
                 *(part.get(key) for part in json.loads(row["parts"]) for key in ("file", "flatlay")))


async def imports(request):
    pid = request.path_params["pid"]
    conn = db.connect()
    try:
        require_profile(conn, pid)
        if request.method == "GET":
            rows = conn.execute("SELECT * FROM imports WHERE profile_id = ? ORDER BY id", (pid,))
            return JSONResponse([import_out(row) for row in rows])
        async with request.form() as form:
            data = await read_photo(form)
        try:
            photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(pid) / "imports")
        except ValueError as exc:
            return err(str(exc))
        try:
            require_profile(conn, pid)
            cur = conn.execute("INSERT INTO imports(profile_id,photo,thumb) VALUES (?,?,?)", (pid, photo, thumb))
            conn.commit()
        except Exception:
            remove_files(pid, "imports", photo, thumb)
            raise
        return JSONResponse(import_out(conn.execute("SELECT * FROM imports WHERE id=?", (cur.lastrowid,)).fetchone()), 201)
    finally:
        conn.close()


def claim_import(conn, stale):
    row = conn.execute("SELECT * FROM imports WHERE status='pending' OR (status='running' AND COALESCE(last_ping,claimed_at) < ?) "
                       "ORDER BY id LIMIT 1", (stale,)).fetchone()
    if not row:
        return None
    lease = time.time()
    conn.execute("UPDATE imports SET status='running', last_ping=NULL, claimed_at=? WHERE id=?", (lease, row["id"]))
    path = f"/api/worker/imports/{row['id']}"
    return {"kind": "analyze", "garments": garments.SCHEMA, "lease": lease, "id": row["id"], "photo_url": url(row["profile_id"], "imports", row["photo"]),
            "complete_url": f"{path}/complete?lease={lease}", "fail_url": f"{path}/fail?lease={lease}"}


async def import_result(request):
    if request.path_params["action"] not in ("complete", "fail"):
        return err("Unknown action.", 404)
    conn = db.connect()
    created = []
    iid = request.path_params["iid"]
    try:
        row = conn.execute("SELECT * FROM imports WHERE id=?", (iid,)).fetchone()
        if not row or not current_claim(request, row):
            return err("Photo canceled or reassigned.", 409)
        pid = row["profile_id"]
        parts = []
        message = ""
        if request.path_params["action"] == "fail":
            message = clean((await read_json(request)).get("error"), 300) or "Analysis failed."
        else:
            async with request.form(max_files=25) as form:
                manifest = json.loads(await read_upload(form, "manifest"))
                if not isinstance(manifest, list) or not 1 <= len(manifest) <= 12:
                    return err("Expected 1 to 12 items.")
                total = 0
                for index, raw in enumerate(manifest):
                    if not isinstance(raw, dict):
                        return err("Invalid garment.")
                    part = validated_fields(raw)
                    part.update(garments.details(raw, part["category"]))
                    part["length_cm"] = None  # Only accept a physical measurement from the owner.
                    part["focus"] = json.loads(part["focus"]) if part["focus"] else [0, 0, 1, 1]
                    data = await read_upload(form, f"part{index}")
                    total += len(data)
                    if total > 96 * 1024 * 1024:
                        return err("Cutouts too large.", 413)
                    name = await run_in_threadpool(save_cutout, data, db.files_dir() / str(pid) / "imports")
                    created.append(name)
                    flat = None
                    review = f"flat{index}_review" in form
                    if review or f"flat{index}" in form:
                        data = await read_upload(form, f"flat{index}_review" if review else f"flat{index}")
                        total += len(data)
                        if total > 96 * 1024 * 1024:
                            return err("Cutouts too large.", 413)
                        flat = await run_in_threadpool(save_cutout, data, db.files_dir() / str(pid) / "imports")
                        created.append(flat)
                        part["finish"] = "original" if review else "flatlay"
                    parts.append(dict(part, file=name, flatlay=flat, review_proportions=review,
                                      reconstruction_failed=f"flat{index}_failed" in form))
        changed = conn.execute("UPDATE imports SET status=?, error=?, parts=? WHERE id=? AND status='running' AND claimed_at=?",
                               ("failed" if message else "ready", message, json.dumps(parts), iid, row["claimed_at"]))
        if not changed.rowcount:
            return err("Photo canceled or reassigned.", 409)
        conn.commit()
        created.clear()
        return JSONResponse({"ok": True})
    except ValueError as exc:
        return err(str(exc))
    finally:
        conn.close()
        if created:
            remove_files(pid, "imports", *created)


def review_import(pid, iid, action, selected):
    conn = db.connect()
    created = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM imports WHERE profile_id=? AND id=?", (pid, iid)).fetchone()
        if not row:
            return err("This import no longer exists.", 404)
        if action == "retry":
            if row["status"] != "failed":
                return err("Only failed imports can be retried.", 409)
            conn.execute("UPDATE imports SET status='pending', error='', claimed_at=NULL WHERE id=?", (iid,))
            conn.commit()
            return JSONResponse({"ok": True})
        ids = []
        if action == "approve":
            parts = json.loads(row["parts"])
            if row["status"] != "ready" or not isinstance(selected, list) or not 1 <= len(selected) <= len(parts):
                return err("Select at least one ready item.")
            used = set()
            source = db.files_dir() / str(pid) / "imports"
            target = source.parent / "items"
            target.mkdir(exist_ok=True)
            for raw in selected:
                index = raw.get("index") if isinstance(raw, dict) else None
                if type(index) is not int or index in used or not 0 <= index < len(parts):
                    return err("Invalid or repeated item.")
                used.add(index)
                part = parts[index]
                fields = validated_fields({**raw, "focus": part["focus"], "shot": part["shot"]},
                                          has_flatlay=bool(part.get("flatlay")))
                values = garments.details(raw, fields["category"], part)
                corrected = fields["category"] != part["category"] or any(
                    values[k] != part.get(k, "" if k != "length_cm" else None) for k in garments.DETAILS)
                review = not corrected and part.get("review_proportions", False)
                if corrected or (review and "finish" not in raw):
                    fields["finish"] = "original"
                stem = uuid.uuid4().hex
                names = [stem + ".jpg", stem + "_t.webp", stem + "_cut.png"]
                # Each item must remain editable after deleting another from the same photo.
                originals = [row["photo"], row["thumb"], part["file"]]
                if part.get("flatlay") and not corrected:
                    originals.append(part["flatlay"])
                    names.append(uuid.uuid4().hex + "_cut.png")
                for old, new in zip(originals, names):
                    created.append(new)
                    shutil.copyfile(source / old, target / new)
                cur = conn.execute(
                    "INSERT INTO items(profile_id,name,category,color,season,notes,shot,focus,finish,photo,thumb,cutout,flatlay,reconstruction_failed,review_proportions) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (pid, fields["name"], fields["category"], fields["color"],
                    fields["season"], fields["notes"], fields["shot"], fields["focus"], fields["finish"], *names[:3],
                    names[3] if len(names) == 4 else None, not corrected and part.get("reconstruction_failed", False), review))
                garments.store(conn, cur.lastrowid, values)
                if corrected:
                    conn.execute("INSERT INTO jobs(kind,item_id,reuse_cutout) VALUES ('cutout',?,1)", (cur.lastrowid,))
                ids.append(cur.lastrowid)
        elif action != "discard":
            return err("Unknown action.", 404)
        conn.execute("DELETE FROM imports WHERE id=?", (iid,))
        conn.commit()
        created.clear()
        remove_import_files(row)
        return JSONResponse({"ids": ids})
    finally:
        conn.close()
        if created:
            remove_files(pid, "items", *created)


async def review(request):
    p = request.path_params
    selected = (await read_json(request)).get("items") if p["action"] == "approve" else None
    return await run_in_threadpool(review_import, p["pid"], p["iid"], p["action"], selected)


# Live estimates use recent successful timings per task type and current queue depth.
DURATIONS = {"analyze": 12., "cutout": 5., "render": 40.}
MEASURED = set()


def seen(kinds):
    now = time.time()
    WORKER_SEEN["t"] = now
    for kind in kinds:
        WORKER_SEEN[kind] = now


async def heartbeat(request):
    body = await read_json(request)
    kinds = body.get("kinds")
    if not isinstance(kinds, list) or not kinds or not all(isinstance(k, str) and k in KINDS for k in kinds):
        return err("Invalid worker capabilities.")
    seen(kinds)
    if body.get("flatlays") is True:
        WORKER_SEEN["flatlays"] = time.time()
    if "cutout" in kinds:
        WORKER_SEEN["selection"] = time.time()
    kind, seconds = body.get("kind"), body.get("elapsed")
    # Diffusion on a batch can outlast the initial lease. Keep its identity stable.
    if kind in ("cutout", "analyze") and kind in kinds and type(body.get("lease")) in (float, int) and type(body.get("id")) is int:
        table = "jobs" if kind == "cutout" else "imports"
        conn = db.connect()
        try:
            conn.execute(f"UPDATE {table} SET last_ping=? WHERE id=? AND claimed_at=? AND status='running'",
                         (time.time(), body["id"], body["lease"]))
            conn.commit()
        finally:
            conn.close()
    if kind in kinds and type(seconds) in (float, int) and 0 < seconds <= STALE_SECONDS:
        DURATIONS[kind] = seconds if kind not in MEASURED else .7 * DURATIONS[kind] + .3 * seconds
        MEASURED.add(kind)
    return JSONResponse({"ok": True})


# Used by both the status report and the claim query. An old worker must never
# process a photo that needs a person mask, a focus rectangle or a saved cutout.
ADVANCED_CUTOUT = "(i.shot='worn' OR i.focus IS NOT NULL OR j.reuse_cutout=1)"


async def status(request):
    now = time.time()

    def online(kind):
        return now - WORKER_SEEN.get(kind, 0) < ONLINE_SECONDS

    pending = 0
    eta = 0.
    active = []
    missing = {}
    conn = db.connect()
    try:
        for table, kind in (("imports", "analyze"), ("jobs", "cutout"), ("renders", "render")):
            if kind == "cutout":
                sql = (f"SELECT j.status, j.claimed_at, {ADVANCED_CUTOUT} AS advanced "
                       "FROM jobs j JOIN items i ON i.id=j.item_id "
                       "WHERE j.kind='cutout' AND j.status IN ('pending','running')")
            else:
                sql = f"SELECT status, claimed_at, 0 AS advanced FROM {table} WHERE status IN ('pending','running')"
            for row in conn.execute(sql):
                if row["status"] == "pending":
                    pending += 1
                    required = "selection" if row["advanced"] else kind
                    if not online(required):
                        missing[required] = missing.get(required, 0) + 1
                    eta += DURATIONS[kind]
                else:
                    active.append(kind)
                    eta += max(1, DURATIONS[kind] - (now - row["claimed_at"]))
    finally:
        conn.close()
    blocked = bool(missing) or any(not online(kind) for kind in active)
    return JSONResponse({"worker_online": online("t"), "flatlays_online": online("flatlays"),
                         "analysis_online": online("analyze"), "waiting_for": missing,
                         "needs_analysis_worker": "analyze" in missing,
                         "needs_selection_worker": "selection" in missing,
                         "needs_render_worker": "render" in missing,
                         "eta_seconds": None if blocked else round(eta),
                         "active": active, "pending": pending, "running": len(active)},
                        headers={"Cache-Control": "no-store"})


def worker_package(request):
    """Ship the worker from this exact server build. Never bundle local settings or weights."""
    directory = Path(__file__).resolve().parent.parent / "tools" / "worker"
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename in ("worker.py", "analysis_engine.py", "reconstruct.py", "setup.bat", "run.bat", "README.md"):
            path = directory / filename
            if not path.is_file() or path.is_symlink():
                return err("Worker package missing. Rebuild the server.", 503)
            archive.write(path, filename)
    return Response(output.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="wardrobe-worker.zip"', "Cache-Control": "no-store"})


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
    seen(kinds)
    if request.query_params.get("flatlays") == "1":
        WORKER_SEEN["flatlays"] = time.time()
    if selection and "cutout" in kinds:
        WORKER_SEEN["selection"] = time.time()
    if "render" in kinds:
        WORKER_SEEN["render"] = time.time()
    stale = time.time() - STALE_SECONDS
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")  # two workers must never get the same job
        if "analyze" in kinds:
            payload = claim_import(conn, stale)
            if payload:
                conn.commit()
                return JSONResponse(payload)
        if "cutout" in kinds:  # quick jobs first
            job = conn.execute(
                "SELECT j.* FROM jobs j JOIN items i ON i.id=j.item_id WHERE j.kind='cutout' "
                "AND (j.status='pending' OR (j.status='running' AND COALESCE(j.last_ping,j.claimed_at) < ?)) "
                f"AND (? OR NOT {ADVANCED_CUTOUT}) ORDER BY j.id LIMIT 1", (stale, selection)).fetchone()
            if job is not None:
                lease = time.time()
                conn.execute("UPDATE jobs SET status = 'running', last_ping = NULL, claimed_at = ? WHERE id = ?", (lease, job["id"]))
                suffix = f"?lease={lease}"
                item = conn.execute("SELECT * FROM items WHERE id = ?", (job["item_id"],)).fetchone()
                conn.commit()
                return JSONResponse({
                    "id": job["id"], "kind": job["kind"], "lease": lease, "item_id": item["id"],
                    "shot": item["shot"], "category": item["category"], "garments": garments.SCHEMA,
                    **{k: item[k] for k in garments.DETAILS},
                    "reference_url": url(item["profile_id"], "items", item["cutout"]) if job["reuse_cutout"] else None,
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
        review = "flat_review" in form
        field = "flat_review" if review else "flat"
        extra = await read_upload(form, field) if field in form else None
        failed = "flat_failed" in form
        try:
            detected = json.loads(await read_upload(form, "details")) if "details" in form else {}
        except ValueError:
            return err("Invalid garment details.")
        if not isinstance(detected, dict):
            return err("Invalid garment details.")
    conn = db.connect()
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if job is None:
            raise HTTPException(404, "Job not found (the item may have been deleted).")
        if not current_claim(request, job):
            raise HTTPException(409, "This job is no longer assigned to this worker.")
        item = get_item(conn, job["item_id"])
        # Automatic readings fill blanks only. Never infer centimetres or undo a user correction.
        inferred = {k: detected[k] for k in ("garment_type", "garment_length", "pattern")
                    if k in detected and not item[k]}
        values = garments.details(inferred, item["category"], item)
        folder = db.files_dir() / str(item["profile_id"]) / "items"
        name = flat = None
        try:
            if not job["reuse_cutout"]:
                name = await run_in_threadpool(save_cutout, data, folder)
            if extra:
                flat = await run_in_threadpool(save_cutout, extra, folder)
        except ValueError as e:
            remove_files(item["profile_id"], "items", name)
            return err(str(e))
        changed = conn.execute(
            "UPDATE jobs SET status = 'done', error = '' WHERE id = ? AND status = 'running' AND claimed_at = ?",
            (jid, job["claimed_at"])).rowcount
        if changed:
            # A retry with an unavailable editor must not destroy the previous flat lay.
            previous = get_item(conn, item["id"])
            if inferred:
                garments.store(conn, item["id"], values)
            finish = previous["finish"]
            if flat:
                finish = "original" if review else "flatlay"
            conn.execute("UPDATE items SET cutout=?, flatlay=?, reconstruction_failed=?, review_proportions=?, finish=? WHERE id=?",
                         (name or previous["cutout"], flat or previous["flatlay"], failed,
                          review if flat else previous["review_proportions"], finish, item["id"]))
            if name and (item["shot"] == "flat" or item["focus"]):
                invalidate_renders(conn, item["id"])
        conn.commit()
    finally:
        conn.close()
    if not changed:
        remove_files(item["profile_id"], "items", name, flat)
        raise HTTPException(409, "This selection changed during processing.")
    else:
        remove_files(item["profile_id"], "items", item["cutout"] if name else None, item["flatlay"] if flat else None)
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
        Route("/worker.zip", worker_package),
        Route("/catalog/{pid:int}/{bucket}/{finish}/{variant}/{name}", catalog_image),
        Route("/api/profiles/{pid:int}/imports", imports, methods=["GET", "POST"]),
        Route("/api/profiles/{pid:int}/imports/{iid:int}/{action:str}", review, methods=["POST"]),
        Route("/api/worker/imports/{iid:int}/{action:str}", import_result, methods=["POST"]),
        Route("/api/worker/heartbeat", heartbeat, methods=["POST"]),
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
