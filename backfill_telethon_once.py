"""
Telethon backfill script for listings:
- fills duration (seconds) and file_size (bytes) when missing.
- when a thumbnail/photo is found, uploads a small preview image to STORAGE_CHANNEL_ID
  and writes a stable reference into preview_file_id as: "channel_msg:<chat_id>:<message_id>"

Run with:
    export API_ID=...        (or set on Windows)
    export API_HASH=...
    export SESSION_NAME=telethon_session
    export STORAGE_CHANNEL_ID=-1001234567890
    python telethon_backfill_preview.py

Make backup of gando/gando.db before running.
"""
import os
import asyncio
import aiosqlite
import tempfile
from pathlib import Path
from telethon import TelegramClient, types, errors
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument
from telethon.tl.types import DocumentAttributeVideo, DocumentAttributeAudio
from telethon.tl.types import PhotoSize, Photo

# config
DATA_DIR = Path("gando")
DB_PATH = DATA_DIR / "gando.db"
API_ID = int("27708647")
API_HASH = str("6b6ffb12d92f47d94a0a95ab7ac31824")
SESSION_NAME = os.environ.get("SESSION_NAME", "telethon_backfill")
STORAGE_CHANNEL_ID = "-1003057086962"  # must be int, channel chat id (negative for channels)

# safety
BATCH_SIZE = 50            # how many rows to process per run loop (adjust)
SLEEP_BETWEEN = 0.25       # polite pause between network ops (seconds)


def _choose_preview_photo_from_msg(msg):
    """
    Return (has_preview_bool, telethon_media, smallest_photo_bytes) where telethon_media is
    Message.media (Photo or Document). We don't return "file id" because the bot needs bot-file-id;
    instead we will download the smallest thumb locally then upload it to STORAGE_CHANNEL_ID.
    """
    if not msg or not getattr(msg, "media", None):
        return False, None
    m = msg.media
    # photo messages
    if isinstance(m, MessageMediaPhoto) or isinstance(m.photo, Photo) if hasattr(m, "photo") else False:
        return True, m, "photo"
    # document may contain thumbnails (video/document)
    if isinstance(m, MessageMediaDocument) or getattr(m, "document", None):
        return True, m, "document"
    return False, None, None


