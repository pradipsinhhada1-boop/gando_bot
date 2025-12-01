"""
PostgreSQL migration to add duration and file_size to listings table if missing.

Note: 003_add_preview_fileid.py also adds these columns, so this migration is
effectively a safety net to ensure they exist.
"""

async def upgrade(conn):
    # conn is an asyncpg.Connection
    rows = await conn.fetch("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'listings';
    """)
    existing = {r["column_name"] for r in rows}

    alters = []
    if "duration" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN duration INTEGER;")   # seconds
    if "file_size" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN file_size BIGINT;")   # bytes

    if not alters:
        return

    try:
        for sql in alters:
            await conn.execute(sql)
    except Exception as exc:
        raise RuntimeError(f"Failed to add duration/file_size columns: {exc}") from exc


async def downgrade(conn):
    # no-op: we don't drop columns in this migration
    return
