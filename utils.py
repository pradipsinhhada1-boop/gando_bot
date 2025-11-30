"""
utils.py
UI helpers and delivery utility.
"""
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import urllib.parse as urlp
from decimal import Decimal
from html import escape as html_escape
from typing import List, Tuple
from pathlib import Path
# publisher.py
from pathlib import Path
from browse_with_preview import _save_preview_fields_to_db
DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"   # must match migration output

import asyncio
from aiogram.exceptions import TelegramRetryAfter
# adjust imports to match your bot library (aiogram/pyrogram/telethon)
from storage import read_listings, update_listing_by_id
from config import STORAGE_CHANNEL_ID
RATE_SLEEP_SECONDS = 4  # 60 / 15 = 4 seconds between posts

# make sure RATE_SLEEP_SECONDS is defined, e.g. RATE_SLEEP_SECONDS = 4
import asyncio
import traceback
# top of file (add these imports)

# required globals from your project (ensure they are defined/imported)
# DB_PATH: Path to gando.db
# lock: asyncio.Lock used elsewhere for simple consistency
# RATE_SLEEP_SECONDS: seconds to sleep between successful publishes (e.g. 4)
# STORAGE_CHANNEL_ID: channel id string (e.g. "-1003057086962")
# TelegramRetryAfter should be imported from your telegram client libs if available
# update_listing_by_id(listing_id, **fields) should exist (async) to update a row

BATCH_SIZE = 15  # process up to 15 pending items per loop (15 per minute -> RATE_SLEEP_SECONDS=4)
# Add / ensure these imports at top of file
import aiohttp
import os
import tempfile
import traceback
from pathlib import Path
from urllib.parse import urlparse, urlunparse
import asyncpg
_pg_pool = None

async def get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(
            dsn=os.environ.get("PG_DSN", "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando"),
            min_size=1,
            max_size=5,
        )
    return _pg_pool

# Make sure thumbnail dir exists (top-level config)
THUMB_DIR = Path("thumbnails")
THUMB_DIR.mkdir(exist_ok=True, parents=True)

def sanitize_url_strip_port(url: str) -> str:
    try:
        p = urlparse(url)
        host = p.hostname or ""
        new_netloc = host
        if p.username:
            new_netloc = f"{p.username}@{host}"
        return urlunparse(p._replace(netloc=new_netloc))
    except Exception:
        return url
import asyncio
import traceback
import aiohttp
import json
import os

# Assumes THUMB_DIR, STORAGE_CHANNEL_ID, RATE_SLEEP_SECONDS, BATCH_SIZE, DB_PATH are defined already.

async def send_photo_via_http(bot, chat_id, file_path, *, log_prefix=""):
    """Raw multipart upload to Telegram API. Returns parsed 'result' dict or None."""
    token = getattr(bot, "token", None)
    if not token:
        #print(log_prefix, "send_photo_via_http: bot token missing")
        return None
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    filename = os.path.basename(file_path) or "photo.jpg"
    try:
        with open(file_path, "rb") as fh:
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("photo", fh, filename=filename, content_type="image/jpeg")
            timeout = aiohttp.ClientTimeout(total=60)
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                async with sess.post(url, data=form) as resp:
                    text = await resp.text()
                    try:
                        j = json.loads(text)
                    except Exception:
                        #print(log_prefix, "send_photo_via_http: non-json response:", text[:200])
                        return None
                    if not j.get("ok"):
                        #print(log_prefix, "send_photo_via_http: API returned ok=false:", j)
                        return None
                    return j.get("result")
    except Exception as e:
        #print(log_prefix, "send_photo_via_http exception:", repr(e))
        return None


def extract_upload_result_info(sent):
    """
    Normalize upload result to (message_id, photo_file_id).
    Accepts aiogram Message object or dict (raw HTTP JSON).
    """
    try:
        # dict path (raw HTTP JSON)
        if isinstance(sent, dict):
            stored_id = sent.get("message_id") or sent.get("id") or (sent.get("result") and sent["result"].get("message_id"))
            ph = sent.get("photo")
            if ph and isinstance(ph, list):
                return (stored_id, ph[-1].get("file_id"))
            return (stored_id, None)

        # aiogram Message object path
        if hasattr(sent, "photo") and sent.photo:
            return (getattr(sent, "message_id", None) or getattr(sent, "id", None), sent.photo[-1].file_id)
        if hasattr(sent, "result") and getattr(sent.result, "photo", None):
            return (getattr(sent.result, "message_id", None), sent.result.photo[-1].file_id)

        return (getattr(sent, "message_id", None) or getattr(sent, "id", None), None)
    except Exception:
        return (None, None)


