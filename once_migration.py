# fill_listing_titles.py
import asyncio
import aiosqlite
from pathlib import Path
import shutil
from datetime import datetime
from decimal import Decimal

# Adjust DB_PATH if needed
DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"
BACKUP_DIR = Path(DATA_DIR) / "backups"
# optional: limit number of rows to process per album in one run (None => all)
PER_ALBUM_LIMIT = None

async def ensure_album_seq_column():
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        try:
            await conn.execute("ALTER TABLE listings ADD COLUMN album_seq INTEGER")
            print("[MIGRATE] Added column 'album_seq'")
        except Exception as e:
            # most likely "duplicate column name" — ignore
            if "duplicate column name" in str(e).lower() or "already exists" in str(e).lower():
                print("[MIGRATE] Column 'album_seq' already exists, skipping")
            else:
                print("[MIGRATE] ALTER TABLE album_seq raised:", e)
        await conn.commit()

async def get_albums_with_pending():
    """
    Return list of album names that have rows with title='listing' (case-insensitive)
    and non-empty album.
    """
    q = """
    SELECT DISTINCT album FROM listings
    WHERE (LOWER(COALESCE(title,'')) = 'listing')
      AND album IS NOT NULL AND TRIM(album) != ''
    """
    albums = []
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(q) as cur:
            async for r in cur:
                albums.append(r["album"])
    return albums

async def get_max_album_seq(album_name):
    q = "SELECT MAX(COALESCE(album_seq,0)) AS maxseq FROM listings WHERE album = ?"
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        async with conn.execute(q, (album_name,)) as cur:
            row = await cur.fetchone()
            if not row:
                return 0
            return int(row[0] or 0)

async def get_pending_rows_for_album(album_name):
    """
    Return rows needing assignment for this album ordered by created_at asc (oldest first).
    Only rows whose title equals 'listing' (case-insensitive) and album_seq is NULL/empty are returned.
    """
    q = """
    SELECT listing_id, title, album, created_at
    FROM listings
    WHERE (LOWER(COALESCE(title,'')) = 'listing')
      AND album = ?
      AND (album_seq IS NULL OR TRIM(COALESCE(album_seq,'')) = '')
    ORDER BY created_at ASC
    """
    rows = []
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(q, (album_name,)) as cur:
            async for r in cur:
                rows.append(dict(r))
    return rows

async def update_listing_title_and_seq(listing_id, new_title, seq):
    q = "UPDATE listings SET title = ?, album_seq = ? WHERE listing_id = ?"
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        await conn.execute(q, (new_title, seq, listing_id))
        await conn.commit()

async def backup_db():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    bk = BACKUP_DIR / f"gando.db.backup.{ts}"
    shutil.copy2(DB_PATH, bk)
    print(f"[MIGRATE] Created DB backup: {bk}")
    return bk

async def main():
    if not DB_PATH.exists():
        print(f"[ERROR] DB not found at {DB_PATH}. Abort.")
        return

    # 1) backup
    await backup_db()

    # 2) ensure album_seq column
    await ensure_album_seq_column()

    # 3) gather albums to process
    albums = await get_albums_with_pending()
    if not albums:
        print("[MIGRATE] No albums with title='listing' found. Nothing to do.")
        return

    total_updated = 0
    for album in albums:
        print(f"[MIGRATE] Processing album: {album!r}")
        max_seq = await get_max_album_seq(album)
        pending_rows = await get_pending_rows_for_album(album)
        if not pending_rows:
            print(f"[MIGRATE]   No pending rows for album {album!r}")
            continue

        # Optionally limit
        if PER_ALBUM_LIMIT is not None:
            pending_rows = pending_rows[:PER_ALBUM_LIMIT]

        for r in pending_rows:
            max_seq += 1
            new_title = f"{album}_{max_seq}"
            await update_listing_title_and_seq(r["listing_id"], new_title, max_seq)
            total_updated += 1
            if total_updated % 50 == 0:
                print(f"[MIGRATE]   Updated {total_updated} rows so far...")

        print(f"[MIGRATE]   Assigned {len(pending_rows)} titles for album {album!r} (next seq will be {max_seq+1})")

    print(f"[MIGRATE] Completed. Total rows updated: {total_updated}")

if __name__ == "__main__":
    asyncio.run(main())
