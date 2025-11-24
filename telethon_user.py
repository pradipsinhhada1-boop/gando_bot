"""
Telethon userbot: download protected-content videos from a given chat while
checking a Google Sheets "listings" sheet to skip already-known videos.

Features:
- Connects as a userbot (Telethon) using API_ID/API_HASH and a session file or string.
- Reads the Google Sheet `listings` worksheet and builds two checks:
  1) file_id set (exact match) -- if found, skip download
  2) file_size+duration set (tuple match) -- if found, skip and log
- Scans @Gdid_hdj_bot chat for messages containing videos and downloads them
  concurrently (configurable concurrency via CONCURRENCY).
- Skips non-video messages and duplicates within the same session (by file_id
  and by (file_size,duration)).
- Maintains a CSV file `downloads_current.csv` listing videos currently being
  downloaded (file_id, file_size, duration, resolution). Also maintains a
  comprehensive log CSV `downloads_full_log.csv` which records every event
  (skip, started, completed, failed) with a `reason` column.
- Periodically (every UPLOAD_INTERVAL seconds, default 300) uploads/appends
  the accumulated log rows to the Google Spreadsheet worksheet `downloads_log`.

Notes / Caveats:
- Telethon does NOT expose Pyrogram-style ``file_id`` strings. If your
  spreadsheet contains Pyrogram `file_id` values, exact matching might not work.
  This script attempts to extract multiple identifiers (Pyrogram-like fields if
  present, Telethon document id/access_hash fallback, and file_unique_id if
  available). It will always use file_size+duration matching as a robust fallback.
- If your spreadsheet is very large or you don't want frequent writes, change
  UPLOAD_INTERVAL or disable uploading by removing SPREADSHEET_ID_OR_URL.

USAGE:
1) Set environment variables or create a JSON config file (config.json) with keys:
   - TELETHON_API_ID (int)
   - TELETHON_API_HASH (str)
   - TELETHON_SESSION (optional) - name for session file or full string session
   - GOOGLE_SA_FILE (path to service-account json) e.g. data/google_cred.json
   - SPREADSHEET_ID_OR_URL (the spreadsheet with `listings` sheet)
   - TARGET_CHAT (defaults to @Gdid_hdj_bot)
   - DOWNLOAD_DIR (optional, default: downloads)
   - CONCURRENCY (optional int, default 4)
   - UPLOAD_INTERVAL (seconds, optional, default 300)

2) Install dependencies:
   pip install telethon gspread google-auth aiofiles

3) Run:
   python telethon_protected_video_downloader.py

"""

import os
import asyncio
import csv
import io
import logging
from pathlib import Path
from typing import Set, Tuple, Dict, List
from datetime import datetime

import gspread
from google.oauth2.service_account import Credentials

from telethon import TelegramClient
from telethon.tl.types import DocumentAttributeVideo
from telethon.errors import RPCError

# ---------------- CONFIG / ENV ----------------
API_ID = int("27708647")
API_HASH = str("6b6ffb12d92f47d94a0a95ab7ac31824")
SESSION = os.environ.get("SESSION_NAME", "telethon_backfill")
GOOGLE_SA_FILE = os.environ.get("GOOGLE_SA_FILE", "data/google_cred.json")
SPREADSHEET_ID_OR_URL = os.environ.get("SPREADSHEET_ID_OR_URL", "18ndaMfEEGfiSPaBKp55iJYABY_mgi5miM4TrIhyHv_Q")
TARGET_CHAT = os.environ.get("TARGET_CHAT", "@Gdid_hdj_bot")
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", "downloads"))
CONCURRENCY = int(os.environ.get("CONCURRENCY", "4"))
ACTIVE_CSV = Path(os.environ.get("ACTIVE_CSV", "downloads_current.csv"))
LOG_CSV = Path(os.environ.get("LOG_CSV", "downloads_full_log.csv"))
UPLOAD_INTERVAL = int(os.environ.get("UPLOAD_INTERVAL", "300"))  # seconds
DOWNLOADS_SHEET_NAME = os.environ.get("DOWNLOADS_SHEET_NAME", "downloads_log")
LISTINGS_SHEET_NAME = os.environ.get("LISTINGS_SHEET_NAME", "listings")

# Logging
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s: %(message)s")
logger = logging.getLogger("gando_downloader")

# ---------------- Google Sheets helpers ----------------
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def get_gspread_client(sa_file_path: str):
    creds = Credentials.from_service_account_file(sa_file_path, scopes=SCOPES)
    return gspread.authorize(creds)