async def create_and_persist_preview(bot, copied_msg, item, listing_id):
    """
    One-time preview creation:
      - collects thumbnail candidates from copied_msg and item,
      - downloads first successful candidate to thumbnails/<listing_id>.jpg,
      - uploads to STORAGE_CHANNEL_ID (robust raw HTTP upload with aiogram fallback),
      - saves from_chat_id_channel_preview, message_id_channel_preview, preview_upload_file_id.
    Returns True if preview available (either existed or created), False if no preview and persisted 'no preview available'.
    """
    log_prefix = f"[preview {listing_id}]"

    # If preview already exists (and not explicitly 'no preview available') skip
    existing = item.get("preview_upload_file_id") or item.get("preview_uploaded_file_id")
    if existing and str(existing).strip() and str(existing).lower() != "no preview available":
        #print(log_prefix, "preview already exists; skipping creation.")
        return True

    # collect candidates: from copied_msg first, then item fallbacks
    candidates = []
    try:
        if getattr(copied_msg, "video", None) and getattr(copied_msg.video, "thumbnail", None):
            fid = copied_msg.video.thumbnail.file_id
            #print(log_prefix, "copied_msg.video.thumbnail ->", fid)
            candidates.append(fid)
    except Exception:
        pass
    try:
        if getattr(copied_msg, "photo", None):
            photos = copied_msg.photo
            pf = photos[-1] if len(photos) else photos[0]
            fid = getattr(pf, "file_id", None)
            #print(log_prefix, "copied_msg.photo ->", fid)
            candidates.append(fid)
    except Exception:
        pass
    try:
        if getattr(copied_msg, "document", None) and getattr(copied_msg.document, "thumbnail", None):
            fid = copied_msg.document.thumbnail.file_id
            #print(log_prefix, "copied_msg.document.thumbnail ->", fid)
            candidates.append(fid)
    except Exception:
        pass

    # fallback keys from the DB row
    fallback_keys = ["preview_uploaded_file_id", "preview_file_id", "thumb", "thumb_file_id", "file_id", "video_file_id"]
    for k in fallback_keys:
        v = item.get(k)
        if not v:
            continue
        if k == "thumb" and isinstance(v, dict) and v.get("file_id"):
            v = v["file_id"]
        #print(log_prefix, f"candidate from item[{k}] ->", v)
        candidates.append(v)

    # dedupe & filter
    seen = set()
    candidates = [c for c in candidates if c and (c not in seen and not seen.add(c))]

    if not candidates:
        #print(log_prefix, "no thumbnail candidates; marking no preview")
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        item["preview_upload_file_id"] = "no preview available"
        return False

    dest_path = str(THUMB_DIR / f"{listing_id}.jpg")
    for cand in candidates:
        try:
            ok = await download_telegram_file_to_path(bot, cand, dest_path, log_prefix=log_prefix)
            if not ok:
                #print(log_prefix, "download failed for candidate", cand)
                continue

            # upload via raw HTTP multipart; fallback to aiogram send if needed
            sent_result = await send_photo_via_http(bot, STORAGE_CHANNEL_ID, dest_path, log_prefix=log_prefix)
            if not sent_result:
                try:
                    with open(dest_path, "rb") as fh:
                        sent_result = await bot.send_photo(chat_id=int(STORAGE_CHANNEL_ID), photo=fh, caption=None)
                except Exception as e:
                    #print(log_prefix, "upload fallback failed:", repr(e))
                    sent_result = None

            #print(log_prefix, "upload raw result:", repr(sent_result))
            stored_msg_id, uploaded_file_id = extract_upload_result_info(sent_result)

            if uploaded_file_id and stored_msg_id:
                # persist and update in-memory
                await _save_preview_fields_to_db(listing_id, str(STORAGE_CHANNEL_ID), str(stored_msg_id), uploaded_file_id)
                item["from_chat_id_channel_preview"] = str(STORAGE_CHANNEL_ID)
                item["message_id_channel_preview"] = str(stored_msg_id)
                item["preview_upload_file_id"] = uploaded_file_id
                #print(log_prefix, "preview created and persisted:", uploaded_file_id, stored_msg_id)
                return True

            # If upload returned no file_id
            had_existing = bool(item.get("preview_upload_file_id") and str(item.get("preview_upload_file_id")).strip() and str(item.get("preview_upload_file_id")).lower() != "no preview available")
            if had_existing:
                #print(log_prefix, "upload didn't return file_id but existing preview exists; keep existing")
                return True
            else:
                #print(log_prefix, "upload did not return file_id; marking no preview")
                await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
                item["preview_upload_file_id"] = "no preview available"
                return False

        except Exception as e:
            #print(log_prefix, "candidate handling exception:", repr(e))
            continue

    # exhausted
    #print(log_prefix, "all candidates exhausted; marking no preview")
    await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
    item["preview_upload_file_id"] = "no preview available"
    return False


# ---------- clean publish_pending_listings ----------
async def publish_pending_listings(bot):
    #print("[PUB] publisher started (SQL version)")
    await ensure_listings_extra_columns()

    while True:
        try:
            pending = await fetch_pending_batch(limit=BATCH_SIZE)
            if not pending:
                await asyncio.sleep(10)
                continue

            for item in pending:
                lid = item.get("listing_id")
                reserved = await reserve_listing_in_db(lid)
                if not reserved:
                    # someone else processing it
                    continue

                # Resolve source ids (prefer user originals)
                src_chat = item.get("from_chat_id_user") or item.get("from_chat_id") or ""
                src_msg = item.get("message_id_user") or item.get("message_id") or ""
                if not src_chat or not src_msg:
                    if item.get("from_chat_id_channel") and item.get("message_id_channel"):
                        src_chat = item.get("from_chat_id_channel")
                        src_msg = item.get("message_id_channel")

                if not src_chat or not src_msg:
                    await mark_failed(lid, "missing source chat/message ids")
                    #print(f"[PUB] {lid} missing source ids -> marked failed")
                    await asyncio.sleep(1)
                    continue

                # helper to extract stored message id robustly
                def extract_stored_msg_id(copied_msg):
                    try:
                        return int(getattr(copied_msg, "message_id"))
                    except Exception:
                        try:
                            return int(copied_msg)
                        except Exception:
                            return getattr(copied_msg, "id", None) or getattr(copied_msg, "message_id", None)

                # Attempt to copy_message -> mark_published -> create preview (one-time)
                try:
                    copied_msg = await bot.copy_message(
                        chat_id=int(STORAGE_CHANNEL_ID),
                        from_chat_id=int(src_chat),
                        message_id=int(src_msg),
                    )
                    stored_message_id = extract_stored_msg_id(copied_msg)
                    await mark_published(lid, STORAGE_CHANNEL_ID, stored_message_id)
                    #print(f"[PUB] published {lid} -> {stored_message_id}")

                    # one-time: create & persist preview (safe; will no-op if preview already exists)
                    try:
                        await create_and_persist_preview(bot, copied_msg, item, lid)
                    except Exception as e_preview:
                        print(f"[PUB] preview creation error for {lid}:", repr(e_preview))

                    await asyncio.sleep(RATE_SLEEP_SECONDS)
                    continue

                except Exception as exc:
                    exc_name = exc.__class__.__name__
                    retry_after = getattr(exc, "retry_after", None) or getattr(exc, "x", None) or getattr(exc, "wait", None) or getattr(exc, "seconds", None)
                    if retry_after is not None:
                        try:
                            wait_for = int(retry_after) or 1
                        except Exception:
                            wait_for = 1
                        #print(f"[PUB] TelegramRetry-like ({exc_name}) sleeping {wait_for+1}s then retrying listing {lid}")
                        await update_listing_by_id(lid, status="pending")
                        await asyncio.sleep(wait_for + 1)
                        break

                    # transient: one retry attempt after small backoff
                    #print(f"[PUB] publish failed for {lid}: {exc!s}. Backing off 5s and retrying once.")
                    tb = traceback.format_exc()
                    await asyncio.sleep(5)
                    try:
                        copied_msg = await bot.copy_message(
                            chat_id=int(STORAGE_CHANNEL_ID),
                            from_chat_id=int(src_chat),
                            message_id=int(src_msg),
                        )
                        stored_message_id = extract_stored_msg_id(copied_msg)
                        await mark_published(lid, STORAGE_CHANNEL_ID, stored_message_id)
                        #print(f"[PUB] published {lid} after retry -> {stored_message_id}")

                        # one-time preview creation for retry-success path
                        try:
                            await create_and_persist_preview(bot, copied_msg, item, lid)
                        except Exception as e_preview:
                            print(f"[PUB] preview creation error after retry for {lid}:", repr(e_preview))

                        await asyncio.sleep(RATE_SLEEP_SECONDS)
                        continue

                    except Exception as exc2:
                        err_text = f"{exc_name}: {str(exc2)[:180]}"
                        #print(f"[PUB] retry failed for {lid}: {exc2!s}. Marking as failed.")
                        await mark_failed(lid, err_text)
                        await asyncio.sleep(1)
                        continue

            # small pause before next loop to avoid busy spinning
            await asyncio.sleep(1)

        except Exception as exc:
            #print("[PUB] unexpected error in publisher loop:", exc)
            traceback.print_exc()
            await asyncio.sleep(5)

