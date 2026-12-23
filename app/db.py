"""SQLite storage. One file in the data directory; schema upgrades via PRAGMA user_version."""
import os
import sqlite3
from pathlib import Path

CATEGORIES = ["top", "bottom", "one-piece", "outerwear", "shoes", "accessory"]
SEASONS = ["all", "spring", "summer", "autumn", "winter"]
SHOTS = ["flat", "worn"]  # photo shows the item on its own / worn by a person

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
    # Try-on renders of an outfit on a photo of the person. Doubles as its own queue for the worker.
    """
    ALTER TABLE items ADD COLUMN shot TEXT NOT NULL DEFAULT 'flat';
    CREATE TABLE renders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        outfit_id INTEGER NOT NULL REFERENCES outfits(id) ON DELETE CASCADE,
        person_photo_id INTEGER NOT NULL REFERENCES person_photos(id) ON DELETE CASCADE,
        steps TEXT NOT NULL,
        signature TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        error TEXT NOT NULL DEFAULT '',
        result TEXT,
        thumb TEXT,
        created_at REAL NOT NULL DEFAULT (unixepoch()),
        claimed_at REAL
    );
    CREATE INDEX renders_outfit ON renders(outfit_id);
    CREATE INDEX renders_status ON renders(status);
    """,
    # Job ids must never be reused: a worker still holding an old id could otherwise finish a newer job.
    """
    CREATE TABLE jobs_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'pending',
        error TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL DEFAULT (unixepoch()),
        claimed_at REAL
    );
    INSERT INTO jobs_new(id, kind, item_id, status, error, created_at, claimed_at)
        SELECT id, kind, item_id, status, error, created_at, claimed_at FROM jobs;
    DROP TABLE jobs;
    ALTER TABLE jobs_new RENAME TO jobs;
    CREATE INDEX jobs_status ON jobs(status, kind);
    CREATE INDEX jobs_item ON jobs(item_id, kind);
    """,
    # FASHN: "if original garments are not removed properly, turn segmentation_free off" (we call it masked).
    "ALTER TABLE renders ADD COLUMN masked INTEGER NOT NULL DEFAULT 0;",
    # Normalized rectangle [left, top, right, bottom] on the oriented original.
    """
    ALTER TABLE items ADD COLUMN focus TEXT;
    INSERT INTO jobs(kind, item_id)
        SELECT 'cutout', id FROM items WHERE shot = 'worn' AND cutout IS NULL
        AND NOT EXISTS (SELECT 1 FROM jobs WHERE item_id = items.id AND kind = 'cutout');
    """,
    """
    CREATE TABLE imports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        photo TEXT NOT NULL, thumb TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', claimed_at REAL,
        error TEXT NOT NULL DEFAULT '', parts TEXT NOT NULL DEFAULT '[]'
    );
    CREATE INDEX imports_profile ON imports(profile_id);
    CREATE INDEX imports_status ON imports(status);
    """,
    # Existing wardrobes retain the exact look chosen before catalog editing.
    "ALTER TABLE items ADD COLUMN finish TEXT NOT NULL DEFAULT 'original';",
    """
    ALTER TABLE items ADD COLUMN flatlay TEXT;
    ALTER TABLE items ADD COLUMN reconstruction_failed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE imports ADD COLUMN last_ping REAL;
    ALTER TABLE jobs ADD COLUMN last_ping REAL;
    """,
    """
    ALTER TABLE items ADD COLUMN garment_type TEXT NOT NULL DEFAULT '';
    ALTER TABLE items ADD COLUMN garment_length TEXT NOT NULL DEFAULT '';
    ALTER TABLE items ADD COLUMN pattern TEXT NOT NULL DEFAULT '';
    ALTER TABLE items ADD COLUMN length_cm REAL;
    ALTER TABLE jobs ADD COLUMN reuse_cutout INTEGER NOT NULL DEFAULT 0;
    """,
    "ALTER TABLE items ADD COLUMN review_proportions INTEGER NOT NULL DEFAULT 0;",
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
