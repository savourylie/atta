"""atta's SQLite schema — the PRD §5 DDL plus the work-queue/state tables.

:func:`init_db` is idempotent so ``atta init`` can run repeatedly, and the whole
DB is disposable (PRD §1 可拋棄性): ``rm atta.db*`` then ``atta init`` &&
``atta index`` rebuilds everything from the original files.
"""

from __future__ import annotations

import sqlite3

# Bump when the DDL changes in a way that needs a rebuild.
SCHEMA_VERSION = 1

# Embedding dimensions (PRD §5 placeholders; TICKET-009 confirms/adjusts once
# the embedding models are final). Kept as constants so the vec0 DDL stays in
# sync with whatever the pipeline writes.
TEXT_EMBED_DIM = 1024
IMAGE_EMBED_DIM = 1152

# Default settings seeded into ``meta`` on init: PRD §7.1 result limits and
# §6.3 collection-summarizer thresholds. Stored as TEXT (the meta value type).
DEFAULT_META: dict[str, str] = {
    "schema_version": str(SCHEMA_VERSION),
    "result_limit_images": "20",  # §7.1 top-20 images
    "result_limit_collections": "3",  # §7.1 top-3 collections
    "summarizer_min_assets": "10",  # §6.3 trigger: >= 10 new assets
    "summarizer_min_ratio": "0.2",  # §6.3 trigger: >= 20% of the folder
    "summarizer_debounce_minutes": "10",  # §6.3 debounce window
    "summarizer_sample_cap": "200",  # §6.3 max captions fed to the LLM
}

# DDL is ordered so referenced tables exist first (collections before assets;
# tables before their indexes). Every statement is IF NOT EXISTS for idempotency.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    # --- collection-level records (PRD §5) ---
    """
    CREATE TABLE IF NOT EXISTS collections (
      id            INTEGER PRIMARY KEY,
      folder_path   TEXT NOT NULL UNIQUE,
      title         TEXT,                     -- AI generated
      summary       TEXT,                     -- AI generated
      tags          TEXT,                     -- JSON array
      asset_count   INTEGER NOT NULL DEFAULT 0,
      summarized_at TEXT,
      summarized_asset_count INTEGER NOT NULL DEFAULT 0  -- done assets at last summary (#028)
    )
    """,
    # --- image-level records (PRD §5) ---
    """
    CREATE TABLE IF NOT EXISTS assets (
      id            INTEGER PRIMARY KEY,
      file_path     TEXT NOT NULL UNIQUE,
      file_hash     TEXT NOT NULL,            -- BLAKE3 of file bytes
      mime_type     TEXT NOT NULL,
      width         INTEGER,
      height        INTEGER,
      file_size     INTEGER,
      created_at    TEXT,                     -- filesystem birthtime (ISO 8601)
      modified_at   TEXT,
      indexed_at    TEXT NOT NULL,
      caption       TEXT,                     -- English, VLM generated
      ocr_text      TEXT,                     -- Apple Vision, original language
      tags          TEXT,                     -- JSON array, VLM generated
      collection_id INTEGER REFERENCES collections(id),
      status        TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','processing','done','error')),
      error_msg     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_assets_hash ON assets(file_hash)",
    "CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status)",
    # --- full-text search (PRD §5) ---
    # contentless (content='') + contentless_delete=1 so M2 deletions can remove
    # FTS rows by rowid; requires SQLite >= 3.43 (guarded in db.get_db).
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS assets_fts USING fts5(
      caption, ocr_text, tags, file_name,
      content='', contentless_delete=1, tokenize='unicode61'
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS collections_fts USING fts5(
      title, summary, tags, folder_path,
      content='', contentless_delete=1, tokenize='unicode61'
    )
    """,
    # --- vector search (sqlite-vec 0.1.9 brute-force KNN, PRD §5) ---
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS asset_text_vec USING vec0(
      asset_id INTEGER PRIMARY KEY,
      embedding FLOAT[{TEXT_EMBED_DIM}]
    )
    """,
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS asset_image_vec USING vec0(
      asset_id INTEGER PRIMARY KEY,
      embedding FLOAT[{IMAGE_EMBED_DIM}]
    )
    """,
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS collection_vec USING vec0(
      collection_id INTEGER PRIMARY KEY,
      embedding FLOAT[{TEXT_EMBED_DIM}]
    )
    """,
    # --- state tables the PRD requires but doesn't spell out (PRD §4) ---
    """
    CREATE TABLE IF NOT EXISTS watched_folders (
      id          INTEGER PRIMARY KEY,
      folder_path TEXT NOT NULL UNIQUE,
      added_at    TEXT NOT NULL
    )
    """,
    # The work queue lives in atta.db (PRD §4: single source of truth). Exact
    # shape may be refined by TICKET-011 / TICKET-022.
    """
    CREATE TABLE IF NOT EXISTS jobs (
      id         INTEGER PRIMARY KEY,
      file_path  TEXT NOT NULL,
      kind       TEXT NOT NULL CHECK (kind IN ('add','change','delete','move')),
      status     TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','running','done','error')),
      payload    TEXT,
      error_msg  TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
    # schema_version + default settings (PRD §7.3 "atta init 建 DB、寫入預設設定").
    """
    CREATE TABLE IF NOT EXISTS meta (
      key   TEXT PRIMARY KEY,
      value TEXT NOT NULL
    )
    """,
)


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables/indexes idempotently and seed default ``meta`` rows.

    Safe to call repeatedly: every statement is IF NOT EXISTS and meta defaults
    use INSERT OR IGNORE, so re-running never clobbers existing state.
    """
    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)
    _migrate(conn)
    conn.executemany(
        "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
        DEFAULT_META.items(),
    )
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that post-date the original schema, so an existing index gains
    them on the next ``atta init`` (no rebuild needed). Idempotent."""
    collection_cols = {row[1] for row in conn.execute("PRAGMA table_info(collections)")}
    if "summarized_asset_count" not in collection_cols:  # TICKET-028 backfill support
        conn.execute(
            "ALTER TABLE collections ADD COLUMN summarized_asset_count INTEGER NOT NULL DEFAULT 0"
        )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    """Read a single ``meta`` value, or ``default`` if the key is absent."""
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row is not None else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Upsert a single ``meta`` value."""
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
