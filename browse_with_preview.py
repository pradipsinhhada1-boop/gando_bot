
import html
from urllib.parse import quote_plus, unquote_plus
from aiogram import types
from storage import read_listings
from io import BytesIO
from aiogram.types import InputFile
from aiogram.exceptions import TelegramBadRequest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError

import aiohttp,tempfile
from urllib.parse import urlparse, urlunparse

import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from aiogram.exceptions import TelegramBadRequest

DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"   # must match migration output

from storage import read_listings, update_listing_by_id
from config import STORAGE_CHANNEL_ID
from aiogram.types import InputMediaPhoto
from aiogram.exceptions import TelegramBadRequest

import asyncpg

# Helper to extract file_id and message_id from either dict or Message
def extract_upload_result_info(sent):
    """
    Accepts either:
      - a dict (parsed JSON from raw HTTP send) OR
      - an aiogram.types.Message object
    Returns (stored_msg_id (str|int|None), uploaded_file_id (str|None))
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
            # aiogram Message.photo is list-like; last is largest
            return (getattr(sent, "message_id", None) or getattr(sent, "id", None), sent.photo[-1].file_id)
        # Sometimes aiogram might return message under .result for some wrappers
        if hasattr(sent, "result") and getattr(sent.result, "photo", None):
            return (getattr(sent.result, "message_id", None), sent.result.photo[-1].file_id)
        return (getattr(sent, "message_id", None) or getattr(sent, "id", None), None)
    except Exception:
        return (None, None)

# show albums menu (pages of album buttons if many)
async def cb_action_browse_albums_preview(callback: types.CallbackQuery):
    await callback.answer()
    listings = await read_listings()
    # collect albums with counts
    albums = {}
    for l in listings:
        a = (l.get("album") or "").strip()
        if not a:
            continue
        albums.setdefault(a, 0)
        albums[a] += 1

    if not albums:
        await callback.message.reply("No albums available.")
        return

    kb = []
    for album_name, cnt in sorted(albums.items(), key=lambda x: (-x[1], x[0])):
        cb = f"album_preview:{quote_plus(album_name)}:0"   # index 0 when opening album
        kb.append([types.InlineKeyboardButton(text=f"{album_name} ({cnt})", callback_data=cb)])

    kb.append([types.InlineKeyboardButton(text="⬅️ Back to MainMenu", callback_data="action:back_to_start")])
    await callback.message.reply("Select an album to browse:", reply_markup=types.InlineKeyboardMarkup(inline_keyboard=kb))

# show albums menu (pages of album buttons if many)
async def cb_action_browse_sellers_preview(callback: types.CallbackQuery):
    await callback.answer()
    listings = await read_listings()
    # collect albums with counts
    sellers = {}
    for l in listings:
        a = (l.get("appid_2") or "").strip()
        if not a:
            continue
        sellers.setdefault(a, 0)
        sellers[a] += 1

    if not sellers:
        await callback.message.reply("No albums available.")
        return

    kb = []
    for seller_name, cnt in sorted(sellers.items(), key=lambda x: (-x[1], x[0])):
        cb = f"seller_preview:{quote_plus(seller_name)}:0"   # index 0 when opening album
        kb.append([types.InlineKeyboardButton(text=f"{seller_name} ({cnt})", callback_data=cb)])

    kb.append([types.InlineKeyboardButton(text="⬅️ Back to MainMenu", callback_data="action:back_to_start")])
    await callback.message.reply("Select a seller to browse:", reply_markup=types.InlineKeyboardMarkup(inline_keyboard=kb))
# # --- inside your cb_album_view_preview file: ---
# async def download_telegram_file_to_path(bot, file_id, dest_path=None, *, log_prefix=""):
#     """
#     Download a Telegram file identified by file_id and save bytes to dest_path.
#     - bot: aiogram Bot instance (e.g., callback.bot or your Bot)
#     - file_id: Telegram file_id (thumbnail/file/etc)
#     - dest_path: target filepath (str). If None, a temp file will be created and returned.
#     Returns the path (str) on success, else None.
#     """
#     tmp_created = False
#     if dest_path is None:
#         tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
#         dest_path = tmp.name
#         tmp.close()
#         tmp_created = True

#     try:
#         # 1) Get file metadata
#         f = await bot.get_file(file_id)
#         file_path = getattr(f, "file_path", None)
#         if not file_path:
#             print(log_prefix, "get_file returned no file_path for", file_id)
#             return None

