"""Wardrobe backend: profiles, clothing items and photos of people. JSON API under /api."""
import shutil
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
from .images import save_upload

MAX_UPLOAD = 25 * 1024 * 1024
STATIC = Path(__file__).parent / "static"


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


async def read_photo(form) -> bytes:
    upload = form.get("photo")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(400, "A photo is required.")
    data = await upload.read()
    if not data:
        raise HTTPException(400, "A photo is required.")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Photo is larger than 25 MB.")
    return data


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
        sql, args = "SELECT * FROM items WHERE profile_id = ?", [pid]
        if category:
            sql, args = sql + " AND category = ?", args + [category]
        rows = conn.execute(sql + " ORDER BY created_at DESC, id DESC", args).fetchall()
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
        conn.commit()
        row = conn.execute("SELECT * FROM items WHERE id = ?", (cur.lastrowid,)).fetchone()
        return JSONResponse(item_out(row), status_code=201)
    finally:
        conn.close()


def get_item(conn, iid: int):
    row = conn.execute("SELECT * FROM items WHERE id = ?", (iid,)).fetchone()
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
        Route("/api/profiles/{pid:int}/people", list_people, methods=["GET"]),
        Route("/api/profiles/{pid:int}/people", create_person_photo, methods=["POST"]),
        Route("/api/people/{phid:int}", delete_person_photo, methods=["DELETE"]),
        Mount("/files", StaticFiles(directory=db.files_dir()), name="files"),
        Mount("/", StaticFiles(directory=STATIC, html=True), name="static"),
    ],
)
