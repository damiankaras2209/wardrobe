"""Wardrobe backend: profiles, clothing items and photos of people. JSON API under /api."""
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
KINDS = {"cutout"}
WORKER_SEEN = {"t": 0.0}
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
        "color": r["color"], "season": r["season"], "notes": r["notes"],
        "photo_url": url(r["profile_id"], "items", r["photo"]),
        "thumb_url": url(r["profile_id"], "items", r["thumb"]),
        "cutout_url": url(r["profile_id"], "items", r["cutout"]),
        "cutout_status": "done" if r["cutout"] else (r["cutout_status"] or "none"),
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
    return JSONResponse({"categories": db.CATEGORIES, "seasons": db.SEASONS})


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
        fields = validated_fields({k: form.get(k) for k in ("name", "category", "season", "color", "notes")})
        data = await read_photo(form)
    try:
        photo, thumb = await run_in_threadpool(save_upload, data, db.files_dir() / str(pid) / "items")
    except ValueError as e:
        return err(str(e))
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO items(profile_id, name, category, color, season, notes, photo, thumb) VALUES (?,?,?,?,?,?,?,?)",
            (pid, fields["name"], fields["category"], fields["color"], fields["season"], fields["notes"], photo, thumb))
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


async def update_item(request):
    iid = int(request.path_params["iid"])
    fields = validated_fields(await read_json(request), partial=True)
    conn = db.connect()
    try:
        get_item(conn, iid)
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE items SET {sets} WHERE id = ?", [*fields.values(), iid])
            conn.commit()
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
        counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}
    finally:
        conn.close()
    online = time.time() - WORKER_SEEN["t"] < ONLINE_SECONDS
    return JSONResponse({"worker_online": online, "pending": counts.get("pending", 0), "running": counts.get("running", 0)})


async def claim_job(request):
    kinds = [k for k in request.query_params.get("kinds", "cutout").split(",") if k in KINDS]
    if not kinds:
        return err("No supported job kinds requested.")
    WORKER_SEEN["t"] = time.time()
    marks = ",".join("?" * len(kinds))
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")  # two workers must never get the same job
        job = conn.execute(
            f"SELECT * FROM jobs WHERE kind IN ({marks}) AND (status = 'pending' OR (status = 'running' AND claimed_at < ?))"
            " ORDER BY id LIMIT 1", [*kinds, time.time() - STALE_SECONDS]).fetchone()
        if job is None:
            conn.rollback()
            return Response(status_code=204)
        conn.execute("UPDATE jobs SET status = 'running', claimed_at = ? WHERE id = ?", (time.time(), job["id"]))
        item = conn.execute("SELECT * FROM items WHERE id = ?", (job["item_id"],)).fetchone()
        conn.commit()
        return JSONResponse({
            "id": job["id"], "kind": job["kind"], "item_id": item["id"],
            "photo_url": url(item["profile_id"], "items", item["photo"]),
        })
    finally:
        conn.close()


async def complete_job(request):
    jid = int(request.path_params["jid"])
    async with request.form() as form:
        data = await read_upload(form, "result")
    conn = db.connect()
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if job is None:
            raise HTTPException(404, "Job not found (the item may have been deleted).")
        if job["status"] == "done":
            raise HTTPException(409, "Job is already done.")
        item = get_item(conn, job["item_id"])
        try:
            name = await run_in_threadpool(save_cutout, data, db.files_dir() / str(item["profile_id"]) / "items")
        except ValueError as e:
            return err(str(e))
        changed = conn.execute("UPDATE items SET cutout = ? WHERE id = ?", (name, item["id"])).rowcount
        conn.execute("UPDATE jobs SET status = 'done', error = '' WHERE id = ?", (jid,))
        conn.commit()
    finally:
        conn.close()
    if not changed:
        remove_files(item["profile_id"], "items", name)
    else:
        remove_files(item["profile_id"], "items", item["cutout"])  # the replaced one, if any
    return JSONResponse({"ok": True})


async def fail_job(request):
    jid = int(request.path_params["jid"])
    message = clean((await read_json(request)).get("error"), 300) or "Unknown error"
    conn = db.connect()
    try:
        done = conn.execute("UPDATE jobs SET status = 'failed', error = ? WHERE id = ? AND status != 'done'", (message, jid)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not done:
        raise HTTPException(404, "Job not found.")
    return JSONResponse({"ok": True})


# ---------- outfits ----------

MAX_OUTFIT_ITEMS = 20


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
    return [{"id": o["id"], "profile_id": pid, "name": o["name"], "created_at": o["created_at"],
             "items": by_outfit[o["id"]]} for o in outfits]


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


async def delete_outfit(request):
    oid = int(request.path_params["oid"])
    conn = db.connect()
    try:
        if conn.execute("DELETE FROM outfits WHERE id = ?", (oid,)).rowcount == 0:
            raise HTTPException(404, "Outfit not found.")
        conn.commit()
    finally:
        conn.close()
    return Response(status_code=204)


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
        conn.execute("DELETE FROM person_photos WHERE id = ?", (phid,))
        conn.commit()
    finally:
        conn.close()
    remove_files(row["profile_id"], "people", row["photo"], row["thumb"])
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