async def download_file_by_file_id(bot, file_id, dest_path, log_prefix=""):
    """
    Get file_path with get_file() and download via https://api.telegram.org/file/bot<TOKEN>/<file_path>.
    Writes bytes to dest_path and returns True on success.
    Prints strong debug messages (file_path and HTTP status).
    """
    try:
        #print(log_prefix, "download_file_by_file_id: trying file_id:", file_id)
        f = await bot.get_file(file_id)  # may raise
        file_path = getattr(f, "file_path", None)
        #print(log_prefix, "get_file returned file_path:", repr(file_path))
        if not file_path:
            return False

        token = getattr(bot, "token", None)
        if not token:
            print(log_prefix, "Bot token unavailable.")
            return False

        # build URL (file_path is either relative or sometimes an absolute URL)
        candidates = []
        if isinstance(file_path, str) and (file_path.startswith("http://") or file_path.startswith("https://")):
            candidates.append(file_path)
        else:
            candidates.append(f"https://api.telegram.org/file/bot{token}/{file_path}")

        # try each URL, with sanitized fallback (strip port)
        data = None
        for url in candidates:
            try:
                async with aiohttp.ClientSession() as sess:
                    async with sess.get(url) as resp:
                        #print(log_prefix, "HTTP GET", url, "->", resp.status)
                        if resp.status == 200:
                            data = await resp.read()
                            break
                        else:
                            # optional: print snippet to help debug
                            txt = await resp.text()
                            print(log_prefix, "non-200 body snippet:", txt[:200])
            except Exception as e:
                print(log_prefix, "HTTP GET failed for", url, "exception:", repr(e))
                # try sanitized URL once
                san = sanitize_url_strip_port(url)
                if san != url:
                    try:
                        async with aiohttp.ClientSession() as sess:
                            async with sess.get(san) as resp2:
                                #print(log_prefix, "Sanitized GET", san, "->", resp2.status)
                                if resp2.status == 200:
                                    data = await resp2.read()
                                    break
                                else:
                                    txt2 = await resp2.text()
                                    print(log_prefix, "sanitized non-200 snippet:", txt2[:200])
                    except Exception as e2:
                        print(log_prefix, "Sanitized GET failed:", repr(e2))

        # fallback to aiogram download_file if still none
        if data is None:
            try:
                print(log_prefix, "Falling back to bot.download_file(file_path)")
                dl = await bot.download_file(file_path)
                if hasattr(dl, "read"):
                    data = dl.read()
                elif isinstance(dl, (bytes, bytearray)):
                    data = bytes(dl)
                else:
                    try:
                        data = bytes(dl)
                    except Exception:
                        data = None
            except Exception as e_dl:
                print(log_prefix, "bot.download_file fallback failed:", repr(e_dl))

        if not data:
            print(log_prefix, "Failed to obtain data for file_id:", file_id)
            return False

        # write to disk
        os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
        with open(dest_path, "wb") as fo:
            fo.write(data)
        #print(log_prefix, "Saved thumbnail to", dest_path)
        return True

    except Exception as e:
        print(log_prefix, "Unhandled error in download_file_by_file_id:", repr(e))
        return False

