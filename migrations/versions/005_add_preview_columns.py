"""
PostgreSQL migration to add preview-related columns to listings table if missing.

Adds:
 - from_chat_id_channel_preview   BIGINT (Telegram chat ids are numeric)
 - message_id_channel_preview     BIGINT
 - preview_upload_file_id         TEXT

Downgrade is a no-op (we do not drop columns in migrations).
"""

async def upgrade(conn):
    # conn is asyncpg.Connection
    rows = await conn.fetch("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = 'listings';
    """)
    existing = {r["column_name"] for r in rows}

    alters = []
    if "from_chat_id_channel_preview" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN from_chat_id_channel_preview BIGINT;")
    if "message_id_channel_preview" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN message_id_channel_preview BIGINT;")
    if "preview_upload_file_id" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN preview_upload_file_id TEXT;")

    if not alters:
        return  # nothing to do

    try:
        for sql in alters:
            await conn.execute(sql)
    except Exception as exc:
        raise RuntimeError(f"Failed to add preview-related columns: {exc}") from exc


async def downgrade(conn):
    # Not implemented (we do not drop columns in PG schema migrations)
    return
