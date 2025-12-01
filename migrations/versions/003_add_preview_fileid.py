"""
PostgreSQL migration to add preview_file_id, duration and file_size
to listings table if missing.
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
    if "preview_file_id" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN preview_file_id TEXT;")
    if "duration" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN duration INTEGER;")  # seconds
    if "file_size" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN file_size BIGINT;")  # bytes

    if not alters:
        return

    try:
        for sql in alters:
            await conn.execute(sql)
    except Exception as exc:
        raise RuntimeError(f"Failed to add listing columns: {exc}") from exc


async def downgrade(conn):
    """
    Downgrade is a no-op here.
    If you really want to remove columns in Postgres, you can:
      ALTER TABLE listings DROP COLUMN preview_file_id, ...
    but we avoid destructive downgrades in this migration.
    """
    return