#         # 2) Build candidate URLs
#         token = getattr(bot, "token", None)
#         urls_to_try = []
#         if file_path.startswith("http://") or file_path.startswith("https://"):
#             urls_to_try.append(file_path)
#         else:
#             if token:
#                 urls_to_try.append(f"https://api.telegram.org/file/bot{token}/{file_path}")

#         # helper to remove port from netloc
#         def sanitize_url_strip_port(url):
#             try:
#                 p = urlparse(url)
#                 host = p.hostname or ""
#                 new_netloc = host
#                 if p.username:
#                     new_netloc = f"{p.username}@{host}"
#                 return urlunparse(p._replace(netloc=new_netloc))
#             except Exception:
#                 return url

#         # 3) Try HTTP download(s)
#         data_bytes = None
#         for url in urls_to_try:
#             try:
#                 async with aiohttp.ClientSession() as session:
#                     async with session.get(url) as resp:
#                         if resp.status == 200:
#                             data_bytes = await resp.read()
#                             break
#                         else:
#                             print(log_prefix, "HTTP download status", resp.status, "for url:", url)
#             except Exception as e_http:
#                 # try sanitized URL if possible
#                 san = sanitize_url_strip_port(url)
#                 if san != url:
#                     try:
#                         async with aiohttp.ClientSession() as session:
#                             async with session.get(san) as resp2:
#                                 if resp2.status == 200:
#                                     data_bytes = await resp2.read()
#                                     break
#                                 else:
#                                     print(log_prefix, "Sanitized HTTP status", resp2.status, "for url:", san)
#                     except Exception as e_san:
#                         print(log_prefix, "Sanitized attempt failed:", e_san, "for url:", san)
#                 else:
#                     print(log_prefix, "HTTP attempt failed:", e_http, "for url:", url)

#         # 4) Fallback to bot.download_file if HTTP didn't produce bytes
#         if data_bytes is None:
#             try:
#                 downloaded = await bot.download_file(file_path)
#                 if hasattr(downloaded, "read"):
#                     data_bytes = downloaded.read()
#                 elif isinstance(downloaded, (bytes, bytearray)):
#                     data_bytes = bytes(downloaded)
#                 else:
#                     try:
#                         data_bytes = bytes(downloaded)
#                     except Exception:
#                         data_bytes = None
#             except Exception as e_df:
#                 print(log_prefix, "bot.download_file fallback failed:", e_df, "file_path:", file_path)

#         if not data_bytes:
#             print(log_prefix, "Failed to obtain bytes for file_id:", file_id, "file_path:", file_path)
#             return None

#         # 5) Write to dest_path
#         with open(dest_path, "wb") as fo:
#             fo.write(data_bytes)

#         return dest_path

#     except Exception as e:
#         print(log_prefix, "Unhandled error downloading file_id:", file_id, "error:", e)
#         # cleanup if we created tempfile
#         if tmp_created and os.path.exists(dest_path):
#             try:
#                 os.remove(dest_path)
#             except Exception:
#                 pass
#         return None
THUMB_DIR = Path("thumbnails")
THUMB_DIR.mkdir(parents=True, exist_ok=True)
import aiohttp
import os
import json

async def send_photo_via_http(bot, chat_id, file_path, *, log_prefix=""):
    """
    Upload `file_path` to Telegram using raw HTTP multipart POST to sendPhoto.
    Returns the 'result' dict from Telegram on success, else None.
    """
    try:
        token = getattr(bot, "token", None)
        if not token:
            print(log_prefix, "Bot token missing")
            return None

        url = f"https://api.telegram.org/bot{token}/sendPhoto"
        filename = os.path.basename(file_path) or "photo.jpg"
        # Use sync open inside async function — fine for short uploads
        with open(file_path, "rb") as fh:
            form = aiohttp.FormData()
            form.add_field("chat_id", str(chat_id))
            # content_type can be guessed or forced; jpeg is safe for thumbnails
            form.add_field("photo", fh, filename=filename, content_type="image/jpeg")

            timeout = aiohttp.ClientTimeout(total=60)
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                async with sess.post(url, data=form) as resp:
                    text = await resp.text()
                    try:
                        j = json.loads(text)
                    except Exception:
                        print(log_prefix, "Non-JSON response uploading photo:", text[:200])
                        return None

                    if not j.get("ok"):
                        print(log_prefix, "Telegram API returned ok=false uploading photo:", j)
                        return None

                    return j.get("result")
    except Exception as e:
        print(log_prefix, "Exception in send_photo_via_http:", repr(e))
        return None

