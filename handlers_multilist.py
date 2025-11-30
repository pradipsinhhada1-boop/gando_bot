from aiogram import types, F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram import Bot
import os
from states import MultiListStates
# re-import any helpers we need (local imports keep files independent)
from storage import add_listing, get_user_by_id, read_listings
from config import STORAGE_CHANNEL_ID
# place near your other helpers
from typing import Optional, Dict, Any
from aiogram import types

def _safe_get(obj, attr, default=None):
    return getattr(obj, attr, default) if obj is not None else default

def extract_media_info(msg: types.Message) -> Dict[str, Any]:
    """
    Normalize useful metadata for a media message.
    Returns a dict with keys:
      - file_type (text|photo|video|document|audio|voice|animation|video_note)
      - file_id, file_unique_id, preview_file_id (thumb), file_size, mime_type, file_name
      - duration (seconds), width, height
      - caption (or text), title_hint (short)
      - from_chat_id (source chat), message_id (source id)
      - forward_from_chat_id, forward_from_message_id
      - created_at (ISO), sender_id
    """
    info = {
        "file_type": "",
        "file_id": "",
        "file_unique_id": "",
        "preview_file_id": "",
        "file_size": None,
        "mime_type": "",
        "file_name": "",
        "duration": None,
        "width": None,
        "height": None,
        "caption": "",
        "title_hint": "",
        "from_chat_id": "",
        "message_id": "",
        "forward_from_chat_id": "",
        "forward_from_message_id": "",
        "created_at": "",
        "sender_id": "",
    }

    # basics
    info["created_at"] = _safe_get(msg, "date", None).isoformat() if _safe_get(msg, "date", None) else ""
    info["sender_id"] = str(_safe_get(msg.from_user, "id", "")) if _safe_get(msg, "from_user", None) else ""
    info["from_chat_id"] = str(msg.chat.id) if _safe_get(msg, "chat", None) else ""
    info["message_id"] = str(msg.message_id) if _safe_get(msg, "message_id", None) else ""
    info["caption"] = msg.caption or (msg.text or "") or ""
    info["title_hint"] = (info["caption"][:40] + "...") if info["caption"] and len(info["caption"]) > 40 else info["caption"]

    # forwarded/original info if available
    if getattr(msg, "forward_from_chat", None) is not None and getattr(msg, "forward_from_message_id", None) is not None:
        try:
            info["forward_from_chat_id"] = str(msg.forward_from_chat.id)
        except Exception:
            info["forward_from_chat_id"] = str(msg.forward_from_chat or "")
        info["forward_from_message_id"] = str(msg.forward_from_message_id)
    elif getattr(msg, "forward_from", None) is not None:
        try:
            info["forward_from_chat_id"] = str(msg.forward_from.id)
        except Exception:
            info["forward_from_chat_id"] = str(msg.forward_from or "")
        info["forward_from_message_id"] = ""

    # choose source (if message is a reply and reply contains media, consider using reply_to_message)
    source = msg
    if getattr(msg, "reply_to_message", None):
        rt = msg.reply_to_message
        has_content = bool(rt.text or rt.caption or rt.document or rt.photo or rt.video or rt.audio or rt.voice or rt.animation or rt.video_note)
        if has_content:
            source = rt

    # now extract per-type
    # TEXT/CAPTION-only
    if getattr(source, "text", None) or (getattr(source, "caption", None) and not any([getattr(source, "document", None), getattr(source, "photo", None), getattr(source, "video", None), getattr(source, "audio", None), getattr(source, "voice", None), getattr(source, "animation", None), getattr(source, "video_note", None)])):
        info["file_type"] = "text"
        info["file_id"] = ""
        info["file_unique_id"] = ""
        info["preview_file_id"] = ""
        # caption already set

    elif getattr(source, "photo", None):
        info["file_type"] = "photo"
        try:
            # largest
            p = source.photo[-1]
            info["file_id"] = p.file_id
            info["file_unique_id"] = p.file_unique_id
            info["file_size"] = getattr(p, "file_size", None)
            info["width"] = getattr(p, "width", None)
            info["height"] = getattr(p, "height", None)
            # preview use smaller one
            small = source.photo[0]
            info["preview_file_id"] = getattr(small, "file_id", info["file_id"])
        except Exception:
            pass

    elif getattr(source, "video", None):
        v = source.video
        info["file_type"] = "video"
        info["file_id"] = getattr(v, "file_id", "") or ""
        info["file_unique_id"] = getattr(v, "file_unique_id", "") or ""
        info["file_size"] = getattr(v, "file_size", None)
        info["duration"] = getattr(v, "duration", None)
        info["width"] = getattr(v, "width", None)
        info["height"] = getattr(v, "height", None)
        info["mime_type"] = getattr(v, "mime_type", "") or ""
        # thumb / thumbnail
        thumb = getattr(v, "thumbnail", None) or getattr(v, "thumb", None)
        if thumb:
            # thumb may be PhotoSize or dict or list
            if hasattr(thumb, "file_id"):
                info["preview_file_id"] = thumb.file_id
            elif isinstance(thumb, (list, tuple)) and thumb:
                info["preview_file_id"] = getattr(thumb[-1], "file_id", "")
            elif isinstance(thumb, dict):
                info["preview_file_id"] = thumb.get("file_id") or ""
    elif getattr(source, "animation", None):
        a = source.animation
        info["file_type"] = "animation"
        info["file_id"] = getattr(a, "file_id", "") or ""
        info["file_unique_id"] = getattr(a, "file_unique_id", "") or ""
        info["file_size"] = getattr(a, "file_size", None)
        info["duration"] = getattr(a, "duration", None)
        info["width"] = getattr(a, "width", None)
        info["height"] = getattr(a, "height", None)
        thumb = getattr(a, "thumb", None)
        if thumb and hasattr(thumb, "file_id"):
            info["preview_file_id"] = thumb.file_id
    elif getattr(source, "document", None):
        d = source.document
        info["file_type"] = "document"
        info["file_id"] = getattr(d, "file_id", "") or ""
        info["file_unique_id"] = getattr(d, "file_unique_id", "") or ""
        info["file_size"] = getattr(d, "file_size", None)
        info["mime_type"] = getattr(d, "mime_type", "") or ""
        info["file_name"] = getattr(d, "file_name", "") or ""
        thumb = getattr(d, "thumb", None)
        if thumb and hasattr(thumb, "file_id"):
            info["preview_file_id"] = thumb.file_id
    elif getattr(source, "audio", None):
        a = source.audio
        info["file_type"] = "audio"
        info["file_id"] = getattr(a, "file_id", "") or ""
        info["file_unique_id"] = getattr(a, "file_unique_id", "") or ""
        info["duration"] = getattr(a, "duration", None)
        info["file_size"] = getattr(a, "file_size", None)
        info["mime_type"] = getattr(a, "mime_type", "") or ""
        info["file_name"] = getattr(a, "title", "") or ""
        thumb = getattr(a, "thumb", None)
        if thumb and hasattr(thumb, "file_id"):
            info["preview_file_id"] = thumb.file_id
    elif getattr(source, "voice", None):
        v = source.voice
        info["file_type"] = "voice"
        info["file_id"] = getattr(v, "file_id", "") or ""
        info["duration"] = getattr(v, "duration", None)
        info["file_size"] = getattr(v, "file_size", None)
        info["mime_type"] = getattr(v, "mime_type", "") or ""
    elif getattr(source, "video_note", None):
        vn = source.video_note
        info["file_type"] = "video_note"
        info["file_id"] = getattr(vn, "file_id", "") or ""
        info["duration"] = getattr(vn, "duration", None)
        info["width"] = getattr(vn, "length", None)
        info["height"] = getattr(vn, "length", None)

    # ensure all string fields are strings (avoid None when writing DB)
    for k in ["file_type","file_id","file_unique_id","preview_file_id","mime_type","file_name","caption","title_hint","from_chat_id","message_id","forward_from_chat_id","forward_from_message_id","created_at","sender_id"]:
        if info.get(k) is None:
            info[k] = ""
        else:
            # convert ints to strings only for id fields
            if k in ("from_chat_id","message_id","forward_from_chat_id","forward_from_message_id","sender_id") and info[k] != "":
                info[k] = str(info[k])

    return info
