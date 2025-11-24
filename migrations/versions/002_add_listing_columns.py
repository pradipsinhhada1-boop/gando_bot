# migrations/versions/002_add_listing_columns.py
"""
Safe aiosqlite migration to add album_seq, last_error, retries to listings table
only if they don't already exist.
"""

async def upgrade(conn):
    """
    conn: an aiosqlite.Connection instance (awaitable operations supported).
    This function is async and will be awaited by the migration runner.
    """
    # fetch existing columns
    cur = await conn.execute("PRAGMA table_info(listings);")
    rows = await cur.fetchall()
    existing = [r[1] for r in rows]  # PRAGMA table_info returns: cid, name, type, ...

    stmts = []
    if "album_seq" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN album_seq INTEGER;")
    if "last_error" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN last_error TEXT;")
    if "retries" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN retries INTEGER DEFAULT 0;")

    if not stmts:
        # nothing to do
        return

    # apply each ALTER (wrapped in try/except to be robust)
    for s in stmts:
        try:
            await conn.execute(s)
        except Exception as exc:
            # If something odd happens, raise so the migration runner reports it.
            raise RuntimeError(f"Failed to execute '{s}': {exc}") from exc

    await conn.commit()