# Assumes you already created get_pg_pool()
# If not, we will plug it in afterwards.
_pg_pool = None

async def get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(
            user="gando_user",
            password="gando_pass",
            database="gando",
            host="localhost",
            port=5432,
            min_size=1,
            max_size=5
        )
    return _pg_pool

async def _save_preview_fields_to_db(listing_id: str, from_chat: str, msg_id: str, preview_file_id: str):
    """
    Update preview-related fields in the listings table (PostgreSQL version).
    """
    sql = """
        UPDATE listings
        SET
            from_chat_id_channel_preview = $1,
            message_id_channel_preview   = $2,
            preview_upload_file_id       = $3
        WHERE listing_id = $4
    """

    try:
        pool = await get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                sql,
                int(from_chat) if from_chat else None,
                int(msg_id) if msg_id else None,
                preview_file_id if preview_file_id else None,
                listing_id
            )
        #print(f"[DB] saved preview fields for {listing_id} -> {from_chat},{msg_id},{preview_file_id}")

    except Exception as e:
        print(f"[DB] failed to save preview fields for {listing_id}: {e}")


def _sanitize_url_strip_port(url: str) -> str:
    try:
        p = urlparse(url)
        host = p.hostname or ""
        new_netloc = host
        if p.username:
            new_netloc = f"{p.username}@{host}"
        return urlunparse(p._replace(netloc=new_netloc))
    except Exception:
        return url

async def _download_telegram_file_to_path(bot, file_id: str, dest_path: str, log_prefix=""):
    """
    Robust download of Telegram file identified by file_id.
    Writes to dest_path (overwrites). Returns True on success.
    """
    try:
        print(log_prefix, "download attempt for file_id:", file_id)
        f = await bot.get_file(file_id)
        file_path = getattr(f, "file_path", None)
        print(log_prefix, "get_file returned file_path:", repr(file_path))
        if not file_path:
            return False

        token = getattr(bot, "token", None)
        candidates = []
        if isinstance(file_path, str) and (file_path.startswith("http://") or file_path.startswith("https://")):
            candidates.append(file_path)
        elif token:
            candidates.append(f"https://api.telegram.org/file/bot{token}/{file_path}")

        data_bytes = None
        for url in candidates:
            try:
                async with aiohttp.ClientSession() as sess:
                    async with sess.get(url) as resp:
                        print(log_prefix, "HTTP GET", url, "->", resp.status)
                        if resp.status == 200:
                            data_bytes = await resp.read()
                            break
                        else:
                            txt = await resp.text()
                            print(log_prefix, "non-200 snippet:", txt[:200])
            except Exception as e:
                print(log_prefix, "HTTP GET failed for", url, ":", repr(e))
                san = _sanitize_url_strip_port(url)
                if san != url:
                    try:
                        async with aiohttp.ClientSession() as sess:
                            async with sess.get(san) as resp2:
                                print(log_prefix, "Sanitized GET", san, "->", resp2.status)
                                if resp2.status == 200:
                                    data_bytes = await resp2.read()
                                    break
                                else:
                                    txt2 = await resp2.text()
                                    print(log_prefix, "sanitized non-200 snippet:", txt2[:200])
                    except Exception as e2:
                        print(log_prefix, "Sanitized GET failed:", repr(e2))

        # fallback to aiogram's download_file
        if data_bytes is None:
            try:
                print(log_prefix, "Falling back to bot.download_file(file_path):", file_path)
                downloaded = await bot.download_file(file_path)
                if hasattr(downloaded, "read"):
                    data_bytes = downloaded.read()
                elif isinstance(downloaded, (bytes, bytearray)):
                    data_bytes = bytes(downloaded)
                else:
                    try:
                        data_bytes = bytes(downloaded)
                    except Exception:
                        data_bytes = None
            except Exception as e_df:
                print(log_prefix, "bot.download_file fallback failed:", repr(e_df))

        if not data_bytes:
            print(log_prefix, "No bytes obtained for file_id:", file_id)
            return False

        # write to dest_path (persist)
        os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
        with open(dest_path, "wb") as fo:
            fo.write(data_bytes)

        print(log_prefix, "Saved file to:", dest_path)
        return True

    except Exception as e:
        print(log_prefix, "Unhandled download error for file_id:", file_id, e)
        return False