def human_filesize(n):
    if not n:
        return ""
    n = int(n)
    for unit in ['B','KB','MB','GB','TB']:
        if n < 1024:
            return f"{n}{unit}"
        n //= 1024
    return f"{n}PB"
def extract_file_info_from_message_new(msg: types.Message):
    """
    Wrapper that uses extract_media_info(msg) to produce the smaller tuple
    used by the rest of the code.

    Returns:
        (file_type, file_id, file_text, from_chat_id, message_id, title_hint, preview_file_id, duration, file_size)
    """
    # Defensive: make sure extract_media_info exists
    try:
        info = extract_media_info(msg)
    except Exception:
        # fallback to old behavior (very defensive)
        # keep a minimal safe extraction if extract_media_info not available
        source = getattr(msg, "reply_to_message", None) or msg

        # very small copy of minimal logic (safe)
        file_type = ""
        file_id = ""
        file_text = ""
        title_hint = ""
        preview_file_id = ""
        duration = None
        file_size = None

        if getattr(source, "text", None) or (getattr(source, "caption", None) and not any([
            getattr(source, "document", None),
            getattr(source, "photo", None),
            getattr(source, "video", None),
            getattr(source, "audio", None),
            getattr(source, "voice", None),
            getattr(source, "animation", None),
            getattr(source, "video_note", None),
        ])):
            file_type = "text"
            file_text = source.text or source.caption or ""
            title_hint = (file_text[:40] + "...") if file_text else ""
        elif getattr(source, "photo", None):
            file_type = "photo"
            try:
                file_id = source.photo[-1].file_id
                preview_file_id = source.photo[0].file_id if source.photo else ""
            except Exception:
                file_id = ""
        elif getattr(source, "video", None):
            file_type = "video"
            v = source.video
            file_id = getattr(v, "file_id", "") or ""
            duration = getattr(v, "duration", None)
            file_size = getattr(v, "file_size", None)
            # try to get a thumb if present
            thumb = getattr(v, "thumbnail", None) or getattr(v, "thumb", None)
            if thumb:
                if hasattr(thumb, "file_id"):
                    preview_file_id = thumb.file_id
                elif isinstance(thumb, (list, tuple)) and thumb:
                    preview_file_id = getattr(thumb[-1], "file_id", "")
                elif isinstance(thumb, dict):
                    preview_file_id = thumb.get("file_id", "")
            title_hint = (getattr(source, "caption", "") or "")[:40]
        else:
            # other types (document, audio, voice, animation) - try basic fields
            if getattr(source, "document", None):
                file_type = "document"
                d = source.document
                file_id = getattr(d, "file_id", "") or ""
                file_size = getattr(d, "file_size", None)
                title_hint = (getattr(d, "file_name", "") or "")[:40]
                thumb = getattr(d, "thumb", None)
                if thumb and hasattr(thumb, "file_id"):
                    preview_file_id = thumb.file_id
            elif getattr(source, "audio", None):
                file_type = "audio"
                a = source.audio
                file_id = getattr(a, "file_id", "") or ""
                duration = getattr(a, "duration", None)
                file_size = getattr(a, "file_size", None)
                title_hint = (getattr(source, "caption", "") or "")[:40]
            elif getattr(source, "voice", None):
                file_type = "voice"
                v = source.voice
                file_id = getattr(v, "file_id", "") or ""
                duration = getattr(v, "duration", None)
                file_size = getattr(v, "file_size", None)
                title_hint = (getattr(source, "caption", "") or "")[:40]
            elif getattr(source, "animation", None):
                file_type = "animation"
                a = source.animation
                file_id = getattr(a, "file_id", "") or ""
                duration = getattr(a, "duration", None)
                file_size = getattr(a, "file_size", None)
                thumb = getattr(a, "thumb", None)
                if thumb and hasattr(thumb, "file_id"):
                    preview_file_id = thumb.file_id
            elif getattr(source, "video_note", None):
                file_type = "video_note"
                vn = source.video_note
                file_id = getattr(vn, "file_id", "") or ""
                duration = getattr(vn, "duration", None)
                # video_note length stored in 'length' for size dims; file_size may not be present
                file_size = getattr(vn, "file_size", None)

        try:
            orig_chat_id = str(source.chat.id) if getattr(source, "chat", None) else ""
        except Exception:
            orig_chat_id = str(getattr(source, "chat", "") or "")
        orig_message_id = str(getattr(source, "message_id", "") or "")
        return file_type, file_id, file_text, orig_chat_id, orig_message_id, title_hint, (preview_file_id or ""), duration, file_size

    # Normal path: we have a full info dict from extract_media_info
    file_type = info.get("file_type", "") or ""
    file_id = info.get("file_id", "") or ""
    # file_text: prefer caption/text for textual items, otherwise empty
    if file_type == "text":
        file_text = info.get("caption", "") or ""
    else:
        # some media may include an extracted 'caption' which can be treated as file_text
        file_text = info.get("caption", "") or ""
    from_chat_id = info.get("from_chat_id", "") or ""
    message_id = info.get("message_id", "") or ""
    title_hint = info.get("title_hint", "") or ""
    preview_file_id = info.get("preview_file_id", "") or ""
    duration = info.get("duration", None)
    file_size = info.get("file_size", None)

    return file_type, file_id, file_text, from_chat_id, message_id, title_hint, preview_file_id, duration, file_size