async def download_telegram_file_to_path(bot, file_id, dest_path, *, log_prefix=""):
    """
    Robust download with lots of debug logging.
    Writes bytes to dest_path (overwrites if exists). Returns dest_path or None.
    """
    try:
        #print(log_prefix, "download_telegram_file_to_path: start for file_id:", file_id)
        f = await bot.get_file(file_id)
        file_path = getattr(f, "file_path", None)
        #print(log_prefix, "get_file returned file_path:", repr(file_path))
        if not file_path:
            print(log_prefix, "No file_path from get_file() — abort.")
            return None

        token = getattr(bot, "token", None)
        urls_to_try = []
        if isinstance(file_path, str) and (file_path.startswith("http://") or file_path.startswith("https://")):
            urls_to_try.append(file_path)
        else:
            if token:
                urls_to_try.append(f"https://api.telegram.org/file/bot{token}/{file_path}")

        def sanitize_url_strip_port(url):
            try:
                p = urlparse(url)
                host = p.hostname or ""
                new_netloc = host
                if p.username:
                    new_netloc = f"{p.username}@{host}"
                new_p = p._replace(netloc=new_netloc)
                return urlunparse(new_p)
            except Exception:
                return url

        data_bytes = None
        tried_urls = []
        for url in urls_to_try:
            tried_urls.append(url)
            try:
                #print(log_prefix, "Attempting HTTP GET:", url)
                async with aiohttp.ClientSession() as session:
                    async with session.get(url) as resp:
                        #print(log_prefix, "HTTP status for", url, "->", resp.status)
                        if resp.status == 200:
                            data_bytes = await resp.read()
                            break
                        else:
                            # log and continue
                            text = await resp.text()
                            ##print(log_prefix, "Non-200 body snippet:", text[:200])
            except Exception as e_http:
                print(log_prefix, "HTTP GET failed for", url, "exception:", repr(e_http))
                # try sanitized URL
                san = sanitize_url_strip_port(url)
                if san != url:
                    tried_urls.append(san)
                    try:
                        print(log_prefix, "Attempting sanitized URL:", san)
                        async with aiohttp.ClientSession() as session:
                            async with session.get(san) as resp2:
                                print(log_prefix, "Sanitized HTTP status for", san, "->", resp2.status)
                                if resp2.status == 200:
                                    data_bytes = await resp2.read()
                                    break
                                else:
                                    txt2 = await resp2.text()
                                    print(log_prefix, "Sanitized non-200 body snippet:", txt2[:200])
                    except Exception as e_san:
                        print(log_prefix, "Sanitized GET also failed:", repr(e_san))

        # If HTTP didn't work, fallback to bot.download_file()
        if data_bytes is None:
            try:
                print(log_prefix, "Falling back to bot.download_file(file_path) with file_path:", file_path)
                downloaded = await bot.download_file(file_path)
                if hasattr(downloaded, "read"):
                    data_bytes = downloaded.read()
                elif isinstance(downloaded, (bytes, bytearray)):
                    data_bytes = bytes(downloaded)
                else:
                    try:
                        data_bytes = bytes(downloaded)
                    except Exception as e_conv:
                        print(log_prefix, "Could not convert download_file result to bytes:", repr(e_conv))
                        data_bytes = None
            except Exception as e_df:
                print(log_prefix, "bot.download_file fallback failed:", repr(e_df))

        if not data_bytes:
            print(log_prefix, "Failed to obtain file bytes. tried_urls:", tried_urls)
            return None

        # Ensure parent dir exists
        dest_dir = os.path.dirname(dest_path)
        if dest_dir and not os.path.exists(dest_dir):
            os.makedirs(dest_dir, exist_ok=True)

        # write to disk (overwrite)
        with open(dest_path, "wb") as fo:
            fo.write(data_bytes)

        #print(log_prefix, "Saved downloaded bytes to:", dest_path)
        return dest_path

    except Exception as e:
        print(log_prefix, "Unhandled error in download_telegram_file_to_path:", repr(e))
        traceback.print_exc()
        return None


async def handle_and_download_thumbnail(bot, copied_msg, listing_id):
    """
    Inspect copied_msg for thumbnail file_id, log what we saw, and attempt to download and save it.
    """
    log_prefix = f"[listing {listing_id}]"
    try:
        print(log_prefix, "handle_and_download_thumbnail: inspecting copied_msg for thumbnail...")
        # dump some quick attributes for debug
        # avoid printing entire huge object; print relevant parts
        try:
            # print which top-level media attribute is present
            has_video = getattr(copied_msg, "video", None) is not None
            has_photo = getattr(copied_msg, "photo", None) is not None
            has_doc = getattr(copied_msg, "document", None) is not None
            print(log_prefix, f"copied_msg media flags: video={has_video}, photo={has_photo}, document={has_doc}")
        except Exception:
            pass

        thumb_file_id = None

        # video thumbnail
        if getattr(copied_msg, "video", None) and getattr(copied_msg.video, "thumbnail", None):
            try:
                thumb_file_id = copied_msg.video.thumbnail.file_id
                print(log_prefix, "Found thumbnail via copied_msg.video.thumbnail.file_id ->", thumb_file_id)
            except Exception as e:
                print(log_prefix, "Error reading copied_msg.video.thumbnail:", repr(e))

        # photo message (choose largest)
        if not thumb_file_id and getattr(copied_msg, "photo", None):
            try:
                photos = copied_msg.photo
                # photos may be list-like; choose last element for largest
                pf = photos[-1] if len(photos) > 0 else photos[0]
                thumb_file_id = getattr(pf, "file_id", None)
                print(log_prefix, "Found thumbnail via copied_msg.photo ->", thumb_file_id)
            except Exception as e:
                print(log_prefix, "Error reading copied_msg.photo:", repr(e))

        # document with thumbnail
        if not thumb_file_id and getattr(copied_msg, "document", None) and getattr(copied_msg.document, "thumbnail", None):
            try:
                thumb_file_id = copied_msg.document.thumbnail.file_id
                print(log_prefix, "Found thumbnail via copied_msg.document.thumbnail.file_id ->", thumb_file_id)
            except Exception as e:
                print(log_prefix, "Error reading copied_msg.document.thumbnail:", repr(e))

        if not thumb_file_id:
            print(log_prefix, "No thumbnail file_id detected in copied_msg. You may inspect copied_msg manually.")
            return False

        # Build dest path
        dest_path = str(THUMB_DIR / f"{listing_id}.jpg")
        print(log_prefix, "Attempting to download thumbnail to:", dest_path)
        saved = await download_telegram_file_to_path(bot, thumb_file_id, dest_path, log_prefix=log_prefix)
        if saved:
            print(log_prefix, "Thumbnail downloaded successfully ->", saved)
            return True
        else:
            print(log_prefix, "Thumbnail download failed for file_id:", thumb_file_id)
            return False

    except Exception as e:
        print(log_prefix, "Exception in handle_and_download_thumbnail:", repr(e))
        traceback.print_exc()
        return False
