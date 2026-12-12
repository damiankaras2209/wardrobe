"""SQLite storage. One file in the data directory; schema upgrades via PRAGMA user_version."""
import os
import sqlite3
from pathlib import Path

CATEGORIES = ["top", "bottom", "one-piece", "outerwear", "shoes", "accessory"]
SEASONS = ["all", "spring", "summer", "autumn", "winter"]

# Each entry upgrades the database by one version. Append new ones, never edit old ones.
MIGRATIONS = [
    """
    CREATE TABLE profiles (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE TABLE items (
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        color TEXT NOT NULL DEFAULT '',
        season TEXT NOT NULL DEFAULT 'all',
        notes TEXT NOT NULL DEFAULT '',
        photo TEXT NOT NULL,
        thumb TEXT NOT NULL,
        cutout TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX items_profile ON items(profile_id, category);
    CREATE TABLE person_photos (
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        photo TEXT NOT NULL,
        thumb TEXT NOT NULL,
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX person_photos_profile ON person_photos(profile_id);
    """,
    # Work queue for the desktop worker (background removal now, try-on renders later).
    """
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'pending',
        error TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL DEFAULT (unixepoch()),
        claimed_at REAL
    );
    CREATE INDEX jobs_status ON jobs(status, kind);
    CREATE INDEX jobs_item ON jobs(item_id, kind);
    INSERT INTO jobs(kind, item_id) SELECT 'cutout', id FROM items WHERE cutout IS NULL;
    """,
    # Saved outfits: a named set of items.
    """
    CREATE TABLE outfits (
        id INTEGER PRIMARY KEY,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        name TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX outfits_profile ON outfits(profile_id);
    CREATE TABLE outfit_items (
        outfit_id INTEGER NOT NULL REFERENCES outfits(id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        PRIMARY KEY (outfit_id, item_id)
    );
    CREATE INDEX outfit_items_item ON outfit_items(item_id);
    """,
]


def data_dir() -> Path:
    return Path(os.environ.get("WARDROBE_DATA", "./data")).resolve()


def files_dir() -> Path:
    return data_dir() / "files"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(data_dir() / "wardrobe.db", timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    files_dir().mkdir(exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for i in range(version, len(MIGRATIONS)):
            conn.executescript("BEGIN;" + MIGRATIONS[i] + f"PRAGMA user_version = {i + 1}; COMMIT;")
    finally:
        conn.close()
