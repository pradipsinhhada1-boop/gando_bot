# gando/storage_sql.py
import sqlite3
import uuid
from datetime import datetime
from decimal import Decimal
from typing import List, Dict, Tuple
from pathlib import Path

DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"

def _conn():
    return sqlite3.connect(str(DB_PATH), timeout=30)

# ensure DB already created by migration; call ensure_db_and_migrate() if needed.

def get_listing_by_id(listing_id: str) -> Dict:
    conn = _conn()
    c = conn.cursor()
    c.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return None
    cols = [d[0] for d in c.description]
    d = dict(zip(cols, row))
    # convert price to Decimal
    d["price"] = Decimal(d.get("price") or "0")
    conn.close()
    return d

def read_listings_page(
    offset: int = 0,
    limit: int = 50,
    album: str | None = None,
    seller_appid: str | None = None,
    status: str | None = None,
) -> tuple[list[dict], int]:

    """
    Return (rows, total_pages) for a simple page. total_pages computed using page size.
    """
    conn = _conn()
    c = conn.cursor()
    where = []
    params = []
    if album is not None:
        where.append("album = ?")
        params.append(album)
    if seller_appid is not None:
        where.append("appid_2 = ?")
        params.append(seller_appid)
    if status is not None:
        where.append("status = ?")
        params.append(status)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    # count
    c.execute("SELECT COUNT(1) FROM listings" + where_sql, params)
    total = c.fetchone()[0]
    PAGE_SIZE = limit
    total_pages = (total + PAGE_SIZE - 1) // PAGE_SIZE if PAGE_SIZE else 1
    c.execute("SELECT * FROM listings " + where_sql + " ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset])
    rows = c.fetchall()
    cols = [d[0] for d in c.description]
    results = []
    for r in rows:
        d = dict(zip(cols, r))
        d["price"] = Decimal(d.get("price") or "0")
        results.append(d)
    conn.close()
    return results, total_pages

def update_listing_by_id_sql(listing_id: str, **fields) -> bool:
    if not fields:
        return False
    conn = _conn()
    c = conn.cursor()
    cols = []
    vals = []
    for k, v in fields.items():
        if k == "price":
            vals.append(str(v))
        else:
            vals.append(v)
        cols.append(f"{k} = ?")
    vals.append(listing_id)
    sql = f"UPDATE listings SET {', '.join(cols)} WHERE listing_id = ?"
    c.execute(sql, vals)
    conn.commit()
    ok = c.rowcount > 0
    conn.close()
    return ok

def next_album_seq(album_name: str) -> int:
    conn = _conn()
    c = conn.cursor()
    c.execute("SELECT COALESCE(MAX(album_seq),0) FROM listings WHERE album = ?", (album_name,))
    cur = c.fetchone()
    conn.close()
    return (cur[0] or 0) + 1

def add_listing_sql(
    seller_id,
    title,
    album,
    price,
    file_id="",
    file_type="",
    file_text="",
    from_chat_id_user="",
    message_id_user="",
    status="pending",
    appid_1="",
    appid_2="",
):
    conn = _conn()
    c = conn.cursor()
    lid = str(uuid.uuid4())[:8]
    created_at = datetime.utcnow().isoformat()

    seq = None
    if (title or "").strip().lower() == "listing" and album:
        seq = next_album_seq(album)
        title = f"{album}_{seq}"

    c.execute("""
      INSERT INTO listings (
        listing_id, seller_id, appid_1, appid_2, title, album, price,
        file_id, file_type, file_text, from_chat_id_user, message_id_user,
        from_chat_id_channel, message_id_channel, created_at, status, album_seq
      ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        lid, str(seller_id), appid_1 or "", appid_2 or "", title or "", album or "", str(price or "0"),
        file_id or "", file_type or "", file_text or "",
        from_chat_id_user or "", message_id_user or "",
        "", "", created_at, status or "pending", seq
    ))
    conn.commit()
    conn.close()
    return lid