# --- helper: raw multipart upload via Telegram HTTP API (bypass aiogram validator) ---
import aiohttp, json

# --- helper: normalize upload result to (message_id, photo_file_id) for both dict and Message ---
def extract_upload_result_info(sent):
    try:
        # dict path (raw HTTP JSON)
        if isinstance(sent, dict):
            stored_id = sent.get("message_id") or sent.get("id") or (sent.get("result") and sent["result"].get("message_id"))
            ph = sent.get("photo")
            if ph and isinstance(ph, list):
                return (stored_id, ph[-1].get("file_id"))
            return (stored_id, None)

        # aiogram Message object path
        if hasattr(sent, "photo") and sent.photo:
            return (getattr(sent, "message_id", None) or getattr(sent, "id", None), sent.photo[-1].file_id)
        if hasattr(sent, "result") and getattr(sent.result, "photo", None):
            return (getattr(sent.result, "message_id", None), sent.result.photo[-1].file_id)

        return (getattr(sent, "message_id", None) or getattr(sent, "id", None), None)

    except Exception:
        return (None, None)

# --- main helper used by publisher to build preview and persist preview fields ---
async def create_and_persist_preview(bot, copied_msg, item, listing_id):
    """
    Attempt to create a preview for `listing_id`. Returns True if preview available (persisted or already present),
    False if no preview available (and persisted as 'no preview available' when appropriate).
    """
    log_prefix = f"[preview {listing_id}]"
    # If preview already exists (and not explicitly 'no preview available'), skip.
    existing = item.get("preview_upload_file_id")
    if existing and str(existing).strip() and str(existing).lower() != "no preview available":
        print(log_prefix, "preview already exists in DB; skipping creation.")
        return True

    # 1) Collect candidates: first from copied_msg, then from item
    candidates = []
    try:
        if getattr(copied_msg, "video", None) and getattr(copied_msg.video, "thumbnail", None):
            fid = copied_msg.video.thumbnail.file_id
            print(log_prefix, "copied_msg.video.thumbnail ->", fid)
            candidates.append(fid)
    except Exception:
        pass
    try:
        if getattr(copied_msg, "photo", None):
            photos = copied_msg.photo
            pf = photos[-1] if len(photos) else photos[0]
            fid = getattr(pf, "file_id", None)
            print(log_prefix, "copied_msg.photo ->", fid)
            candidates.append(fid)
    except Exception:
        pass
    try:
        if getattr(copied_msg, "document", None) and getattr(copied_msg.document, "thumbnail", None):
            fid = copied_msg.document.thumbnail.file_id
            print(log_prefix, "copied_msg.document.thumbnail ->", fid)
            candidates.append(fid)
    except Exception:
        pass

    # fallback keys from DB row
    fallback_keys = ["preview_uploaded_file_id", "preview_file_id", "thumb", "thumb_file_id", "file_id", "video_file_id"]
    for k in fallback_keys:
        v = item.get(k)
        if not v:
            continue
        if k == "thumb" and isinstance(v, dict) and v.get("file_id"):
            v = v["file_id"]
        #print(log_prefix, f"candidate from item[{k}] ->", v)
        candidates.append(v)

    # dedupe & filter
    seen = set()
    candidates = [c for c in candidates if c and (c not in seen and not seen.add(c))]

    if not candidates:
        # nothing to try — persist no preview to avoid repeated attempts
        print(log_prefix, "no thumbnail candidates; marking no preview")
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        item["preview_upload_file_id"] = "no preview available"
        return False

    # Try candidates: download -> save -> upload -> persist
    dest_path = str(THUMB_DIR / f"{listing_id}.jpg")
    for cand in candidates:
        try:
            ok = await download_telegram_file_to_path(bot, cand, dest_path, log_prefix=log_prefix)
            if not ok:
                print(log_prefix, "download failed for candidate", cand)
                continue

            # upload (prefer raw HTTP multipart)
            sent_result = await send_photo_via_http(bot, STORAGE_CHANNEL_ID, dest_path, log_prefix=log_prefix)
            if not sent_result:
                # fallback to aiogram send_photo with file object
                try:
                    with open(dest_path, "rb") as fh:
                        sent_result = await bot.send_photo(chat_id=int(STORAGE_CHANNEL_ID), photo=fh, caption=None)
                except Exception as e:
                    print(log_prefix, "upload fallback failed:", repr(e))
                    sent_result = None

            # debug print shape
            #print(log_prefix, "upload raw result:", repr(sent_result))

            stored_msg_id, uploaded_file_id = extract_upload_result_info(sent_result)

            if uploaded_file_id and stored_msg_id:
                # persist preview fields
                await _save_preview_fields_to_db(listing_id, str(STORAGE_CHANNEL_ID), str(stored_msg_id), uploaded_file_id)
                item["from_chat_id_channel_preview"] = str(STORAGE_CHANNEL_ID)
                item["message_id_channel_preview"] = str(stored_msg_id)
                item["preview_upload_file_id"] = uploaded_file_id
                #print(log_prefix, "preview created and persisted:", uploaded_file_id, stored_msg_id)
                return True

            # If upload returned no file_id:
            had_existing = bool(item.get("preview_upload_file_id") and str(item.get("preview_upload_file_id")).strip() and str(item.get("preview_upload_file_id")).lower() != "no preview available")
            if had_existing:
                print(log_prefix, "upload didn't return file_id but existing preview exists; keep existing")
                return True
            else:
                print(log_prefix, "upload did not return file_id; marking no preview")
                await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
                item["preview_upload_file_id"] = "no preview available"
                return False

        except Exception as e:
            print(log_prefix, "candidate handling exception:", repr(e))
            continue

    # loop exhausted -> mark no preview
    print(log_prefix, "all candidates exhausted; marking no preview")
    await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
    item["preview_upload_file_id"] = "no preview available"
    return False