# ---------- helpers to load skip sets (replace broken versions) ----------

async def load_listings_lookup(sa_file: str, spreadsheet_id_or_url: str, worksheet_name: str = "listings"):
    file_id_set: Set[str] = set()
    size_duration_set: Set[Tuple[int, int]] = set()

    try:
        gc = get_gspread_client(sa_file)
        sid = spreadsheet_id_or_url
        if not sid:
            logger.warning("No SPREADSHEET_ID_OR_URL provided; no sheet checks will be performed.")
            return file_id_set, size_duration_set

        sh = gc.open_by_key(sid) if "/d/" in sid else gc.open_by_key(sid)
        try:
            ws = sh.worksheet(worksheet_name)
        except Exception as e:
            logger.warning(f"Worksheet '{worksheet_name}' not found: {e}. No sheet checks.")
            return file_id_set, size_duration_set

        records = ws.get_all_records()
        for r in records:
            fid = None
            for k in r.keys():
                if k.strip().lower() == "file_id":
                    fid = str(r[k]).strip()
            if fid:
                file_id_set.add(fid)

            fsize = None
            duration = None
            for k, v in r.items():
                if k.strip().lower() == "file_size":
                    try:
                        fsize = int(float(v)) if v != "" else None
                    except Exception:
                        fsize = None
                if k.strip().lower() == "duration":
                    try:
                        duration = int(float(v)) if v != "" else None
                    except Exception:
                        duration = None

            if fsize is not None and duration is not None:
                size_duration_set.add((fsize, duration))

        logger.info(f"Loaded {len(file_id_set)} file_id entries and {len(size_duration_set)} size+duration entries from sheet.")
    except Exception as e:
        logger.exception(f"Failed to load spreadsheet data: {e}")

    return file_id_set, size_duration_set


async def load_downloads_log_sheet(sa_file: str, spreadsheet_id_or_url: str, worksheet_name: str = DOWNLOADS_SHEET_NAME):
    """Load existing downloaded entries from the Google Sheet `downloads_log` and return sets similar to listings."""
    file_id_set: Set[str] = set()
    size_duration_set: Set[Tuple[int, int]] = set()

    if not spreadsheet_id_or_url:
        return file_id_set, size_duration_set

    try:
        gc = get_gspread_client(sa_file)
        sid = spreadsheet_id_or_url
        sh = gc.open_by_key(sid) if "/d/" in sid else gc.open_by_key(sid)
        try:
            ws = sh.worksheet(worksheet_name)
        except Exception:
            # no downloads_log sheet yet
            return file_id_set, size_duration_set

        rows = ws.get_all_values()
        if not rows or len(rows) < 2:
            return file_id_set, size_duration_set
        headers = [h.strip().lower() for h in rows[0]]
        for row in rows[1:]:
            rowd = {headers[i]: row[i] for i in range(min(len(headers), len(row)))}
            fid = rowd.get("file_id") or ""
            if fid:
                file_id_set.add(fid)
            unique = rowd.get("unique_id") or ""
            if unique:
                file_id_set.add(unique)
            try:
                fsize = int(float(rowd.get("file_size") or 0))
                dur = int(float(rowd.get("duration") or 0))
                if fsize and dur:
                    size_duration_set.add((fsize, dur))
            except Exception:
                pass
    except Exception:
        logger.exception("Failed to load downloads_log sheet")

    return file_id_set, size_duration_set


