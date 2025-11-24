# backfill_media_columns.py
import asyncio
import aiosqlite
from pathlib import Path
from aiogram import Bot

DB_PATH = Path("gando") / "gando.db"

async def _try_get_file_info(bot: Bot, file_id: str):
    """
    Try to get File object for file_id using bot.get_file.
    Returns dict: {"file_size": int or None, "file_unique": ..., "ok": True/False}
    """
    if not file_id:
        return {"file_size": None, "ok": False}
    try:
        # aiogram/telegram Bot API: get_file(file_id) returns a File object with file_size
        f = await bot.get_file(file_id)
        fs = getattr(f, "file_size", None)
        return {"file_size": int(fs) if fs is not None else None, "ok": True}
    except Exception:
        return {"file_size": None, "ok": False}

async def _try_fetch_message(bot: Bot, chat_id: str, message_id: str):
    """
    Try to fetch a message object from Telegram. This is best-effort and may fail
    depending on bot permissions. We attempt bot.get_chat and bot.get_message patterns.
    Returns the Message-like object, or None.
    """
    if not chat_id or not message_id:
        return None
    try:
        # aiogram does not provide a universal 'get_message' in all versions;
        # but many wrappers allow bot.get_messages or bot.get_chat(...).get_message.
        # We try a few possibilities while swallowing exceptions.
        mid = int(message_id)
        cid = int(chat_id)
    except Exception:
        # invalid ids
        return None

    # Try to use Bot.get_chat_member as a simple test then try to copy message via get_chat?
    # The Bot API doesn't expose an official getMessage; many libraries implement get_messages
    # only for userbots. We'll try bot.get_chat(chat_id) + bot.get_message if available.
    try:
        # Try attribute lookup for get_message-like function (best-effort)
        if hasattr(bot, "get_message"):
            return await bot.get_message(chat_id=cid, message_id=mid)
        if hasattr(bot, "get_messages"):
            # some wrappers use get_messages(chat_id, [ids]) -> list
            res = await bot.get_messages(chat_id=cid, message_ids=[mid])
            return res[0] if res else None
    except Exception:
        pass

    # Fallback: try to copy_message to ourself (if storage channel message is public to bot),
    # then inspect returned "copied" message object. This requires the bot to be allowed to copy.
    try:
        # create a temp chat by copying to the bot's own chat (bot cannot message itself normally),
        # so this is likely to fail in many setups; we include as last resort and catch exceptions.
        # NOTE: this block may be removed if you don't want copy attempts.
        copied = await bot.copy_message(
            chat_id=cid,  # try copying within same chat (no-op) - this will likely raise
            from_chat_id=cid,
            message_id=mid,
        )
        return copied  # may be an object containing media metadata
    except Exception:
        return None

