"""
Safe aiosqlite migration to add preview-related columns to listings table if missing.

Adds:
 - from_chat_id_channel_preview  TEXT
 - message_id_channel_preview    TEXT
 - preview_upload_file_id        TEXT

Downgrade is a no-op because dropping columns in SQLite requires table recreation.
"""

async def upgrade(conn):
    cur = await conn.execute("PRAGMA table_info(listings);")
    rows = await cur.fetchall()
    existing = [r[1] for r in rows]

    alters = []
    if "from_chat_id_channel_preview" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN from_chat_id_channel_preview TEXT;")
    if "message_id_channel_preview" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN message_id_channel_preview TEXT;")
    if "preview_upload_file_id" not in existing:
        alters.append("ALTER TABLE listings ADD COLUMN preview_upload_file_id TEXT;")

    if not alters:
        return

    try:
        for sql in alters:
            await conn.execute(sql)
        await conn.commit()
    except Exception as exc:
        raise RuntimeError(f"Failed to add preview columns to listings: {exc}") from exc


async def downgrade(conn):
    # no-op: dropping columns in SQLite is non-trivial (requires table recreate)
    return