async def load_local_log_csv(log_csv_path: Path):
    """Load previously logged events from local LOG_CSV and return sets of ids and size-duration tuples."""
    file_id_set: Set[str] = set()
    size_duration_set: Set[Tuple[int, int]] = set()
    try:
        if not log_csv_path.exists():
            return file_id_set, size_duration_set
        with log_csv_path.open("r", newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            header = next(r, None)
            idx_map = {}
            if header:
                for i, h in enumerate(header):
                    idx_map[h.strip().lower()] = i
            for row in r:
                fid = ""
                unique = ""
                fsize = None
                dur = None
                if "file_id" in idx_map and idx_map["file_id"] < len(row):
                    fid = row[idx_map["file_id"]].strip()
                if "unique_id" in idx_map and idx_map["unique_id"] < len(row):
                    unique = row[idx_map["unique_id"]].strip()
                if "file_size" in idx_map and idx_map["file_size"] < len(row):
                    try:
                        fsize = int(float(row[idx_map["file_size"]]))
                    except Exception:
                        fsize = None
                if "duration" in idx_map and idx_map["duration"] < len(row):
                    try:
                        dur = int(float(row[idx_map["duration"]]))
                    except Exception:
                        dur = None
                if fid:
                    file_id_set.add(fid)
                if unique:
                    file_id_set.add(unique)
                if fsize is not None and dur is not None:
                    size_duration_set.add((fsize, dur))
    except Exception:
        logger.exception("Failed to read local log CSV")
    return file_id_set, size_duration_set


async def load_all_skip_sets(sa_file: str, spreadsheet_id_or_url: str):
    """Load listings sheet, downloads_log sheet, and local LOG_CSV and merge into unified skip sets."""
    listings_ids, listings_sizes = await load_listings_lookup(sa_file, spreadsheet_id_or_url, LISTINGS_SHEET_NAME)
    downloads_ids, downloads_sizes = await load_downloads_log_sheet(sa_file, spreadsheet_id_or_url, DOWNLOADS_SHEET_NAME)
    local_ids, local_sizes = await load_local_log_csv(LOG_CSV)

    merged_file_ids = set()
    merged_file_ids.update(listings_ids)
    merged_file_ids.update(downloads_ids)
    merged_file_ids.update(local_ids)

    merged_sizes = set()
    merged_sizes.update(listings_sizes)
    merged_sizes.update(downloads_sizes)
    merged_sizes.update(local_sizes)

    logger.info(f"Merged skip sets: {len(merged_file_ids)} file_ids and {len(merged_sizes)} size+duration entries total.")
    return merged_file_ids, merged_sizes

# ---------------- Active CSV helpers ----------------
csv_lock = asyncio.Lock()
log_lock = asyncio.Lock()
pending_log_rows: List[List] = []


async def ensure_active_csv():
    if not ACTIVE_CSV.exists():
        async with csv_lock:
            with ACTIVE_CSV.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["file_id", "file_size", "duration", "resolution", "started_at"])  # header


async def add_active_row(file_id: str, file_size: int, duration: int, resolution: str):
    await ensure_active_csv()
    async with csv_lock:
        with ACTIVE_CSV.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([file_id, file_size, duration, resolution, datetime.utcnow().isoformat()])


async def remove_active_row(file_id: str):
    async with csv_lock:
        if not ACTIVE_CSV.exists():
            return
        with ACTIVE_CSV.open("r", newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        header = rows[0] if rows else ["file_id", "file_size", "duration", "resolution", "started_at"]
        newrows = [header]
        for r in rows[1:]:
            if len(r) > 0 and r[0] == file_id:
                continue
            newrows.append(r)
        with ACTIVE_CSV.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerows(newrows)


# ---------------- Full log CSV helpers ----------------
async def ensure_log_csv():
    if not LOG_CSV.exists():
        async with log_lock:
            with LOG_CSV.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["timestamp_utc", "message_id", "chat_id", "file_id", "unique_id", "file_size", "duration", "resolution", "status", "reason"])  # header


async def log_event(timestamp: str, message_id: int, chat_id: int, file_id: str, unique_id: str, file_size: int, duration: int, resolution: str, status: str, reason: str):
    await ensure_log_csv()
    row = [timestamp, message_id, chat_id, file_id or "", unique_id or "", file_size or "", duration or "", resolution or "", status, reason or ""]
    async with log_lock:
        # append to local CSV
        with LOG_CSV.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(row)
        # add to pending rows for uploader
        pending_log_rows.append(row)