# Multilist handlers
async def cb_start_multilist(query: types.CallbackQuery, state: FSMContext):
    await query.answer()
    u = await get_user_by_id(query.from_user.id)
    if not u or u.get("role") != "seller":
        await query.message.reply("Only sellers can create listings. Use /setrole seller to switch.")
        return
    await state.clear()
    await state.update_data(items=[])
    await state.set_state(MultiListStates.waiting_for_contents)
    s = await state.get_state()
    print(f"{str(F.state)}")
    print(f"{(F.state)}")
    print(f"{s}")
    print(f"{F.state}")
    print(f"{repr(F.state.state)}")
    print(f"{MultiListStates.waiting_for_contents}")
    print(f"{MultiListStates.waiting_for_contents.state}")
    # after set_state in cb_start_multilist
    print(f"[DBG] set_state -> waiting_for_contents (user={query.from_user.id})")

    await query.message.edit_text(
        "✅ Multi-list mode started. Send each item you want to list as separate messages (photo/document/video/text). "
        "When finished, send /done. Send /cancel to abort."
    )

async def cmd_multilist(message: types.Message, state: FSMContext):
    u = await get_user_by_id(message.from_user.id)
    if not u or u.get("role") != "seller":
        await message.reply("Only sellers can create listings. Use /setrole seller to switch.")
        return
    await state.clear()
    await state.update_data(items=[])
    await state.set_state(MultiListStates.waiting_for_contents)
    await message.reply(
        "✅ Multi-list mode started. Send each item you want to list as separate messages. When finished, send /done. Send /cancel to abort."
    )
    s = await state.get_state()
    print(f"[DBG] stored_state -> {s}") 

