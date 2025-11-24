# migrations/versions/003_add_preview_fileid.py
"""
Safe aiosqlite migration to add preview_file_id, duration and file_size to listings table if missing.
"""

async def upgrade(conn):
    # get existing columns
    cur = await conn.execute("PRAGMA table_info(listings);")
    rows = await cur.fetchall()
    existing = [r[1] for r in rows]

    # prepare ALTERs only for columns that are missing
    alters = []
    if "preview_file_id" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN preview_file_id TEXT;")
    if "duration" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN duration INTEGER;")   # seconds
    if "file_size" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN file_size INTEGER;")  # bytes

    if not alters:
        return

    try:
        for sql in alters:
            await conn.execute(sql)
        await conn.commit()
    except Exception as exc:
        # raise so migration runner logs the failure and you can inspect DB
        raise RuntimeError(f"Failed to add listing columns: {exc}") from exc


async def downgrade(conn):
    """
    Downgrade is a no-op because SQLite does not support DROP COLUMN directly.
    If you truly need to remove these columns you'd need to recreate the table
    (copy to temp table without columns, drop, recreate, copy back) — avoid in migrations here.
    """
    return