async def periodic_uploader(sa_file: str, spreadsheet_id_or_url: str, worksheet_name: str = DOWNLOADS_SHEET_NAME, interval: int = UPLOAD_INTERVAL):
    """Background task that every `interval` seconds uploads pending_log_rows to the spreadsheet.
       It appends rows to worksheet named worksheet_name (creates it if missing).
    """
    if not spreadsheet_id_or_url:
        logger.info("No SPREADSHEET_ID_OR_URL provided; periodic uploader disabled.")
        return

    while True:
        try:
            await asyncio.sleep(interval)
            async with log_lock:
                if not pending_log_rows:
                    continue
                rows_to_upload = list(pending_log_rows)
            # perform upload
            try:
                gc = get_gspread_client(sa_file)
                sid = spreadsheet_id_or_url
                sh = gc.open_by_key(sid) if "/d/" in sid else gc.open_by_key(sid)
                try:
                    ws = sh.worksheet(worksheet_name)
                except Exception:
                    # create worksheet with enough columns
                    ws = sh.add_worksheet(title=worksheet_name, rows=str(max(100, len(rows_to_upload)+10)), cols="20")
                    # write header
                    header = ["timestamp_utc", "message_id", "chat_id", "file_id", "unique_id", "file_size", "duration", "resolution", "status", "reason"]
                    ws.append_row(header, value_input_option='RAW')

                # append rows in batches (gspread accepts list of lists)
                ws.append_rows(rows_to_upload, value_input_option='RAW')
                logger.info(f"Uploaded {len(rows_to_upload)} log rows to worksheet '{worksheet_name}'.")
                # clear uploaded rows from pending
                async with log_lock:
                    # remove the first N rows
                    pending_log_rows[:] = pending_log_rows[len(rows_to_upload):]
            except Exception as e:
                logger.exception(f"Failed to upload log rows to Google Sheets: {e}")
                # will retry next interval

        except asyncio.CancelledError:
            logger.info("Periodic uploader cancelled.")
            break
        except Exception:
            logger.exception("Error in periodic_uploader loop")

async def extract_video_info_from_message(message) -> Dict:
    """
    Improved extractor based on Telethon Message metadata.

    Returns a dict with:
      - file_id: Optional[str] (Pyrogram-style file_id if present; usually None for Telethon)
      - unique_id: str derived from Document id:access_hash when available
      - file_size: int bytes
      - duration: float seconds (may be fractional)
      - resolution: "WxH" or empty
      - file_reference: hex string of file_reference (useful as extra identifier)
    """
    info = {"file_id": None, "unique_id": None, "file_size": None, "duration": None, "resolution": "", "file_reference": None}
    try:
        media = message.media
        if not media:
            return info

        # Prefer Document inside MessageMediaDocument
        doc = getattr(media, "document", None)
        if doc:
            # unique id: use "id:access_hash" which matches your downloads_log
            did = getattr(doc, "id", None)
            ah = getattr(doc, "access_hash", None)
            if did is not None:
                info["unique_id"] = f"{did}:{ah}" if ah is not None else str(did)

            # file_reference (binary) -> hex for safe string compare/storage
            fr = getattr(doc, "file_reference", None)
            if fr:
                try:
                    info["file_reference"] = fr.hex()
                except Exception:
                    try:
                        info["file_reference"] = str(fr)
                    except Exception:
                        info["file_reference"] = None

            # size
            info["file_size"] = getattr(doc, "size", None)

            # duration and resolution from DocumentAttributeVideo
            attrs = getattr(doc, "attributes", []) or []
            for a in attrs:
                if isinstance(a, DocumentAttributeVideo):
                    d = getattr(a, "duration", None)
                    if d is not None:
                        try:
                            info["duration"] = float(d)
                        except Exception:
                            info["duration"] = d
                    w = getattr(a, "w", None)
                    h = getattr(a, "h", None)
                    if w and h:
                        info["resolution"] = f"{w}x{h}"
                    break

            # Nested fallback to message.video if present
            v = getattr(message, "video", None)
            if v:
                if not info["file_id"]:
                    info["file_id"] = getattr(v, "file_id", None)
                if not info["unique_id"]:
                    info["unique_id"] = getattr(v, "file_unique_id", None)
                if not info["file_size"]:
                    info["file_size"] = getattr(v, "file_size", None)
                if not info["duration"]:
                    info["duration"] = getattr(v, "duration", None)
                if not info["resolution"]:
                    w = getattr(v, "width", None)
                    h = getattr(v, "height", None)
                    if w and h:
                        info["resolution"] = f"{w}x{h}"

        else:
            # Not a Document; try message.video fallback (some messages expose this)
            v = getattr(message, "video", None)
            if v:
                info["file_id"] = getattr(v, "file_id", None)
                info["unique_id"] = getattr(v, "file_unique_id", None)
                info["file_size"] = getattr(v, "file_size", None)
                d = getattr(v, "duration", None)
                if d is not None:
                    try:
                        info["duration"] = float(d)
                    except Exception:
                        info["duration"] = d
                w = getattr(v, "width", None)
                h = getattr(v, "height", None)
                if w and h:
                    info["resolution"] = f"{w}x{h}"

    except Exception:
        logger.exception("Failed to extract video info from message (improved extractor)")
    return info