async def cmd_done(message: types.Message, state: FSMContext):
    s = await state.get_state()
    print(f"CMD_DONE FIRED: user={message.from_user.id} chat={message.chat.id} state={s!r} text={message.text!r} entities={message.entities}")
    data = await state.get_data()
    items = data.get("items", [])
    if not items:
        await message.reply("No items collected. Send at least one item before /done.")
        return

    # Move to asking for common album name first
    await state.set_state(MultiListStates.waiting_for_album_common)
    await message.reply(
        "Got {n} items. Please enter a common album name for all these listings.\n\n"
        "Keep exact spelling if you want items to be added to an existing album (case-sensitive). "
        "If you don't want an album, send a single hyphen (-).".format(n=len(items))
    )
async def process_common_album(message: types.Message, state: FSMContext):
    # ensure not a command
    if message.text and message.text.startswith("/"):
        return

    album_text = (message.text or "").strip()
    if album_text == "":
        await message.reply("Album name cannot be empty. Please enter a name or send '-' to skip album.")
        return

    # treat single hyphen as "no album"
    if album_text == "-":
        album_text = ""

    # save to FSM data
    await state.update_data(common_album=album_text)

    # advance to price state
    await state.set_state(MultiListStates.setting_price_all)
    if album_text:
        await message.reply(
            f"Album set to: <b>{album_text}</b>\n\nNow enter the price (whole number) that will be applied to every listing:",
            parse_mode="HTML"
        )
    else:
        await message.reply(
            "No album will be set for these listings.\n\nNow enter the price (whole number) that will be applied to every listing:"
        )
# updated set_price_all: include duration and file_size when creating listings
async def set_price_all(message: types.Message, state: FSMContext):
    price_text = (message.text or "").strip()
    if "." in price_text:
        await message.reply("Price must be a whole number (no decimals).")
        return
    try:
        price_int = int(price_text)
        if price_int <= 0:
            raise ValueError()
    except Exception:
        await message.reply("Invalid price. Enter a positive whole number like 1, 2, 10.")
        return

    data = await state.get_data()
    items = data.get("items", [])
    common_album = data.get("common_album", "") or ""
    seller_tid = message.from_user.id
    created = []
    for it in items:
        title = it.get("title_hint") or "listing"
        try:
            # pass duration and file_size through to add_listing so storage/publisher can use them
            lid = await add_listing(
                seller_id=seller_tid,
                title=title,
                price=price_int,
                album=common_album,
                file_id=it.get("file_id", ""),
                preview_file_id=it.get("preview_file_id", ""),
                file_type=it.get("file_type", ""),
                file_text=it.get("file_text", ""),
                from_chat_id_user=it.get("from_chat_id_user", ""),
                message_id_user=it.get("message_id_user", ""),
                # new metadata fields
                duration=it.get("duration", None),
                file_size=it.get("file_size", None),
                # channel fields left empty for background publisher to fill
                from_chat_id_channel="",
                message_id_channel="",
                status="pending",
            )
            created.append(lid)
        except Exception as exc:
            print("add_listing failed for item:", exc)

    await state.clear()
    if created:
        await message.reply(f"Created {len(created)} listings successfully with price {price_int} and album '{common_album}'.")
    else:
        await message.reply("Failed to create listings due to internal error. Please try again later.")


# handlers_multilist.py (snippets near top)
DEFER_COPY_TO_STORAGE = True  # when True, do not copy in collect_content; publisher will copy later
import time
from typing import Optional, Dict, Tuple

# -------------------------
# Module-level video index cache (tune TTL)
# -------------------------
_DB_VIDEO_INDEX = {
    "built_at": 0.0,
    "file_id_map": {},   # file_id -> info
    "fp_map": {},        # "duration:file_size" -> info (first seen)
}
_DB_VIDEO_INDEX_TTL = 300.0  # seconds; adjust as needed