async def backfill_all(client: TelegramClient, limit=0):
    """
    Main backfill runner. Returns summary dict.
    """
    updated = []
    skipped = []
    errors = []

    # ensure DB exists
    if not DB_PATH.exists():
        raise RuntimeError("DB not found: " + str(DB_PATH))

    async with aiosqlite.connect(str(DB_PATH)) as conn:
        conn.row_factory = aiosqlite.Row
        # fetch candidate rows (missing preview or duration or file_size)
        q = """
            SELECT listing_id, file_id, preview_file_id, duration, file_size,
                   from_chat_id_channel, message_id_channel,
                   from_chat_id_user, message_id_user
            FROM listings
            """
        async with conn.execute(q) as cur:
            rows = [dict(r) async for r in cur]

        # optional limiting
        if limit and limit > 0:
            rows = rows[:limit]

        # filter rows that need any work
        candidates = []
        for r in rows:
            need_preview = not (r.get("preview_file_id"))
            need_duration = r.get("duration") in (None, "", "NULL")
            need_filesize = r.get("file_size") in (None, "", "NULL")
            if need_preview or need_duration or need_filesize:
                candidates.append(r)

        print(f"[BACKFILL] {len(candidates)} candidate rows")

        # process in batches
        for idx, row in enumerate(candidates, start=1):
            lid = row["listing_id"]
            try:
                # prefer channel-copied message (bot/storage)
                msg = None
                # Try fetch from channel copy if present
                if row.get("from_chat_id_channel") and row.get("message_id_channel"):
                    try:
                        chat_id = int(row.get("from_chat_id_channel"))
                        mid = int(row.get("message_id_channel"))
                        msg = await client.get_messages(chat_id, ids=mid)
                    except Exception:
                        msg = None
                # fallback to user message
                if msg is None and row.get("from_chat_id_user") and row.get("message_id_user"):
                    try:
                        chat_id = int(row.get("from_chat_id_user"))
                        mid = int(row.get("message_id_user"))
                        msg = await client.get_messages(chat_id, ids=mid)
                    except Exception:
                        msg = None

                # Try to extract duration & file_size
                updated_values = {}
                if msg:
                    # Telethon returns Message or list; ensure single
                    if isinstance(msg, (list, tuple)):
                        msg = msg[0] if msg else None

                    # document-based file_size and attributes
                    doc = getattr(msg, "document", None)
                    photo = getattr(msg, "photo", None)
                    # file_size
                    if doc is not None and (row.get("file_size") in (None, "", "NULL")):
                        try:
                            fs = int(getattr(doc, "size", None) or 0)
                            if fs:
                                updated_values["file_size"] = fs
                        except Exception:
                            pass
                    elif photo is not None and (row.get("file_size") in (None, "", "NULL")):
                        # pick a size (largest available)
                        try:
                            sizes = getattr(photo, "sizes", None) or []
                            if sizes:
                                # sizes are PhotoSize; choose last (largest)
                                last = sizes[-1]
                                fs = getattr(last, "size", None) or getattr(last, "bytes", None)
                                if fs:
                                    updated_values["file_size"] = int(fs)
                        except Exception:
                            pass

                    # duration: look for video/audio attributes in document attributes
                    if doc is not None and (row.get("duration") in (None, "", "NULL")):
                        try:
                            attrs = getattr(doc, "attributes", []) or []
                            for a in attrs:
                                if isinstance(a, DocumentAttributeVideo) or isinstance(a, DocumentAttributeAudio):
                                    dur = getattr(a, "duration", None)
                                    if dur:
                                        updated_values["duration"] = int(dur)
                                        break
                        except Exception:
                            pass

                # PREVIEW: if preview missing, attempt to find a photo/thumb and upload a small preview to storage channel
                if not row.get("preview_file_id"):
                    # find message again if not found
                    if not msg:
                        # re-attempt with whichever ids exist
                        try:
                            if row.get("from_chat_id_channel") and row.get("message_id_channel"):
                                msg = await client.get_messages(int(row.get("from_chat_id_channel")), ids=int(row.get("message_id_channel")))
                            elif row.get("from_chat_id_user") and row.get("message_id_user"):
                                msg = await client.get_messages(int(row.get("from_chat_id_user")), ids=int(row.get("message_id_user")))
                        except Exception:
                            msg = None

                    if msg:
                        # find best thumbnail: photos or document.thumbs
                        # For photos: download small size; for documents/videos: download thumb if present
                        got_preview = False
                        # ensure single message
                        if isinstance(msg, (list, tuple)):
                            msg = msg[0] if msg else None
                        if msg:
                            # If message has photo
                            if getattr(msg, "photo", None):
                                try:
                                    # download a small variant: use `thumb` arg to telethon.download_media? Telethon downloads best by default but we can request bytes for a specific size
                                    with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tf:
                                        tmp_path = tf.name
                                    # choose smallest available size for preview to save bandwidth
                                    photo = msg.photo
                                    sizes = getattr(photo, "sizes", []) or []
                                    if sizes:
                                        # try to download the smallest size available
                                        smallest = sizes[0]
                                        await client.download_media(smallest, file=tmp_path)
                                    else:
                                        await client.download_media(msg, file=tmp_path)
                                    # upload this preview to STORAGE_CHANNEL_ID
                                    sent = await client.send_file(STORAGE_CHANNEL_ID, tmp_path, force_document=False)
                                    # sent is Message; record its chat_id and message_id
                                    if sent:
                                        preview_ref = f"channel_msg:{STORAGE_CHANNEL_ID}:{sent.id}"
                                        updated_values["preview_file_id"] = preview_ref
                                        got_preview = True
                                except Exception:
                                    got_preview = False

                            # If message has document (video) and it also has thumbs
                            if (not got_preview) and getattr(msg, "document", None):
                                doc = msg.document
                                thumbs = getattr(doc, "thumbs", None) or getattr(doc, "attributes", None)
                                # Telethon's Document may have attributes or 'thumbs' depending on server
                                # try to download the first available thumbnail via download_media
                                try:
                                    with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tf:
                                        tmp_path = tf.name
                                    # download media's thumbnail (telethon will pick thumbnail if we specify msg)
                                    await client.download_media(msg, file=tmp_path)
                                    sent = await client.send_file(STORAGE_CHANNEL_ID, tmp_path, force_document=False)
                                    if sent:
                                        preview_ref = f"channel_msg:{STORAGE_CHANNEL_ID}:{sent.id}"
                                        updated_values["preview_file_id"] = preview_ref
                                        got_preview = True
                                except Exception:
                                    got_preview = False

                        # cleanup temp files left behind by downloads (best-effort)
                        try:
                            if 'tmp_path' in locals() and tmp_path and Path(tmp_path).exists():
                                Path(tmp_path).unlink(missing_ok=True)
                        except Exception:
                            pass

                # If updated_values found, write to DB
                if updated_values:
                    # Build SQL UPDATE statement
                    sets = []
                    params = []
                    for k, v in updated_values.items():
                        sets.append(f"{k} = ?")
                        params.append(v)
                    params.append(lid)
                    sql = "UPDATE listings SET " + ", ".join(sets) + " WHERE listing_id = ?"
                    await conn.execute(sql, params)
                    await conn.commit()
                    updated.append((lid, updated_values))
                else:
                    skipped.append(lid)

                # polite pause
                await asyncio.sleep(SLEEP_BETWEEN)

            except Exception as e:
                # catch errors but continue
                errors.append((lid, str(e)))
                # if DB full or disk issues happen, stop and raise to let operator inspect
                if "disk" in str(e).lower() or "full" in str(e).lower():
                    print("[BACKFILL] DB/DISK full during backfill; aborting.")
                    break

        return {"updated": updated, "skipped": skipped, "errors": errors}


async def main():
    if not API_ID or not API_HASH or not STORAGE_CHANNEL_ID:
        print("Set API_ID, API_HASH, STORAGE_CHANNEL_ID env vars.")
        return

    client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
    await client.start()
    try:
        res = await backfill_all(client, limit=0)
        print("Backfill completed. Summary:")
        print(res)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