async def backfill_media_columns(bot: Bot, limit: int = 0):
    """
    One-time run helper to backfill preview_file_id, duration, file_size.

    - bot: aiogram.Bot instance (must be created by caller)
    - limit: optional int to limit number of rows processed (0 = no limit)
    Returns a dict summarizing updates: {"updated": [...], "skipped": [...], "errors": [...]}
    """
    updated = []
    skipped = []
    errors = []

    async with aiosqlite.connect(str(DB_PATH)) as conn:
        conn.row_factory = aiosqlite.Row
        # select rows missing any of the three columns or empty strings
        async with conn.execute(
            "SELECT listing_id, file_id, preview_file_id, duration, file_size, from_chat_id_channel, message_id_channel, from_chat_id_user, message_id_user FROM listings"
        ) as cur:
            rows = []
            async for r in cur:
                rows.append(dict(r))
        # optionally limit
        if limit and limit > 0:
            rows = rows[:limit]

        for row in rows:
            lid = row.get("listing_id")
            need_preview = not row.get("preview_file_id")
            need_duration = row.get("duration") in (None, "", "NULL")
            need_filesize = row.get("file_size") in (None, "", "NULL")

            # if none needed, skip
            if not (need_preview or need_duration or need_filesize):
                skipped.append(lid)
                continue

            file_id = row.get("file_id") or ""
            updated_values = {}
            try:
                # 1) If file_size missing and we have file_id -> use get_file(file_id)
                if need_filesize and file_id:
                    try:
                        finfo = await _try_get_file_info(bot, file_id)
                        if finfo.get("ok") and finfo.get("file_size") is not None:
                            updated_values["file_size"] = finfo["file_size"]
                    except Exception as e:
                        # ignore per-row errors, record and continue
                        errors.append((lid, "get_file_failed", str(e)))

                # 2) If preview or duration missing, try to fetch message from storage channel (preferred)
                msg = None
                # prefer channel-copied message (more likely bot can access it)
                if row.get("from_chat_id_channel") and row.get("message_id_channel"):
                    msg = await _try_fetch_message(bot, row.get("from_chat_id_channel"), row.get("message_id_channel"))
                # fall back to original user message (may not be accessible)
                if msg is None and row.get("from_chat_id_user") and row.get("message_id_user"):
                    msg = await _try_fetch_message(bot, row.get("from_chat_id_user"), row.get("message_id_user"))

                if msg:
                    # message object shapes differ across libraries / API wrappers; use getattr/get
                    # Look for common media attributes and thumbs
                    # duration: video.duration, audio.duration, voice.duration, animation.duration, video_note.duration
                    dur = None
                    for key in ("video", "audio", "voice", "animation", "video_note"):
                        part = getattr(msg, key, None) if hasattr(msg, key) else (msg.get(key) if isinstance(msg, dict) else None)
                        if part:
                            dur = getattr(part, "duration", None) if hasattr(part, "duration") else (part.get("duration") if isinstance(part, dict) else None)
                            if dur is not None:
                                break
                    if need_duration and dur is not None:
                        try:
                            updated_values["duration"] = int(dur)
                        except Exception:
                            pass

                    # preview_file_id: try msg.photo, msg.video.thumbnail, msg.document.thumb, etc.
                    if need_preview:
                        preview = None
                        # photos: msg.photo is a list -> choose smallest or largest? choose first as preview
                        p = getattr(msg, "photo", None) if hasattr(msg, "photo") else (msg.get("photo") if isinstance(msg, dict) else None)
                        if p:
                            # list-like or dict
                            if isinstance(p, (list, tuple)) and len(p) > 0:
                                first = p[0]
                                preview = getattr(first, "file_id", None) or (first.get("file_id") if isinstance(first, dict) else None)
                            else:
                                # single PhotoSize-like
                                preview = getattr(p, "file_id", None) or (p.get("file_id") if isinstance(p, dict) else None)

                        # video thumbnail
                        if not preview:
                            vid = getattr(msg, "video", None) if hasattr(msg, "video") else (msg.get("video") if isinstance(msg, dict) else None)
                            if vid:
                                thumb = getattr(vid, "thumbnail", None) or getattr(vid, "thumb", None) or (vid.get("thumbnail") if isinstance(vid, dict) else None)
                                if thumb:
                                    if hasattr(thumb, "file_id"):
                                        preview = thumb.file_id
                                    elif isinstance(thumb, (list, tuple)) and thumb:
                                        preview = getattr(thumb[-1], "file_id", None) or (thumb[-1].get("file_id") if isinstance(thumb[-1], dict) else None)
                                    elif isinstance(thumb, dict):
                                        preview = thumb.get("file_id")

                        # document thumb
                        if not preview:
                            doc = getattr(msg, "document", None) if hasattr(msg, "document") else (msg.get("document") if isinstance(msg, dict) else None)
                            if doc:
                                thumb = getattr(doc, "thumb", None) or (doc.get("thumb") if isinstance(doc, dict) else None)
                                if thumb and hasattr(thumb, "file_id"):
                                    preview = thumb.file_id
                                elif isinstance(thumb, dict):
                                    preview = thumb.get("file_id")

                        if preview:
                            updated_values["preview_file_id"] = str(preview)

                # apply update if we discovered values
                if updated_values:
                    # build update SQL and params
                    set_cols = []
                    params = []
                    for k, v in updated_values.items():
                        set_cols.append(f"{k} = ?")
                        params.append(v)
                    params.append(lid)
                    sql = f"UPDATE listings SET {', '.join(set_cols)} WHERE listing_id = ?"
                    await conn.execute(sql, params)
                    await conn.commit()
                    updated.append((lid, updated_values))
                else:
                    skipped.append(lid)

            except Exception as e:
                errors.append((lid, str(e)))

    return {"updated": updated, "skipped": skipped, "errors": errors}


# Example runner:
# import os
# from aiogram import Bot
# asyncio.run(backfill_media_columns(Bot(token=os.environ["BOT_TOKEN"])))
import os, asyncio
from aiogram import Bot
BOT_TOKEN = os.environ.get("BOT_TOKEN") or "8044710939:AAHEO-MQGJiDixqyJdENLlPEQNz6fzjFRFA"
bot = Bot(token=BOT_TOKEN)
res = asyncio.run(backfill_media_columns(bot, limit=0))
print("Done:", res)