def _make_fp(duration: Optional[int], file_size: Optional[int]) -> Optional[str]:
    """Return fingerprint string for (duration, file_size) or None if missing parts."""
    try:
        if duration is None or file_size is None:
            return None
        return f"{int(duration)}:{int(file_size)}"
    except Exception:
        return None


async def ensure_db_video_index():
    """Build or refresh a small cached index from read_listings().

    - file_id_map: exact file_id -> minimal info
    - fp_map: fingerprint 'duration:file_size' -> minimal info (first seen)
    """
    now = time.time()
    if now - _DB_VIDEO_INDEX["built_at"] < _DB_VIDEO_INDEX_TTL and _DB_VIDEO_INDEX["file_id_map"]:
        return  # cache still valid

    try:
        listings = await read_listings()
    except Exception as exc:
        print("[DBG] ensure_db_video_index: read_listings failed:", exc)
        return

    file_id_map: Dict[str, dict] = {}
    fp_map: Dict[str, dict] = {}

    for l in listings:
        fid = (l.get("file_id") or "").strip()
        ftype = (l.get("file_type") or "").strip().lower()
        duration = l.get("duration")
        fsize = l.get("file_size")
        info = {
            "listing_id": l.get("listing_id") or l.get("lid") or None,
            "appid_2": l.get("appid_2") or "unknown",
            "title": l.get("title") or "untitled",
            "album": l.get("album") or "no-album",
            "file_type": ftype,
            "duration": duration,
            "file_size": fsize,
            "file_id": fid,
        }
        if fid:
            file_id_map[fid] = info
        # only index fingerprints for entries that appear to be videos with both fields present
        if ftype == "video" and duration and fsize:
            fp = _make_fp(duration, fsize)
            if fp and fp not in fp_map:
                fp_map[fp] = info

    _DB_VIDEO_INDEX["file_id_map"] = file_id_map
    _DB_VIDEO_INDEX["fp_map"] = fp_map
    _DB_VIDEO_INDEX["built_at"] = now
    print(f"[DBG] built db_video_index: {len(file_id_map)} file_ids, {len(fp_map)} fps")
import asyncio
_user_locks = {}  # map user_id -> asyncio.Lock()
def _get_user_lock(uid: int):
    lock = _user_locks.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[uid] = lock
    return lock

# helper: delete a bot-created message after delay seconds (best-effort)
async def _delete_message_later(bot: Bot, chat_id: int, message_id: int, delay: float = 2.0):
    try:
        await asyncio.sleep(delay)
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        # ignore deletion errors (message already deleted/permissions)
        pass



