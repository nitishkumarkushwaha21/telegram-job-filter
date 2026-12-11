import sqlite3
from pathlib import Path
from .config import DB_PATH
from .listing_parser import batch_years_from_json, batch_years_to_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id TEXT NOT NULL,
    channel_key TEXT,
    message_id INTEGER NOT NULL,
    posted_at TEXT,
    collected_at TEXT NOT NULL,
    text TEXT NOT NULL,
    raw_json TEXT,
    has_media INTEGER DEFAULT 0,
    media_type TEXT,
    salary_min_lpa REAL,
    salary_max_lpa REAL,
    experience_min REAL,
    experience_max REAL,
    role TEXT,
    location TEXT,
    links TEXT,
    UNIQUE(channel_id, message_id)
);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    posted_at TEXT,
    company TEXT,
    role TEXT,
    batch_years TEXT,
    comp_type TEXT,
    ctc_min_lpa REAL,
    ctc_max_lpa REAL,
    stipend_min_monthly REAL,
    stipend_max_monthly REAL,
    location TEXT,
    apply_url TEXT,
    apply_email TEXT,
    requirements TEXT,
    responsibilities TEXT,
    raw_text TEXT NOT NULL,
    FOREIGN KEY(post_id) REFERENCES posts(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_posts_posted_at ON posts(posted_at);
CREATE INDEX IF NOT EXISTS idx_posts_salary ON posts(salary_max_lpa);
CREATE INDEX IF NOT EXISTS idx_posts_role ON posts(role);
CREATE INDEX IF NOT EXISTS idx_listings_posted_at ON listings(posted_at);
CREATE INDEX IF NOT EXISTS idx_listings_message_id ON listings(message_id);
CREATE INDEX IF NOT EXISTS idx_listings_post_id ON listings(post_id);

CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key TEXT NOT NULL,
    channel_id TEXT,
    message_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    filename TEXT,
    mime_type TEXT,
    size INTEGER,
    caption TEXT,
    posted_at TEXT,
    local_path TEXT,
    status TEXT NOT NULL DEFAULT 'indexed',
    error_text TEXT,
    UNIQUE(channel_key, message_id)
);

CREATE INDEX IF NOT EXISTS idx_media_channel ON media_items(channel_key);
CREATE INDEX IF NOT EXISTS idx_media_kind ON media_items(kind);
CREATE INDEX IF NOT EXISTS idx_media_posted_at ON media_items(posted_at);
"""

def _ensure_column(con: sqlite3.Connection, table: str, column: str, coltype: str):
    cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    _ensure_column(con, "posts", "channel_key", "TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS idx_posts_channel_key ON posts(channel_key)")
    con.commit()
    return con


def row_to_listing(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "post_id": row["post_id"],
        "message_id": row["message_id"],
        "posted_at": row["posted_at"],
        "company": row["company"],
        "role": row["role"],
        "batch_years": batch_years_from_json(row["batch_years"]),
        "comp_type": row["comp_type"],
        "ctc_min_lpa": row["ctc_min_lpa"],
        "ctc_max_lpa": row["ctc_max_lpa"],
        "stipend_min_monthly": row["stipend_min_monthly"],
        "stipend_max_monthly": row["stipend_max_monthly"],
        "location": row["location"],
        "apply_url": row["apply_url"],
        "apply_email": row["apply_email"],
        "requirements": row["requirements"],
        "responsibilities": row["responsibilities"],
        "raw_text": row["raw_text"],
        "channel_key": row["channel_key"] if "channel_key" in row.keys() else None,
        "channel_id": row["channel_id"] if "channel_id" in row.keys() else None,
    }


def insert_post(data: dict) -> int | None:
    con = connect()
    try:
        cur = con.execute("""
            INSERT OR IGNORE INTO posts
            (channel_id, channel_key, message_id, posted_at, collected_at, text, raw_json,
             has_media, media_type, salary_min_lpa, salary_max_lpa,
             experience_min, experience_max, role, location, links)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            data["channel_id"], data.get("channel_key"), data["message_id"], data.get("posted_at"),
            data["collected_at"], data["text"], data.get("raw_json"),
            int(data.get("has_media", False)), data.get("media_type"),
            data.get("salary_min_lpa"), data.get("salary_max_lpa"),
            data.get("experience_min"), data.get("experience_max"),
            data.get("role"), data.get("location"), data.get("links", "")
        ))
        con.commit()
        if cur.rowcount != 1:
            row = con.execute(
                "SELECT id FROM posts WHERE channel_id=? AND message_id=?",
                (data["channel_id"], data["message_id"]),
            ).fetchone()
            if row and data.get("channel_key"):
                con.execute(
                    "UPDATE posts SET channel_key=? WHERE id=?",
                    (data["channel_key"], row["id"]),
                )
                con.commit()
            return row["id"] if row else None
        return cur.lastrowid
    finally:
        con.close()