async def cb_album_view_preview(callback: types.CallbackQuery):
    await callback.answer()
    try:
        _, quoted_album, idx_s = callback.data.split(":", 2)
        album = unquote_plus(quoted_album)
        idx = int(idx_s)
    except Exception:
        await callback.message.reply("Invalid album selection.")
        return

    listings = await read_listings()
    album_items = [l for l in listings if (l.get("album") or "").strip() == album]
    if not album_items:
        await callback.message.reply("This album appears empty.")
        return

    # clamp index
    if idx < 0:
        idx = 0
    if idx >= len(album_items):
        idx = len(album_items) - 1

    item = album_items[idx]
    listing_id = str(item.get("listing_id") or "unknown")

    # quick caption
    caption = f"<b>{html.escape(item.get('title') or 'listing')}</b>\n"
    caption += f"<i>Album:</i> {html.escape(album)}\n"
    if item.get("price") is not None:
        caption += f"<b>Price:</b> {item.get('price')} coins\n"

    # show duration in mm:ss (or H:MM:SS if long)
    if item.get("duration"):
        try:
            total_seconds = int(item.get("duration"))
            if total_seconds >= 3600:
                hrs, rem = divmod(total_seconds, 3600)
                mins, secs = divmod(rem, 60)
                caption += f"⏱️ {hrs:d}:{mins:02d}:{secs:02d}\n"
            else:
                mins, secs = divmod(total_seconds, 60)
                caption += f"⏱️ {mins:02d}:{secs:02d}\n"
        except Exception:
            # fallback to raw value if something odd
            caption += f"⏱️ {html.escape(str(item.get('duration')))}s\n"

    if item.get("file_size"):
        try:
            fs = int(item.get("file_size"))
            if fs >= 1024 * 1024:
                caption += f"💾 {fs / (1024*1024):.2f} MB\n"
            elif fs >= 1024:
                caption += f"💾 {fs / 1024:.2f} KB\n"
            else:
                caption += f"💾 {fs} bytes\n"
        except Exception:
            caption += f"💾 {html.escape(str(item.get('file_size')))}\n"

    prev_idx = max(0, idx - 1)
    next_idx = min(len(album_items) - 1, idx + 1)

    # build nav row but omit prev or next when at edges
    nav_row = []
    if idx > 0:
        nav_row.append(types.InlineKeyboardButton(
            text="⬅️ Prev",
            callback_data=f"album_preview:{quote_plus(album)}:{prev_idx}"
        ))
    # only add Next if not at last
    if idx < len(album_items) - 1:
        nav_row.append(types.InlineKeyboardButton(
            text="Next ➡️",
            callback_data=f"album_preview:{quote_plus(album)}:{next_idx}"
        ))

    kb = []
    if nav_row:
        kb.append(nav_row)

    kb.append([
        types.InlineKeyboardButton(
            text="View seller listings",
            callback_data=f"seller_preview:{quote_plus(str(item.get('appid_2') or ''))}:0"
        ),
        types.InlineKeyboardButton(
            text="Buy",
            callback_data=f"buy:{item.get('listing_id')}"
        ),
    ])
    kb.append([types.InlineKeyboardButton(text="Back to albums", callback_data="action:browse_albums_preview")])

    markup = types.InlineKeyboardMarkup(inline_keyboard=kb)

    # Read the preview-related columns from the item/DB row (they may already exist in item)
    prev_upload_id = item.get("preview_upload_file_id") or (item.get("preview_uploaded_file_id") or "")
    prev_channel_chat = item.get("from_chat_id_channel_preview") or ""
    prev_channel_msg = item.get("message_id_channel_preview") or ""

    # 1) If preview_upload_file_id explicitly set to "no preview available" -> do nothing costly
    if str(prev_upload_id).lower() == "no preview available":
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return

    # 2) If preview_upload_file_id is present (sendable file_id) -> try to send it directly
    if prev_upload_id:
        try:
            await callback.message.reply_photo(prev_upload_id, caption=caption, reply_markup=markup, parse_mode="HTML")
            return
        except TelegramBadRequest as e:
            # likely stored id is malformed or not a photo; log and fall through to regeneration
            print(f"[{listing_id}] stored preview_upload_file_id rejected by Telegram: {e}. Will try regenerate.")
        except Exception as e:
            print(f"[{listing_id}] unexpected error sending stored preview_upload_file_id: {e}. Will try regenerate.")

    # 3) If channel preview ids exist (from_chat_id_channel_preview + message_id_channel_preview),
    #    attempt to use the channel-copied message to get a photo id (best-effort).
    if prev_channel_chat and prev_channel_msg:
        try:
            # Try to fetch the message? Bot API doesn't have getMessage; but we can attempt to copy the preview msg to the user
            # Simpler: try to copy the channel preview message into the user's chat as a preview-only copy (copy_message preserves file)
            try:
                copied_preview = await callback.bot.copy_message(
                    chat_id=callback.message.chat.id,
                    from_chat_id=int(prev_channel_chat),
                    message_id=int(prev_channel_msg),
                )
                # copying succeeded; attempt to show it (if it's a photo message it will be sent directly)
                # copy_message already delivered to user, so nothing further needed.
                return
            except Exception as e_copy:
                # copying preview message may fail (permissions). Log and continue to rebuild.
                print(f"[{listing_id}] can't copy stored preview channel message ({prev_channel_chat},{prev_channel_msg}): {e_copy}")
        except Exception as e:
            print(f"[{listing_id}] unexpected while trying to use channel preview message: {e}")

    # 4) Now we are in the "blank" case — we must try a one-time expensive generation:
    #    find a thumbnail file_id from the listing row (prefer preview_file_id then thumb dict)
    thumb_candidates = []
    if item.get("preview_file_id"):
        thumb_candidates.append(item.get("preview_file_id"))
    # 'thumb' might be stored as dict or JSON
    th = item.get("thumb")
    if isinstance(th, dict) and th.get("file_id"):
        thumb_candidates.append(th.get("file_id"))
    elif isinstance(th, str):
        # maybe the DB stores JSON-string; try parse? keep simple: add string
        thumb_candidates.append(th)

    # Also check `file_type == video` and `item` might have 'file_id' (video) and separate 'preview_file_id' is preferred.
    # If no preview candidate exists, mark as "no preview available" to avoid repeated work.
    if not thumb_candidates:
        print(f"[{listing_id}] no thumbnail candidates found in listing row; marking no-preview.")
        # persist "no preview available" to DB
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        # Also update in-memory item to avoid repeated attempts in this runtime
        item["preview_upload_file_id"] = "no preview available"
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return

    # Deduplicate and keep order
    seen = set()
    thumb_candidates = [c for c in thumb_candidates if c and (c not in seen and not seen.add(c))]

    # Try each candidate: download -> save to thumbnails/<listing_id>.jpg -> upload to STORAGE_CHANNEL_ID -> persist DB
    successful = False
    dest_path = str(THUMB_DIR / f"{listing_id}.jpg")

    for cand in thumb_candidates:
        try:
            ok = await _download_telegram_file_to_path(callback.bot, cand, dest_path, log_prefix=f"[listing {listing_id}]")
            if not ok:
                print(f"[{listing_id}] download failed for candidate {cand}")
                continue

            # Attempt upload (prefer raw HTTP multipart helper to avoid validator issues)
            sent_result = None
            try:
                sent_result = await send_photo_via_http(callback.bot, STORAGE_CHANNEL_ID, dest_path, log_prefix=f"[{listing_id}]")
            except Exception as e_http:
                print(f"[{listing_id}] raw HTTP upload raised: {e_http!r}; trying aiogram.send_photo fallback")
                try:
                    with open(dest_path, "rb") as fh:
                        sent_result = await callback.bot.send_photo(chat_id=int(STORAGE_CHANNEL_ID), photo=fh, caption=None)
                except Exception as e_ai:
                    print(f"[{listing_id}] aiogram send_photo fallback failed: {e_ai!r}")
                    sent_result = None

            # --- DEBUG: always print raw upload result so you see its exact shape ---
            print(f"[{listing_id}] upload raw result: {sent_result!r}")

            # Now extract ids robustly (works for both dict and Message)
            stored_msg_id, uploaded_file_id = extract_upload_result_info(sent_result)

            if uploaded_file_id and stored_msg_id:
                # Success -> persist and respond (only once)
                await _save_preview_fields_to_db(listing_id, str(STORAGE_CHANNEL_ID), str(stored_msg_id), uploaded_file_id)
                item["from_chat_id_channel_preview"] = str(STORAGE_CHANNEL_ID)
                item["message_id_channel_preview"] = str(stored_msg_id)
                item["preview_upload_file_id"] = uploaded_file_id

                # send preview to user using the new file id (cheap)
                try:
                    await callback.message.reply_photo(uploaded_file_id, caption=caption, reply_markup=markup, parse_mode="HTML")
                except Exception:
                    # fallback: send local file path
                    await callback.message.reply_photo(photo=dest_path, caption=caption, reply_markup=markup, parse_mode="HTML")

                successful = True
                break  # done for-loop — one-time generation complete

            else:
                # Upload failed (no uploaded_file_id)
                had_existing = bool(item.get("preview_upload_file_id") and str(item.get("preview_upload_file_id")).strip() and
                                    str(item.get("preview_upload_file_id")).lower() != "no preview available")
                if had_existing:
                    print(f"[{listing_id}] upload didn't return file_id, but existing preview exists; leaving DB unchanged.")
                    # try to send existing preview to user
                    try:
                        await callback.message.reply_photo(item.get("preview_upload_file_id"), caption=caption, reply_markup=markup, parse_mode="HTML")
                    except Exception:
                        await callback.message.reply(caption + "\n\n[Preview temporarily unavailable]", reply_markup=markup, parse_mode="HTML")
                    successful = True  # avoid marking "no preview available"
                    break
                else:
                    # mark as no preview to prevent repeated costly attempts
                    print(f"[{listing_id}] upload failed and no prior preview exists -> marking 'no preview available'")
                    await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
                    item["preview_upload_file_id"] = "no preview available"
                    await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
                    return

        except Exception as e_cand:
            print(f"[{listing_id}] unexpected error handling candidate {cand}: {e_cand}")
            continue

    # after loop
    if not successful:
        # All candidates failed -> mark as no preview available so we won't retry.
        print(f"[{listing_id}] all thumbnail candidates exhausted and none could be used; writing 'no preview available'.")
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        item["preview_upload_file_id"] = "no preview available"
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return
    # done
    return