# -------------------------
# Main handler: collect_content (replace your existing function)
# -------------------------
async def collect_content(message: types.Message, state: FSMContext, bot: Bot):
    # ignore commands so /done etc still hit command handlers
    if message.text and message.text.startswith("/"):
        return

    # debug header
    s = await state.get_state()
    print(f"[DBG] collect_content called user={message.from_user.id} state={s!r} text={message.text!r} entities={message.entities}")

    # check role
    u = await get_user_by_id(message.from_user.id)
    if not u or u.get("role") != "seller":
        await message.reply("Only sellers can create listings. Use /setrole seller to switch.")
        return

    # ---------- helpers: per-user throttled sender w/ priorities ----------
    # priorities: lower number => higher priority
    # 0 = critical/duplication messages (highest)
    # 1 = persistent/progress messages / important notices
    # 2 = "Stored ..." (least useful / lowest priority)
    throttle_seconds = 1.0

    # create persistent maps on the function so they survive across calls
    if not hasattr(collect_content, "_OUT_PENDING"):
        collect_content._OUT_PENDING = {}        # uid -> pending dict {text, priority, reply_to_id, message_obj}
        collect_content._OUT_TASKS = {}          # uid -> asyncio.Task
        collect_content._OUT_LAST_TS = {}        # uid -> last sent timestamp (float)
    _OUT_PENDING = collect_content._OUT_PENDING
    _OUT_TASKS = collect_content._OUT_TASKS
    _OUT_LAST_TS = collect_content._OUT_LAST_TS

    def _now_ts():
        return time.time()

    async def _flush_after_delay(uid: int, delay: float):
        # Wait then send the pending outgoing (if still present)
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        # Acquire user lock before sending to avoid races with other handlers
        lock = _get_user_lock(uid)
        async with lock:
            pending = _OUT_PENDING.pop(uid, None)
            _OUT_TASKS.pop(uid, None)
            if not pending:
                return
            try:
                msg_obj = pending.get("message_obj")
                text = pending.get("text")
                reply_to_id = pending.get("reply_to_id")
                if msg_obj:
                    if reply_to_id:
                        await msg_obj.reply(text, reply_to_message_id=reply_to_id)
                    else:
                        await msg_obj.reply(text)
                _OUT_LAST_TS[uid] = _now_ts()
            except Exception as exc:
                print(f"[DBG] failed to flush pending outgoing for uid={uid}: {exc}")

    async def _schedule_reply_locked(uid: int, msg_obj: types.Message, text: str, priority: int = 1, reply_to_id: int = None):
        """
        Internal: schedule a reply assuming the caller already holds the user lock.
        This avoids re-acquiring the same lock (which caused the deadlock).
        """
        last_ts = _OUT_LAST_TS.get(uid, 0.0)
        now = _now_ts()
        elapsed = now - last_ts
        # immediate send if throttle window passed
        if elapsed >= throttle_seconds:
            try:
                if reply_to_id:
                    await msg_obj.reply(text, reply_to_message_id=reply_to_id)
                else:
                    await msg_obj.reply(text)
                _OUT_LAST_TS[uid] = _now_ts()
            except Exception as exc:
                print(f"[DBG] immediate send failed for uid={uid} (locked-path): {exc}")
            return

        # inside throttle window: schedule/replace pending per priority rules
        pending = _OUT_PENDING.get(uid)
        if pending is None:
            remaining = max(0.0, throttle_seconds - elapsed)
            _OUT_PENDING[uid] = {
                "text": text,
                "priority": priority,
                "reply_to_id": reply_to_id,
                "message_obj": msg_obj,
            }
            # schedule flush task
            task = asyncio.create_task(_flush_after_delay(uid, remaining))
            _OUT_TASKS[uid] = task
        else:
            existing_pr = pending.get("priority", 2)
            # smaller priority number wins (higher priority)
            if priority < existing_pr:
                _OUT_PENDING[uid] = {
                    "text": text,
                    "priority": priority,
                    "reply_to_id": reply_to_id,
                    "message_obj": msg_obj,
                }
            elif priority == existing_pr:
                # when same priority, keep the LAST message text (user requested)
                _OUT_PENDING[uid] = {
                    "text": text,
                    "priority": priority,
                    "reply_to_id": reply_to_id,
                    "message_obj": msg_obj,
                }
            else:
                # new message lower priority than existing: drop it
                pass

    async def schedule_reply(uid: int, msg_obj: types.Message, text: str, priority: int = 1, reply_to_id: int = None):
        """
        Public scheduler: acquires the user lock and delegates to locked-path helper.
        Use this when NOT already inside user's lock.
        """
        lock = _get_user_lock(uid)
        async with lock:
            await _schedule_reply_locked(uid, msg_obj, text, priority=priority, reply_to_id=reply_to_id)

    # ---------- END helpers ----------

    # extract file info
    # NOTE: extract_file_info_from_message_new returns:
    # (file_type, file_id, file_text, from_chat_id, message_id, title_hint, preview_file_id, duration, file_size)
    file_type, file_id, file_text, orig_from_chat_id, orig_message_id, title_hint, preview_file_id, duration, file_size = extract_file_info_from_message_new(message)
    if not file_type:
        await message.reply("I couldn't detect content in that message; please send photo/video/document/text.")
        return

    # normalize ids/ints
    file_id = (file_id or "").strip()
    preview_file_id = (preview_file_id or "").strip()
    try:
        duration = int(duration) if duration is not None else None
    except Exception:
        duration = None
    try:
        file_size = int(file_size) if file_size is not None else None
    except Exception:
        file_size = None

    # determine whether message is forwarded
    forwarded = bool(
        getattr(message, "forward_from", None)
        or getattr(message, "forward_from_chat", None)
        or getattr(message, "forward_date", None)
        or getattr(message, "forward_origin", None)
        or getattr(message, "forward_from_message_id", None)
    )

    # warm cache
    try:
        await ensure_db_video_index()
    except Exception as exc:
        print("[DBG] ensure_db_video_index failed:", exc)

    # debug: what we detected for this incoming message
    print(f"[DBG] incoming: file_type={file_type!r} file_id={file_id!r} duration={duration!r} file_size={file_size!r} forwarded={forwarded}")

    # 1) Exact file_id match via cached DB index
    if file_id and file_id in _DB_VIDEO_INDEX.get("file_id_map", {}):
        db_match = _DB_VIDEO_INDEX["file_id_map"][file_id]
        print(f"[DBG] duplicate detected by file_id: fid={file_id} match={db_match}")
        seller = db_match.get("appid_2", "unknown")
        album = db_match.get("album", "no-album")
        title = db_match.get("title", "untitled")
        lid = db_match.get("listing_id") or "unknown-id"
        text = (
            f"This exact file already exists in the listings database — skipping duplicate.\n"
            f"Listing ID: {lid}\nSeller (appid_2): {seller}\nAlbum: {album}\nTitle: {title}"
            "\n Send more or send /done when finished."
        )
        # priority 0 = duplication (high priority)
        await schedule_reply(int(message.from_user.id), message, text, priority=0)
        return

    # 2) Fingerprint match — STRICT: only for recognized videos with both parts present
    incoming_fp = _make_fp(duration, file_size)
    if (not forwarded
        and isinstance(file_type, str)
        and file_type.strip().lower() == "video"
        and incoming_fp
    ):
        db_fp_match = _DB_VIDEO_INDEX.get("fp_map", {}).get(incoming_fp)
        if db_fp_match:
            print(f"[DBG] duplicate detected by fp for incoming_fp={incoming_fp} match={db_fp_match}")
            seller = db_fp_match.get("appid_2", "unknown")
            album = db_fp_match.get("album", "no-album")
            title = db_fp_match.get("title", "untitled")
            lid = db_fp_match.get("listing_id") or "unknown-id"
            text = (
                f"This video appears to already exist (matched by duration+size) — skipping duplicate.\n"
                f"Listing ID: {lid}\nSeller (appid_2): {seller}\nAlbum: {album}\nTitle: {title}"
                "\n Send more or send /done when finished."
            )
            await schedule_reply(int(message.from_user.id), message, text, priority=0)
            return

    # -------------------------
    # 2) FSM-session dedupe (fast, O(1) checks)
    # -------------------------
    data = await state.get_data()
    items = data.get("items", []) or []

    session_file_ids = { (it.get("file_id") or "").strip() for it in items if it.get("file_id") }
    if file_id and file_id in session_file_ids:
        await schedule_reply(int(message.from_user.id), message, "You already added this file in the current session. Skipping duplicate.\n Send more or send /done when finished.", priority=0)
        return

    # for non-forwarded uploaded videos: check session fingerprint to catch repeated uploads in same session
    session_fps = { _make_fp(it.get("duration"), it.get("file_size")) for it in items if (it.get("duration") and it.get("file_size")) }
    if not forwarded and file_type.lower() == "video" and incoming_fp and incoming_fp in session_fps:
        await schedule_reply(int(message.from_user.id), message, "You already uploaded a video with the same duration+size in this session. Skipping duplicate.\n Send more or send /done when finished.", priority=0)
        return

    # -------------------------
    # 3) Optional copy to storage channel (skipped if DEFER_COPY_TO_STORAGE True)
    # -------------------------
    stored_in_channel = False
    stored_chat_id = ""
    stored_message_id = ""
    if not DEFER_COPY_TO_STORAGE:
        try:
            if STORAGE_CHANNEL_ID:
                copied_msg = await bot.copy_message(
                    chat_id=int(STORAGE_CHANNEL_ID),
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                )
                stored_in_channel = True
                # extract id robustly
                try:
                    stored_message_id = int(getattr(copied_msg, "message_id"))
                except Exception:
                    try:
                        stored_message_id = int(copied_msg)
                    except Exception:
                        stored_message_id = getattr(copied_msg, "id", None) or getattr(copied_msg, "message_id", None)
                stored_chat_id = int(STORAGE_CHANNEL_ID)
        except Exception as exc:
            print("[DBG] initial copy to storage channel skipped/failed:", exc)
            stored_in_channel = False

    # -------------------------
    # 4) Build item and append to FSM
    # -------------------------
    item = {
        "file_type": file_type,
        "file_id": file_id or "",
        "file_text": file_text or "",
        "from_chat_id_user": str(orig_from_chat_id),
        "message_id_user": str(orig_message_id),
        "from_chat_id_channel": str(stored_chat_id) if stored_in_channel and stored_chat_id else "",
        "message_id_channel": str(stored_message_id) if stored_in_channel and stored_message_id else "",
        "title_hint": title_hint or "",
        "preview_file_id": preview_file_id or "",
        "stored_in_channel": bool(stored_in_channel),

        # NEW fields
        "duration": duration if duration is not None else None,
        "file_size": file_size if file_size is not None else None,
        "file_size_readable": human_filesize(file_size) if file_size else "",
    }

    uid = int(message.from_user.id)
    lock = _get_user_lock(uid)

    async with lock:
        # fresh state inside lock
        data = await state.get_data()
        items = data.get("items", []) or []

        # RE-RUN session dedupe here (race-safe) to avoid duplicates
        file_id = (item.get("file_id") or "").strip()
        if file_id:
            session_file_ids = { (it.get("file_id") or "").strip() for it in items if it.get("file_id") }
            if file_id in session_file_ids:
                # already present in session, skip append and optionally notify minimally
                await _schedule_reply_locked(uid, message, "Already added in this session — skipping duplicate.\n Send more or send /done when finished.", priority=0)
                return

        # append item once (inside lock)
        items.append(item)

        # read batch counters & timestamps (fresh)
        batch_count = int(data.get("pending_count", 0) or 0)
        last_ts = float(data.get("last_reply_ts", 0.0) or 0.0)

        batch_count += 1
        now = time.time()

        # persist updated items + pending_count (do not touch last_reply_ts yet)
        await state.update_data(items=items, pending_count=batch_count)

        # decide to send/edit persistent progress (throttled)
        if now - last_ts >= throttle_seconds:
            total = len(items)
            start = max(1, total - batch_count + 1)
            end = total

            # build concise status text
            status_text = f"Items received and stored ({start}-{end})."

            # 1) Edit or create persistent progress message
            prog_chat = data.get("progress_msg_chat_id")
            prog_msg = data.get("progress_msg_id")
            try:
                if prog_chat and prog_msg:
                    # edit existing message (only show concise counts)
                    # persistent progress is important -> use immediate edit and update last_reply_ts in FSM
                    await bot.edit_message_text(status_text, chat_id=int(prog_chat), message_id=int(prog_msg))
                    await state.update_data(last_reply_ts=time.time(), pending_count=0)
                else:
                    # when creating a new progress message include the /done prompt once
                    m = await message.reply(status_text + " Send more or send /done when finished.")
                    await state.update_data(progress_msg_chat_id=int(m.chat.id), progress_msg_id=int(m.message_id), last_reply_ts=time.time(), pending_count=0)
            except Exception as exc:
                # fallback: try sending a new progress message
                try:
                    m = await message.reply(status_text + " Send more or send /done when finished.")
                    await state.update_data(progress_msg_chat_id=int(m.chat.id), progress_msg_id=int(m.message_id), last_reply_ts=time.time(), pending_count=0)
                except Exception as exc2:
                    print("[DBG] failed to send/edit progress message:", exc2)

        # 2) Send tiny temporary reply near the latest message (for visibility) -- but lowest priority (priority=2)
        try:
            # we are inside user lock here, so call the locked-path scheduler to avoid re-entrancy deadlock
            await _schedule_reply_locked(uid, message, f"Stored {len(items)} Send more or send /done when finished.", priority=2, reply_to_id=message.message_id)
        except Exception as exc:
            print("[DBG] temp reply scheduling failed:", exc)

    # ---------- then extend in-process cache (unchanged) ----------
    try:
        if item["file_id"]:
            _DB_VIDEO_INDEX["file_id_map"][item["file_id"]] = {
                "listing_id": None,
                "appid_2": str(message.from_user.id),
                "title": item.get("title_hint") or item.get("file_text") or "untitled",
                "album": "",
                "file_type": item.get("file_type"),
                "duration": item.get("duration"),
                "file_size": item.get("file_size"),
                "file_id": item.get("file_id"),
            }
        if not forwarded and item.get("file_type", "").lower() == "video":
            fp = _make_fp(item.get("duration"), item.get("file_size"))
            if fp:
                _DB_VIDEO_INDEX["fp_map"].setdefault(fp, {
                    "listing_id": None,
                    "appid_2": str(message.from_user.id),
                    "title": item.get("title_hint") or item.get("file_text") or "untitled",
                    "album": "",
                    "file_type": "video",
                    "duration": item.get("duration"),
                    "file_size": item.get("file_size"),
                    "file_id": item.get("file_id"),
                })
    except Exception as exc:
        print("[DBG] failed to extend _DB_VIDEO_INDEX with session item:", exc)

