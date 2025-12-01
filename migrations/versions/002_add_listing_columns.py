"""
PostgreSQL migration to add album_seq, last_error, retries to listings table
only if they do not already exist.
"""

async def upgrade(conn):
    # Fetch existing columns from Postgres catalog
    rows = await conn.fetch("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'listings';
    """)
    existing = {r['column_name'] for r in rows}

    stmts = []

    if "album_seq" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN album_seq INTEGER;")

    if "last_error" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN last_error TEXT;")

    if "retries" not in existing:
        stmts.append("ALTER TABLE listings ADD COLUMN retries INTEGER DEFAULT 0;")

    # Apply ALTER TABLE statements one by one
    for sql in stmts:
        try:
            await conn.execute(sql)
        except Exception as exc:
            raise RuntimeError(f"Migration failed executing '{sql}': {exc}") from exc