async def should_skip(info: Dict, sheet_file_ids: Set[str], sheet_size_durations: Set[Tuple[int, int]], session_seen_fileids: Set[str], session_seen_size_durations: Set[Tuple[int, int]]):
    fid = info.get("file_id")
    unique = info.get("unique_id")
    fsize = info.get("file_size")
    dur = info.get("duration")
    if fid and fid in sheet_file_ids:
        return True, "file_id matched in sheet"
    if unique and unique in sheet_file_ids:
        return True, "unique_id matched in sheet"
    try:
        if fsize is not None and dur is not None and (int(fsize), int(dur)) in sheet_size_durations:
            return True, "file_size+duration matched in sheet"
    except Exception:
        pass
    if fid and fid in session_seen_fileids:
        return True, "file_id already downloaded in this session"
    if unique and unique in session_seen_fileids:
        return True, "unique_id already downloaded in this session"
    if fsize is not None and dur is not None and (int(fsize), int(dur)) in session_seen_size_durations:
        return True, "file_size+duration already downloaded in this session"
    return False, "download"


async def download_message_media(client: TelegramClient, message, target_dir: Path, sem: asyncio.Semaphore, sheet_file_ids: Set[str], sheet_size_durations: Set[Tuple[int, int]], session_seen_fileids: Set[str], session_seen_size_durations: Set[Tuple[int, int]]):
    info = await extract_video_info_from_message(message)
    file_id = info.get("file_id") or info.get("unique_id") or f"msg{message.id}"
    unique = info.get("unique_id")
    file_size = info.get("file_size")
    duration = info.get("duration")
    resolution = info.get("resolution") or ""

    # check skip and always log the reason for skip or proceed
    skip, reason = await should_skip(info, sheet_file_ids, sheet_size_durations, session_seen_fileids, session_seen_size_durations)
    timestamp = datetime.utcnow().isoformat()
    if skip:
        logger.info(f"Skipping message {message.id}: {reason}")
        await log_event(timestamp, message.id, getattr(message.peer_id, 'channel_id', getattr(message.peer_id, 'user_id', None) or 0), file_id, unique, file_size or 0, duration or 0, resolution, "skipped", reason)
        return

    # mark as seen for session to avoid duplicates
    if file_id:
        session_seen_fileids.add(file_id)
    if unique:
        session_seen_fileids.add(unique)
    if file_size is not None and duration is not None:
        session_seen_size_durations.add((int(file_size), int(duration)))

    # write active csv and log started
    await add_active_row(file_id, file_size or 0, duration or 0, resolution)
    await log_event(timestamp, message.id, getattr(message.peer_id, 'channel_id', getattr(message.peer_id, 'user_id', None) or 0), file_id, unique, file_size or 0, duration or 0, resolution, "started", "download started")

    async with sem:
        try:
            filename = f"{message.id}_{file_size or 0}_{duration or 0}_{resolution}.mp4"
            outpath = target_dir / filename
            outpath.parent.mkdir(parents=True, exist_ok=True)

            logger.info(f"Starting download message {message.id} -> {outpath}")
            await client.download_media(message, file=str(outpath))
            logger.info(f"Finished download message {message.id} -> {outpath}")

            # log completion
            await log_event(datetime.utcnow().isoformat(), message.id, getattr(message.peer_id, 'channel_id', getattr(message.peer_id, 'user_id', None) or 0), file_id, unique, file_size or 0, duration or 0, resolution, "completed", "download completed")

        except RPCError as e:
            logger.exception(f"Telegram RPC error while downloading message {message.id}: {e}")
            await log_event(datetime.utcnow().isoformat(), message.id, getattr(message.peer_id, 'channel_id', getattr(message.peer_id, 'user_id', None) or 0), file_id, unique, file_size or 0, duration or 0, resolution, "failed", f"rpc_error: {e}")
        except Exception as e:
            logger.exception(f"Error downloading message {message.id}: {e}")
            await log_event(datetime.utcnow().isoformat(), message.id, getattr(message.peer_id, 'channel_id', getattr(message.peer_id, 'user_id', None) or 0), file_id, unique, file_size or 0, duration or 0, resolution, "failed", str(e))
        finally:
            await remove_active_row(file_id)


# ---------------- Main orchestration ----------------