async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.reply("Multi-list session cancelled.")

_registered_multilist = False

def register_handlers_multilist(dp, bot):
    global _registered_multilist

    _registered_multilist = True
    print("[DEBUG] register_handlers_multilist() called")

    dp.message.register(
        cmd_done,
        Command("done"),
        F.chat.type == "private",
        MultiListStates.waiting_for_contents,
    )

    # 2) Literal-text fallback (some clients send '/done' without the bot_command entity)
    dp.message.register(
        cmd_done,
        F.text == "/done",
        F.chat.type == "private",
        MultiListStates.waiting_for_contents,
    )
    #dp.message.register(_debug_done_probe, F.text == "/done", F.chat.type == "private")

    # ===== now register collect_content (must come AFTER /done handlers) =====
    dp.message.register(
        collect_content,
        F.chat.type == "private",
        MultiListStates.waiting_for_contents,
        ~F.text.startswith("/"),   # ignore commands so /done or /cancel pass through
    )

    # accept price (after /done)
    dp.message.register(
        set_price_all,
        MultiListStates.setting_price_all,
    )
    # after other dp.message.register(...) calls in register_handlers_multilist
    dp.message.register(
        process_common_album,
        F.chat.type == "private",
        MultiListStates.waiting_for_album_common,
    )

    # cancel should work any time
    dp.message.register(cmd_cancel, Command("cancel"))
    dp.message.register(cmd_multilist, Command("multilist"))
    dp.callback_query.register(cb_start_multilist, F.data == "action:multilist")