# --- where to call it in publish_pending_listings ---
# after your existing `copied_msg = await bot.copy_message(...)` and `mark_published(...)` lines,
# insert:
#
#    # create and persist thumbnail preview (one-time operation)
#    try:
#        await create_and_persist_preview(bot, copied_msg, item, lid)
#    except Exception as e_preview:
#        print(f"[PUB] preview creation error for {lid}:", repr(e_preview))
#
# Do the same insertion in the RETRY branch immediately after the retry copy/mark_published block.

async def ensure_listings_extra_columns():
    """
    Run once to add helpful debug columns if missing (safe to call repeatedly).
    PostgreSQL version: uses IF NOT EXISTS instead of catching exceptions.
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        # last_error
        await conn.execute(
            "ALTER TABLE listings ADD COLUMN IF NOT EXISTS last_error text"
        )
        # retries
        await conn.execute(
            "ALTER TABLE listings ADD COLUMN IF NOT EXISTS retries integer DEFAULT 0"
        )
        
async def fetch_pending_batch(limit=BATCH_SIZE):
    """
    Return list of dicts of pending listings:
      - status is NULL or 'pending'
      - and no channel copy (from_chat_id_channel IS NULL)
    Returns up to `limit` rows ordered by created_at ascending (oldest first).
    PostgreSQL + asyncpg version.
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        q = """
        SELECT *
        FROM listings
        WHERE (status IS NULL OR status = 'pending')
          AND from_chat_id_channel IS NULL
        ORDER BY created_at ASC
        LIMIT $1
        """
        records = await conn.fetch(q, limit)
        return [dict(r) for r in records]


async def reserve_listing_in_db(listing_id: str) -> bool:
    """
    Attempt to atomically mark listing as 'in_progress' iff it's still pending.
    Returns True if we successfully reserved it, False otherwise.
    PostgreSQL + asyncpg version.
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        q = """
        UPDATE listings
        SET status = 'in_progress'
        WHERE listing_id = $1
          AND (status IS NULL OR status = 'pending')
          AND from_chat_id_channel IS NULL
        RETURNING listing_id
        """
        row = await conn.fetchrow(q, listing_id)
        return row is not None


async def mark_failed(listing_id: str, err_text: str):
    """
    Mark row as failed and record last_error and increment retries.
    PostgreSQL + asyncpg version.
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE listings
            SET
                status = 'failed',
                last_error = $1,
                retries = COALESCE(retries, 0) + 1
            WHERE listing_id = $2
            """,
            err_text[:200],
            listing_id,
        )


async def mark_published(listing_id: str, stored_chat_id, stored_msg_id):
    """
    Mark as published and set channel ids.
    PostgreSQL + asyncpg version.
    """
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE listings
            SET
                status = 'published',
                from_chat_id_channel = $1,
                message_id_channel   = $2,
                last_error           = NULL
            WHERE listing_id = $3
            """,
            int(stored_chat_id) if stored_chat_id is not None else None,
            int(stored_msg_id) if stored_msg_id is not None else None,
            listing_id,
        )


PAGE_SIZE = 10
# friendly labels for file types
FILE_TYPE_LABELS = {
    "text": "📝 text",
    "document": "📄 document",
    "photo": "🖼️ photo",
    "video": "🎬 video",
    "animation": "🎞️ animation",
    "audio": "🎧 audio",
    "voice": "🎙️ voice",
    "video_note": "📹 video_note",
    "": "📎 unknown",
    None: "📎 unknown",
}

def format_listing_line(l):
    """
    Given listing dict `l`, return a short multi-line string including type and price.
    """
    ftype = (l.get("file_type") or "").lower()
    flabel = FILE_TYPE_LABELS.get(ftype, f"📎 {ftype}")
    title = l.get("title", "(no title)")
    price = l.get("price", 0)
    lid = l.get("listing_id")
    # price may be Decimal — format to 2 decimals
    try:
        price_str = f"{price:.2f}"
    except Exception:
        price_str = str(price)
    return f"📦 {title}\n{flabel} — 💰 {price_str} coins\nid: {lid}"

# friendly short labels (emoji only used in button to save space)
FILE_TYPE_EMOJI = {
    "text": "📝",
    "document": "📄",
    "photo": "🖼️",
    "video": "🎬",
    "animation": "🎞️",
    "audio": "🎧",
    "voice": "🎙️",
    "video_note": "📹",
    "": "📎",
    None: "📎",
}

def safe_cb(data: str) -> str:
    """Ensure callback_data <= 64 chars (simple truncation)."""
    if len(data) <= 64:
        return data
    return data[:60] + "…"  # keep it short; avoid exceeding Telegram limit
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from html import escape as html_escape
from typing import List

# assumes safe_cb(data: str) -> str and FILE_TYPE_EMOJI dict exist in your module

def seller_list_caption(sellers_page: List[dict], page_idx: int, total_pages: int) -> str:
    """
    Returns an HTML-safe caption for a sellers page.
    Use: bot.send_message(chat_id, seller_list_caption(...), parse_mode="HTML", reply_markup=keyboard)
    """
    lines = []
    for s in sellers_page:
        appid = html_escape((s.get("appid_2") or s.get("appid_1") or "unknown").strip())
        count = int(s.get("count", 0))
        lines.append(f"• <b>{appid}</b> — <i>{count} listings</i>")
    header = f"<b>Sellers</b> — page <code>{page_idx+1}</code> of <code>{total_pages}</code>\n\n"
    return header + "\n".join(lines)


