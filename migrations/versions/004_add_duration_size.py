# migrations/versions/004_add_duration_file_size.py
"""
Safe aiosqlite migration to add preview_file_id, duration and file_size to listings table if missing.
"""

async def upgrade(conn):
    cur = await conn.execute("PRAGMA table_info(listings);")
    rows = await cur.fetchall()
    existing = [r[1] for r in rows]

    alters = []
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
        raise RuntimeError(f"Failed to add listing columns: {exc}") from exc


async def downgrade(conn):
    # no-op: dropping columns in SQLite is non-trivial (requires table recreate)
    return