async def cb_seller_view_preview(callback: types.CallbackQuery):
    await callback.answer()
    try:
        _, quoted_seller, idx_s = callback.data.split(":", 2)
        seller = unquote_plus(quoted_seller)
        idx = int(idx_s)
    except Exception:
        await callback.message.reply("Invalid seller selection.")
        return

    listings = await read_listings()
    seller_items = [l for l in listings if (l.get("appid_2") or "").strip() == seller]
    if not seller_items:
        await callback.message.reply("This seller have no listings.")
        return

    # clamp index
    if idx < 0:
        idx = 0
    if idx >= len(seller_items):
        idx = len(seller_items) - 1

    item = seller_items[idx]
    listing_id = str(item.get("listing_id") or "unknown")
    album = (item.get("album") or "").strip()
    # quick caption
    caption = f"<b>{html.escape(item.get('title') or 'listing')}</b>\n"
    caption += f"<i>Album:</i> {html.escape(album)}\n"
    caption += f"<i>Seller:</i> {html.escape(seller)}\n"
    if item.get("price") is not None:
        caption += f"<b>Price:</b> {item.get('price')} coins\n"

    # show duration in mm:ss (or H:MM:SS if long)
    if item.get("duration"):
        try:
            total_seconds = int(item.get("duration"))
            if total_seconds >= 3600:
                hrs, rem = divmod(total_seconds, 3600)
                mins, secs = divmod(rem, 60)
                caption += f"⏱️ {hrs:d}:{mins:02d}:{secs:02d}\n"
            else:
                mins, secs = divmod(total_seconds, 60)
                caption += f"⏱️ {mins:02d}:{secs:02d}\n"
        except Exception:
            # fallback to raw value if something odd
            caption += f"⏱️ {html.escape(str(item.get('duration')))}s\n"

    if item.get("file_size"):
        try:
            fs = int(item.get("file_size"))
            if fs >= 1024 * 1024:
                caption += f"💾 {fs / (1024*1024):.2f} MB\n"
            elif fs >= 1024:
                caption += f"💾 {fs / 1024:.2f} KB\n"
            else:
                caption += f"💾 {fs} bytes\n"
        except Exception:
            caption += f"💾 {html.escape(str(item.get('file_size')))}\n"

    prev_idx = max(0, idx - 1)
    next_idx = min(len(seller_items) - 1, idx + 1)

    # build nav row but omit prev or next when at edges
    nav_row = []
    if idx > 0:
        nav_row.append(types.InlineKeyboardButton(
            text="⬅️ Prev",
            callback_data=f"seller_preview:{quote_plus(seller)}:{prev_idx}"
        ))
    # only add Next if not at last
    if idx < len(seller_items) - 1:
        nav_row.append(types.InlineKeyboardButton(
            text="Next ➡️",
            callback_data=f"seller_preview:{quote_plus(seller)}:{next_idx}"
        ))
    kb = []
    if nav_row:
        kb.append(nav_row)

    kb.append([
        types.InlineKeyboardButton(
            text="View This Album",
            callback_data=f"album_preview:{quote_plus(str(item.get('album') or ''))}:0"
        ),
        types.InlineKeyboardButton(
            text="Buy",
            callback_data=f"buy:{item.get('listing_id')}"
        ),
    ])
    kb.append([types.InlineKeyboardButton(text="Back to sellers", callback_data="action:browse_sellers_preview")])
    markup = types.InlineKeyboardMarkup(inline_keyboard=kb)

    # Read the preview-related columns from the item/DB row (they may already exist in item)
    prev_upload_id = item.get("preview_upload_file_id") or (item.get("preview_uploaded_file_id") or "")
    prev_channel_chat = item.get("from_chat_id_channel_preview") or ""
    prev_channel_msg = item.get("message_id_channel_preview") or ""

    # 1) If preview_upload_file_id explicitly set to "no preview available" -> do nothing costly
    if str(prev_upload_id).lower() == "no preview available":
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return

    # 2) If preview_upload_file_id is present (sendable file_id) -> try to send it directly
    if prev_upload_id:
        try:
            await callback.message.reply_photo(prev_upload_id, caption=caption, reply_markup=markup, parse_mode="HTML")
            return
        except TelegramBadRequest as e:
            # likely stored id is malformed or not a photo; log and fall through to regeneration
            print(f"[{listing_id}] stored preview_upload_file_id rejected by Telegram: {e}. Will try regenerate.")
        except Exception as e:
            print(f"[{listing_id}] unexpected error sending stored preview_upload_file_id: {e}. Will try regenerate.")

    # 3) If channel preview ids exist (from_chat_id_channel_preview + message_id_channel_preview),
    #    attempt to use the channel-copied message to get a photo id (best-effort).
    if prev_channel_chat and prev_channel_msg:
        try:
            # Try to fetch the message? Bot API doesn't have getMessage; but we can attempt to copy the preview msg to the user
            # Simpler: try to copy the channel preview message into the user's chat as a preview-only copy (copy_message preserves file)
            try:
                copied_preview = await callback.bot.copy_message(
                    chat_id=callback.message.chat.id,
                    from_chat_id=int(prev_channel_chat),
                    message_id=int(prev_channel_msg),
                )
                # copying succeeded; attempt to show it (if it's a photo message it will be sent directly)
                # copy_message already delivered to user, so nothing further needed.
                return
            except Exception as e_copy:
                # copying preview message may fail (permissions). Log and continue to rebuild.
                print(f"[{listing_id}] can't copy stored preview channel message ({prev_channel_chat},{prev_channel_msg}): {e_copy}")
        except Exception as e:
            print(f"[{listing_id}] unexpected while trying to use channel preview message: {e}")

    # 4) Now we are in the "blank" case — we must try a one-time expensive generation:
    #    find a thumbnail file_id from the listing row (prefer preview_file_id then thumb dict)
    thumb_candidates = []
    if item.get("preview_file_id"):
        thumb_candidates.append(item.get("preview_file_id"))
    # 'thumb' might be stored as dict or JSON
    th = item.get("thumb")
    if isinstance(th, dict) and th.get("file_id"):
        thumb_candidates.append(th.get("file_id"))
    elif isinstance(th, str):
        # maybe the DB stores JSON-string; try parse? keep simple: add string
        thumb_candidates.append(th)

    # Also check `file_type == video` and `item` might have 'file_id' (video) and separate 'preview_file_id' is preferred.
    # If no preview candidate exists, mark as "no preview available" to avoid repeated work.
    if not thumb_candidates:
        print(f"[{listing_id}] no thumbnail candidates found in listing row; marking no-preview.")
        # persist "no preview available" to DB
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        # Also update in-memory item to avoid repeated attempts in this runtime
        item["preview_upload_file_id"] = "no preview available"
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return

    # Deduplicate and keep order
    seen = set()
    thumb_candidates = [c for c in thumb_candidates if c and (c not in seen and not seen.add(c))]

    # Try each candidate: download -> save to thumbnails/<listing_id>.jpg -> upload to STORAGE_CHANNEL_ID -> persist DB
    successful = False
    dest_path = str(THUMB_DIR / f"{listing_id}.jpg")

    for cand in thumb_candidates:
        try:
            ok = await _download_telegram_file_to_path(callback.bot, cand, dest_path, log_prefix=f"[listing {listing_id}]")
            if not ok:
                print(f"[{listing_id}] download failed for candidate {cand}")
                continue

            # Attempt upload (prefer raw HTTP multipart helper to avoid validator issues)
            sent_result = None
            try:
                sent_result = await send_photo_via_http(callback.bot, STORAGE_CHANNEL_ID, dest_path, log_prefix=f"[{listing_id}]")
            except Exception as e_http:
                print(f"[{listing_id}] raw HTTP upload raised: {e_http!r}; trying aiogram.send_photo fallback")
                try:
                    with open(dest_path, "rb") as fh:
                        sent_result = await callback.bot.send_photo(chat_id=int(STORAGE_CHANNEL_ID), photo=fh, caption=None)
                except Exception as e_ai:
                    print(f"[{listing_id}] aiogram send_photo fallback failed: {e_ai!r}")
                    sent_result = None
            # --- DEBUG: always print raw upload result so you see its exact shape ---
            print(f"[{listing_id}] upload raw result: {sent_result!r}")
            # Now extract ids robustly (works for both dict and Message)
            stored_msg_id, uploaded_file_id = extract_upload_result_info(sent_result)
            if uploaded_file_id and stored_msg_id:
                # Success -> persist and respond (only once)
                await _save_preview_fields_to_db(listing_id, str(STORAGE_CHANNEL_ID), str(stored_msg_id), uploaded_file_id)
                item["from_chat_id_channel_preview"] = str(STORAGE_CHANNEL_ID)
                item["message_id_channel_preview"] = str(stored_msg_id)
                item["preview_upload_file_id"] = uploaded_file_id

                # send preview to user using the new file id (cheap)
                try:
                    await callback.message.reply_photo(uploaded_file_id, caption=caption, reply_markup=markup, parse_mode="HTML")
                except Exception:
                    # fallback: send local file path
                    await callback.message.reply_photo(photo=dest_path, caption=caption, reply_markup=markup, parse_mode="HTML")

                successful = True
                break  # done for-loop — one-time generation complete

            else:
                # Upload failed (no uploaded_file_id)
                had_existing = bool(item.get("preview_upload_file_id") and str(item.get("preview_upload_file_id")).strip() and
                                    str(item.get("preview_upload_file_id")).lower() != "no preview available")
                if had_existing:
                    print(f"[{listing_id}] upload didn't return file_id, but existing preview exists; leaving DB unchanged.")
                    # try to send existing preview to user
                    try:
                        await callback.message.reply_photo(item.get("preview_upload_file_id"), caption=caption, reply_markup=markup, parse_mode="HTML")
                    except Exception:
                        await callback.message.reply(caption + "\n\n[Preview temporarily unavailable]", reply_markup=markup, parse_mode="HTML")
                    successful = True  # avoid marking "no preview available"
                    break
                else:
                    # mark as no preview to prevent repeated costly attempts
                    print(f"[{listing_id}] upload failed and no prior preview exists -> marking 'no preview available'")
                    await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
                    item["preview_upload_file_id"] = "no preview available"
                    await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
                    return

        except Exception as e_cand:
            print(f"[{listing_id}] unexpected error handling candidate {cand}: {e_cand}")
            continue

    # after loop
    if not successful:
        # All candidates failed -> mark as no preview available so we won't retry.
        print(f"[{listing_id}] all thumbnail candidates exhausted and none could be used; writing 'no preview available'.")
        await _save_preview_fields_to_db(listing_id, "", "", "no preview available")
        item["preview_upload_file_id"] = "no preview available"
        await callback.message.reply(caption + "\n\n[No preview available]", reply_markup=markup, parse_mode="HTML")
        return
    # done
    return