def seller_list_keyboard(sellers_page: List[dict], page_idx: int, total_pages: int) -> InlineKeyboardMarkup:
    """
    Modern seller list keyboard:
      - Each seller gets one row with their appid and count
      - Pagination: First | Prev | (Page X/Y) | Next | Last
    Keeps callback_data <= 64 by using safe_cb.
    """
    rows = []
    # seller rows
    for s in sellers_page:
        appid = (s.get("appid_2") or s.get("appid_1") or "").strip() or "unknown"
        label = f"{appid}  ({s.get('count', 0)})"
        cb = safe_cb(f"seller:{appid}:{page_idx}")
        rows.append([InlineKeyboardButton(text=label, callback_data=cb)])

    # navigation row
    nav = []
    # first page
    if page_idx > 0:
        nav.append(InlineKeyboardButton(text="⏮ First", callback_data=safe_cb(f"sellerpage:0")))
        nav.append(InlineKeyboardButton(text="⬅ Prev", callback_data=safe_cb(f"sellerpage:{page_idx-1}")))
    # current page indicator (non-destructive callback)
    nav.append(InlineKeyboardButton(text=f"Page {page_idx+1}/{total_pages}", callback_data=safe_cb(f"nop:page:{page_idx}")))
    if page_idx < total_pages - 1:
        nav.append(InlineKeyboardButton(text="Next ➡", callback_data=safe_cb(f"sellerpage:{page_idx+1}")))
        nav.append(InlineKeyboardButton(text="Last ⏭", callback_data=safe_cb(f"sellerpage:{total_pages-1}")))
    if nav:
        rows.append(nav)
        rows.append([InlineKeyboardButton(text="⬅️ Back to MainMenu", callback_data="action:back_to_start")])


    return InlineKeyboardMarkup(inline_keyboard=rows)


def listings_page_caption(listings_page: List[dict], seller_appid: str, page_idx: int, total_pages: int) -> str:
    """
    Returns HTML caption for a seller's listings page.
    Example output:
      Listings by <b>SAA0001</b> — page <code>1</code>/<code>3</code>
      📦 <b>Title 1</b> — 🖼️ photo — <b>💰 5.00 coins</b>
      ...
    """
    header = f"Listings by <b>{html_escape(seller_appid)}</b> — page <code>{page_idx+1}</code>/<code>{total_pages}</code>\n\n"
    lines = []
    for l in listings_page:
        title = html_escape(l.get("title", "(no title)"))
        ftype = (l.get("file_type") or "").lower()
        emoji = FILE_TYPE_EMOJI.get(ftype, "📎")
        try:
            price = f"{l.get('price', 0):.2f}"
        except Exception:
            price = html_escape(str(l.get("price", "0")))
        lid = html_escape(str(l.get("listing_id", "")))
        lines.append(f"📦 <b>{title}</b>\n{emoji} — <b>💰 {price} coins</b>\n<code>id: {lid}</code>")
    return header + "\n\n".join(lines)
# imports (put near top of your module)
def trim_middle(text: str, max_len: int = 12) -> str:
    """
    Trim a string from the middle if it exceeds max_len.
    Example:
      "ThisIsVeryLong" -> "This…Long"
    """
    if len(text) <= max_len:
        return text

    keep = max_len - 1      # minus 1 for the "…"
    left = keep // 2
    right = keep - left
    return text[:left] + "*" + text[-right:]

def listings_page_keyboard(listings_page: list, seller_appid: str, page_idx: int, total_pages: int, seller_appid_is_album=False) -> InlineKeyboardMarkup:
    """
    Each listing row: Buy <emoji> — <price>
    One 'Buy all' where callback_data is either:
      - buyall_album:<encoded_album>:<page>
      - buyall_seller:<seller_appid>:<page>
    Pagination buttons use album:... or seller:... (unchanged).
    """
    rows = []
    for l in listings_page:
        title = l.get("title") or ""
        short_title = trim_middle(title, 12)
        ftype = (l.get("file_type") or "").lower()
        emoji = FILE_TYPE_EMOJI.get(ftype, "📎")
        try:
            price_str = f"{Decimal(l.get('price') or 0):.2f}"
        except Exception:
            price_str = str(l.get("price", "0"))

        label = f"Buy {emoji} {short_title} — {price_str}"

        rows.append([
            InlineKeyboardButton(
                text=label,
                callback_data=safe_cb(f"buy:{l['listing_id']}")
            )
        ])

    # Build buyall callback depending on mode
    if seller_appid_is_album:
        # encode album so callback parsing is safe
        enc_album = urlp.quote_plus(str(seller_appid))
        buyall_cb = safe_cb(f"buyall_album:{enc_album}:{page_idx}")
    else:
        buyall_cb = safe_cb(f"buyall_seller:{seller_appid}:{page_idx}")

    rows.append([InlineKeyboardButton(text="🛒 Buy all on this page", callback_data=buyall_cb)])

    # Pagination row
    nav = []
    if page_idx > 0:
        if seller_appid_is_album:
            first_cb = f"album:{enc_album}:0"
            prev_cb = f"album:{enc_album}:{page_idx-1}"
        else:
            first_cb = f"seller:{seller_appid}:0"
            prev_cb = f"seller:{seller_appid}:{page_idx-1}"

        nav.append(InlineKeyboardButton(text="⏮ First", callback_data=safe_cb(first_cb)))
        nav.append(InlineKeyboardButton(text="⬅ Prev", callback_data=safe_cb(prev_cb)))

    nav.append(InlineKeyboardButton(text=f"Page {page_idx+1}/{total_pages}", callback_data=safe_cb(f"nop:listpage:{page_idx}")))

    if page_idx < total_pages - 1:
        if seller_appid_is_album:
            next_cb = f"album:{enc_album}:{page_idx+1}"
            last_cb = f"album:{enc_album}:{total_pages-1}"
        else:
            next_cb = f"seller:{seller_appid}:{page_idx+1}"
            last_cb = f"seller:{seller_appid}:{total_pages-1}"

        nav.append(InlineKeyboardButton(text="Next ➡", callback_data=safe_cb(next_cb)))
        nav.append(InlineKeyboardButton(text="Last ⏭", callback_data=safe_cb(last_cb)))

    if nav:
        rows.append(nav)
        rows.append([InlineKeyboardButton(text="⬅️ Back to MainMenu", callback_data="action:back_to_start")])

    return InlineKeyboardMarkup(inline_keyboard=rows)