def replace_listings_for_post(post_id: int, listings: list[dict]) -> int:
    con = connect()
    try:
        con.execute("DELETE FROM listings WHERE post_id=?", (post_id,))
        count = 0
        for item in listings:
            con.execute("""
                INSERT INTO listings
                (post_id, message_id, posted_at, company, role, batch_years,
                 comp_type, ctc_min_lpa, ctc_max_lpa, stipend_min_monthly,
                 stipend_max_monthly, location, apply_url, apply_email,
                 requirements, responsibilities, raw_text)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                post_id,
                item.get("message_id"),
                item.get("posted_at"),
                item.get("company"),
                item.get("role"),
                batch_years_to_json(item.get("batch_years") or []),
                item.get("comp_type"),
                item.get("ctc_min_lpa"),
                item.get("ctc_max_lpa"),
                item.get("stipend_min_monthly"),
                item.get("stipend_max_monthly"),
                item.get("location"),
                item.get("apply_url"),
                item.get("apply_email"),
                item.get("requirements") or "",
                item.get("responsibilities") or "",
                item.get("raw_text") or "",
            ))
            count += 1
        con.commit()
        return count
    finally:
        con.close()


def fetch_listings(channel_key: str | None = None, limit: int | None = None) -> list[dict]:
    con = connect()
    try:
        sql = """
            SELECT l.*, p.channel_key, p.channel_id
            FROM listings l
            JOIN posts p ON l.post_id = p.id
        """
        params: list = []
        if channel_key:
            sql += " WHERE p.channel_key = ?"
            params.append(channel_key)
        sql += " ORDER BY l.posted_at DESC, l.id DESC"
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        rows = con.execute(sql, params).fetchall()
        return [row_to_listing(row) for row in rows]
    finally:
        con.close()


def backfill_channel_keys(default_key: str) -> int:
    con = connect()
    try:
        cur = con.execute(
            "UPDATE posts SET channel_key=? WHERE channel_key IS NULL OR channel_key=''",
            (default_key,),
        )
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def fetch_posts_for_reparse() -> list[sqlite3.Row]:
    con = connect()
    try:
        return con.execute(
            "SELECT id, message_id, posted_at, text FROM posts ORDER BY posted_at DESC"
        ).fetchall()
    finally:
        con.close()


def delete_oldest_posts(channel_key: str, limit: int = 100) -> int:
    con = connect()
    try:
        rows = con.execute(
            """
            SELECT id FROM posts
            WHERE channel_key=?
            ORDER BY posted_at ASC, id ASC
            LIMIT ?
            """,
            (channel_key, int(limit)),
        ).fetchall()
        ids = [row["id"] for row in rows]
        if not ids:
            return 0
        placeholders = ",".join("?" * len(ids))
        con.execute(f"DELETE FROM listings WHERE post_id IN ({placeholders})", ids)
        cur = con.execute(f"DELETE FROM posts WHERE id IN ({placeholders})", ids)
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def get_post_id(channel_id: str, message_id: int) -> int | None:
    con = connect()
    try:
        row = con.execute(
            "SELECT id FROM posts WHERE channel_id=? AND message_id=?",
            (channel_id, message_id),
        ).fetchone()
        return row["id"] if row else None
    finally:
        con.close()


def row_to_media(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "channel_key": row["channel_key"],
        "channel_id": row["channel_id"],
        "message_id": row["message_id"],
        "kind": row["kind"],
        "filename": row["filename"],
        "mime_type": row["mime_type"],
        "size": row["size"],
        "caption": row["caption"],
        "posted_at": row["posted_at"],
        "local_path": row["local_path"],
        "status": row["status"],
        "error_text": row["error_text"],
    }


def upsert_media_item(data: dict) -> int | None:
    con = connect()
    try:
        con.execute("""
            INSERT INTO media_items
            (channel_key, channel_id, message_id, kind, filename, mime_type,
             size, caption, posted_at, local_path, status, error_text)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(channel_key, message_id) DO UPDATE SET
                channel_id=excluded.channel_id,
                kind=excluded.kind,
                mime_type=excluded.mime_type,
                size=excluded.size,
                caption=excluded.caption,
                posted_at=excluded.posted_at,
                filename=CASE
                    WHEN media_items.status='downloaded' THEN media_items.filename
                    ELSE excluded.filename
                END
        """, (
            data["channel_key"],
            data.get("channel_id"),
            data["message_id"],
            data["kind"],
            data.get("filename"),
            data.get("mime_type"),
            data.get("size"),
            data.get("caption") or "",
            data.get("posted_at"),
            data.get("local_path"),
            data.get("status") or "indexed",
            data.get("error_text"),
        ))
        con.commit()
        row = con.execute(
            "SELECT id FROM media_items WHERE channel_key=? AND message_id=?",
            (data["channel_key"], data["message_id"]),
        ).fetchone()
        return row["id"] if row else None
    finally:
        con.close()


def fetch_media_items(
    channel_key: str,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict]:
    con = connect()
    try:
        sql = "SELECT * FROM media_items WHERE channel_key=?"
        params: list = [channel_key]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY posted_at DESC, message_id DESC"
        rows = con.execute(sql, params).fetchall()
        return [row_to_media(row) for row in rows]
    finally:
        con.close()


def get_media_item(item_id: int) -> dict | None:
    con = connect()
    try:
        row = con.execute("SELECT * FROM media_items WHERE id=?", (item_id,)).fetchone()
        return row_to_media(row) if row else None
    finally:
        con.close()


def mark_media_downloaded(item_id: int, local_path: str) -> None:
    con = connect()
    try:
        con.execute(
            "UPDATE media_items SET status='downloaded', local_path=?, error_text=NULL WHERE id=?",
            (local_path, item_id),
        )
        con.commit()
    finally:
        con.close()


def mark_media_error(item_id: int, error_text: str) -> None:
    con = connect()
    try:
        con.execute(
            "UPDATE media_items SET status='error', error_text=? WHERE id=?",
            (error_text, item_id),
        )
        con.commit()
    finally:
        con.close()


def media_stats(channel_key: str) -> dict:
    con = connect()
    try:
        total = con.execute(
            "SELECT COUNT(*) FROM media_items WHERE channel_key=?",
            (channel_key,),
        ).fetchone()[0]
        downloaded = con.execute(
            "SELECT COUNT(*) FROM media_items WHERE channel_key=? AND status='downloaded'",
            (channel_key,),
        ).fetchone()[0]
        errors = con.execute(
            "SELECT COUNT(*) FROM media_items WHERE channel_key=? AND status='error'",
            (channel_key,),
        ).fetchone()[0]
        kinds = {
            row["kind"]: row["n"]
            for row in con.execute(
                "SELECT kind, COUNT(*) AS n FROM media_items WHERE channel_key=? GROUP BY kind",
                (channel_key,),
            )
        }
        return {
            "total": total,
            "downloaded": downloaded,
            "pending": max(total - downloaded - errors, 0),
            "errors": errors,
            "videos": kinds.get("video", 0),
            "pdfs": kinds.get("pdf", 0),
            "photos": kinds.get("photo", 0),
            "other": kinds.get("other", 0),
        }
    finally:
        con.close()