async def main():
    if API_ID == 0 or not API_HASH:
        logger.error("Set TELETHON_API_ID and TELETHON_API_HASH environment variables before running.")
        return

    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    await ensure_active_csv()
    await ensure_log_csv()

    # load sheet lookups
    sheet_file_ids, sheet_size_durations = await load_listings_lookup(GOOGLE_SA_FILE, SPREADSHEET_ID_OR_URL, LISTINGS_SHEET_NAME)

    sem = asyncio.Semaphore(CONCURRENCY)
    session_seen_fileids: Set[str] = set()
    session_seen_size_durations: Set[Tuple[int, int]] = set()
    session_scheduled_fileids: Set[str] = set()
    session_scheduled_size_durations: Set[Tuple[int, int]] = set()

    # create telethon client
    client = TelegramClient(SESSION, API_ID, API_HASH)

    await client.start()
    logger.info("Telethon client started.")

    uploader_task = None
    try:
        # start periodic uploader task
        uploader_task = asyncio.create_task(periodic_uploader(GOOGLE_SA_FILE, SPREADSHEET_ID_OR_URL, DOWNLOADS_SHEET_NAME, UPLOAD_INTERVAL))

        # resolve target chat
        try:
            entity = await client.get_entity(TARGET_CHAT)
        except Exception:
            entity = await client.get_entity(TARGET_CHAT.lstrip("@"))
        logger.info(f"Scanning chat: {TARGET_CHAT} ({getattr(entity, 'id', 'unknown')})")

        # bounded queue and worker pool
        queue = asyncio.Queue(maxsize=CONCURRENCY * 4)  # small buffer
        active_counter = {"enqueued": 0, "completed": 0}  # simple counters for logging

        async def download_worker(client, queue: asyncio.Queue, sheet_file_ids, sheet_size_durations, session_seen_fileids, session_seen_size_durations, sem):
            while True:
                message = await queue.get()
                if message is None:  # sentinel to stop worker
                    queue.task_done()
                    break
                try:
                    await download_message_media(client, message, DOWNLOAD_DIR, sem, sheet_file_ids, sheet_size_durations, session_seen_fileids, session_seen_size_durations)
                    active_counter["completed"] += 1
                except Exception:
                    logger.exception(f"Worker error while processing message {getattr(message, 'id', 'unknown')}")
                finally:
                    queue.task_done()

        # start workers
        workers = [asyncio.create_task(download_worker(client, queue, sheet_file_ids, sheet_size_durations, session_seen_fileids, session_seen_size_durations, sem))
                   for _ in range(CONCURRENCY)]

        # producer: scan and enqueue messages (keeps memory bounded)
        enqueued = 0
        async for message in client.iter_messages(entity, reverse=True):
            if not message.media:
                continue

            info = await extract_video_info_from_message(message)
            primary_id = info.get("file_id") or info.get("unique_id") or f"msg{message.id}"
            fsize = info.get("file_size")
            dur = info.get("duration")

            # duplicate checks (same as before)
            if primary_id in session_scheduled_fileids:
                logger.debug(f"Already scheduled {primary_id}, skipping message {message.id}")
                continue
            if fsize is not None and dur is not None and (int(fsize), int(dur)) in session_scheduled_size_durations:
                logger.debug(f"Already scheduled size+duration {(int(fsize), int(dur))}, skipping message {message.id}")
                continue

            doc = getattr(message.media, "document", None)
            has_video_attr = False
            if doc:
                attrs = getattr(doc, "attributes", []) or []
                for a in attrs:
                    if isinstance(a, DocumentAttributeVideo):
                        has_video_attr = True
                        break

            if not doc and not getattr(message, "video", None):
                continue
            if not has_video_attr and not getattr(message, "video", None):
                continue

            # mark scheduled and enqueue (will block if queue is full)
            session_scheduled_fileids.add(primary_id)
            if fsize is not None and dur is not None:
                session_scheduled_size_durations.add((int(fsize), int(dur)))

            await queue.put(message)
            enqueued += 1
            active_counter["enqueued"] = enqueued

            if enqueued % 100 == 0:
                logger.info(f"Enqueued {enqueued} messages (queue size={queue.qsize()}, completed={active_counter['completed']})")

        # producer finished scanning — wait for queue to be processed
        await queue.join()

        # stop workers by sending sentinel None
        for _ in workers:
            await queue.put(None)
        await asyncio.gather(*workers)

        logger.info(f"All done — enqueued={enqueued}, completed={active_counter['completed']}")


    finally:
        if uploader_task:
            uploader_task.cancel()
            try:
                await uploader_task
            except Exception:
                pass
        await client.disconnect()
        logger.info("Client disconnected.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