def paginate_list(items, page_idx, page_size=PAGE_SIZE):
    total = len(items)
    total_pages = (total + page_size - 1) // page_size
    start = page_idx * page_size
    return items[start:start+page_size], total_pages

async def deliver_listing_to_user(bot, target, buyer_id):
    """
    Deliver stored file/message/text to buyer.

    Priority:
      1. text content -> send_message(protect_content=True)
      2. direct file_id -> send_* with protect_content=True
      3. try copy_message from user-original (from_chat_id_user/message_id_user)
      4. then try copy_message from storage channel (from_chat_id_channel/message_id_channel)
      5. fallback -> send seller appid / error notice
    """
    def get_str(k):
        v = target.get(k)
        return v if v is not None else ""

    def to_int_or_none(v):
        try:
            return int(v)
        except Exception:
            return None

    file_type = (get_str("file_type") or "").lower()
    file_id = get_str("file_id")
    title = get_str("title") or ""
    text_body = get_str("file_text") or get_str("content") or ""

    # 1) Text content
    if file_type == "text" and text_body:
        try:
            await bot.send_message(chat_id=buyer_id, text=text_body, protect_content=True)
            return
        except Exception as exc:
            print("deliver: failed to send text:", exc)

    # 2) If we have a direct file_id, send using appropriate send_* with protect_content
    if file_id:
        try:
            if file_type == "document":
                await bot.send_document(chat_id=buyer_id, document=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "photo":
                await bot.send_photo(chat_id=buyer_id, photo=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "audio":
                await bot.send_audio(chat_id=buyer_id, audio=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "voice":
                await bot.send_voice(chat_id=buyer_id, voice=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "video":
                await bot.send_video(chat_id=buyer_id, video=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "animation":
                await bot.send_animation(chat_id=buyer_id, animation=file_id, caption=title or None, protect_content=True)
                return
            if file_type == "video_note":
                # video notes don't accept caption
                await bot.send_video_note(chat_id=buyer_id, video_note=file_id, protect_content=True)
                return

            # generic fallback attempt as document
            await bot.send_document(chat_id=buyer_id, document=file_id, caption=title or None, protect_content=True)
            return

        except Exception as exc:
            print("deliver: failed to send by file_id:", exc)

    # 3) Try copy_message from user-original location first
    # prefer user-stored ids: from_chat_id_user / message_id_user
    user_chat = get_str("from_chat_id_user") or get_str("from_chat_id")  # fallback to legacy
    user_msg = get_str("message_id_user") or get_str("message_id")      # fallback to legacy

    channel_chat = get_str("from_chat_id_channel")
    channel_msg = get_str("message_id_channel")

    # attempt helper to copy from a given chat/msg
    async def try_copy(from_chat_raw, from_msg_raw):
        if not from_chat_raw or not from_msg_raw:
            return False
        try:
            from_chat = to_int_or_none(from_chat_raw)
            from_msg = to_int_or_none(from_msg_raw)
            if from_chat is None or from_msg is None:
                return False
            await bot.copy_message(chat_id=buyer_id, from_chat_id=from_chat, message_id=from_msg)
            return True
        except Exception as exc:
            print(f"deliver: copy_message failed from {from_chat_raw}/{from_msg_raw}: {exc}")
            return False

    # Try user copy first
    if await try_copy(user_chat, user_msg):
        return

    # Then try storage channel copy (if different)
    if await try_copy(channel_chat, channel_msg):
        return

    # Optional: if copy_message fails but we have file_id, we already tried send_* above.
    # If still nothing succeeded, final fallback: provide seller contact/appid
    try:
        seller_appid = target.get("appid_2") or target.get("appid_1") or target.get("seller_id") or "unknown"
        await bot.send_message(
            chat_id=buyer_id,
            text=f"Unable to deliver content automatically. Please contact the seller via their app id: {seller_appid}"
        )
    except Exception as exc:
        print("deliver: final fallback failed:", exc)
        try:
            await bot.send_message(chat_id=buyer_id, text="Unable to deliver content automatically. Please contact the seller.")
        except Exception:
            print("deliver: final fallback second attempt failed:", exc)

# Helper: extract file info from a Telegram Message object
# def extract_file_info_from_message(msg: types.Message):
#     file_type = ""
#     file_id = ""
#     file_text = ""
#     title_hint = ""

#     # text / caption-only
#     if msg.text or (msg.caption and not any([
#         msg.document, msg.photo, msg.video, msg.audio, msg.voice, msg.animation, msg.video_note
#     ])):
#         file_type = "text"
#         file_text = msg.text or msg.caption or ""
#         title_hint = (file_text[:40] + "...") if file_text else ""
#     elif msg.document:
#         file_type = "document"
#         file_id = msg.document.file_id
#         title_hint = (msg.document.file_name or "")[:40]
#     elif msg.photo:
#         file_type = "photo"
#         file_id = msg.photo[-1].file_id
#         title_hint = (msg.caption or "")[:40]
#     elif msg.video:
#         file_type = "video"
#         file_id = msg.video.file_id
#         title_hint = (msg.caption or "")[:40]
#     elif msg.animation:
#         file_type = "animation"
#         file_id = msg.animation.file_id
#         title_hint = (msg.caption or "")[:40]
#     elif msg.video_note:
#         file_type = "video_note"
#         file_id = msg.video_note.file_id
#         title_hint = ""
#     elif msg.audio:
#         file_type = "audio"
#         file_id = msg.audio.file_id
#         title_hint = (msg.caption or "")[:40]
#     elif msg.voice:
#         file_type = "voice"
#         file_id = msg.voice.file_id
#         title_hint = (msg.caption or "")[:40]
#     else:
#         file_type = ""

#     from_chat_id = str(msg.chat.id) if msg.chat and msg.message_id else ""
#     message_id = str(msg.message_id) if msg.message_id else ""
#     return file_type, file_id, file_text, from_chat_id, message_id, title_hint