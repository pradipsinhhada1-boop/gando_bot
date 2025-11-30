import asyncio
import re
import os
from pathlib import Path
from datetime import datetime, timedelta
from urllib.parse import urlparse

import gspread
from google.oauth2.service_account import Credentials

from telethon import TelegramClient, errors, functions, types, utils
from telethon.sessions import StringSession
import socks

# ---------------- CONFIG ----------------
API_ID = int("30793128")
API_HASH = "7732257cf69e043987a78e826962d3b4"
TOR_SOCKS_ENV = "socks5://127.0.0.1:9150"   # parse host:port
SESSION_NAME = "telethon_tor_session"      # will create session file
PHONE = "+918985387018"
FORCE_RELOGIN = False
# Copy + rate-limit settings
USE_COPY_INSTEAD_OF_FORWARD = True    # switch to True to copy (recommended)
BATCH_SIZE = 100                        # how many video messages to copy in one API call
DELAY_BETWEEN_BATCHES = 1.0           # seconds to sleep after each batch
DELAY_BETWEEN_MESSAGES = 0.01          # small pause if you copy single messages
MAX_FLOOD_WAIT_SECONDS = 300          # if FloodWait > this, mark skip instead of waiting
# behavior controls
AUTO_WAIT_AND_RETRY = False    # If True, sleep for the required wait and retry (blocks entire run)
HEADER_NEXT_TRY = "next_try_at"  # new sheet column to record when to retry

# Google Sheets & Drive config
SERVICE_ACCOUNT_FILE = Path("data") / "google_cred.json"

# Either the URL or spreadsheet id; if None script will create a new sheet on export
SPREADSHEET_ID_OR_URL = "https://docs.google.com/spreadsheets/d/18ndaMfEEGfiSPaBKp55iJYABY_mgi5miM4TrIhyHv_Q/edit"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]
# Bot to forward to
TARGET_BOT_USERNAME = "FileVidSupplierBot"

# sheet and header names
SHEET_NAME = "links"
HEADER_LINK = "link"
HEADER_JOB = "job"
HEADER_NUMBER_OF_VIDEOS = "number of videos"
HEADER_REASON = "reason"   # add this with other header constants
# limit: how many messages to scan per channel (None = all). You can set an integer if desired.
MESSAGES_TO_SCAN = None
import tempfile
import shutil
import math
import time

from googleapiclient.errors import HttpError
from pathlib import Path
from datetime import datetime, timedelta

# --- Helpers for batching google sheet updates ---
pending_updates = []  # list of dicts for ws.batch_update
BATCH_FLUSH_SIZE = 20  # flush after this many pending updates
SHEETS_WRITE_SLEEP = 1.0  # seconds to wait after a batch to be gentle

def col_idx_to_letter(idx: int) -> str:
    # 1-based index to letter (1 -> A, 27 -> AA)
    letters = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters

def queue_update(row: int, col_idx: int, value):
    """Queue a single-cell update in A1 notation (worksheet-local) for batch_update."""
    global pending_updates
    col_letter = col_idx_to_letter(col_idx)
    # IMPORTANT: use worksheet-local range (no sheet name) because ws.batch_update
    # automatically scopes to this worksheet.
    a1_range = f"{col_letter}{row}"
    pending_updates.append({
        "range": a1_range,
        "values": [[value]]
    })
    if len(pending_updates) >= BATCH_FLUSH_SIZE:
        flush_updates()

def flush_updates(retries=3):
    """Flush queued updates using batch_update; retry/backoff on 429/HttpError."""
    global pending_updates
    if not pending_updates:
        return
    for attempt in range(1, retries + 1):
        try:
            ws.batch_update(pending_updates)
            pending_updates = []
            # gentle pause so we don't immediately trip quotas
            time.sleep(SHEETS_WRITE_SLEEP)
            return
        except gspread.exceptions.APIError as api_e:
            txt = str(api_e)
            # if quota/429, backoff
            if "429" in txt or "quota" in txt.lower():
                backoff = 2 ** attempt
                print(f"Sheet API 429/quota — backing off {backoff}s (attempt {attempt})")
                time.sleep(backoff)
                continue
            else:
                # re-raise other API errors
                raise
        except Exception as e:
            backoff = 2 ** attempt
            print(f"Unexpected error flushing sheet updates: {e} — retrying in {backoff}s")
            time.sleep(backoff)
            continue
    # if we exit loop with pending updates still present, attempt one last time and clear gracefully
    try:
        ws.batch_update(pending_updates)
    except Exception as e_final:
        print(f"Final attempt to flush updates failed: {e_final}; clearing pending_updates to avoid infinite queue")
    pending_updates = []

# ---------------- Utilities ----------------
def creds_from_sa_file():
    return Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=SCOPES)

def get_gspread_client():
    creds = creds_from_sa_file()
    return gspread.authorize(creds)

def spreadsheet_id_from_url(url_or_id):
    if not url_or_id:
        return None
    if "docs.google.com" in url_or_id:
        try:
            parts = url_or_id.split("/d/")[1]
            sid = parts.split("/")[0]
            return sid
        except Exception:
            return None
    return url_or_id

def parse_socks_env(s):
    """Parse socks string like socks5://127.0.0.1:9150 -> (socks.SOCKS5, host, port)"""
    if not s:
        return None
    regex = re.compile(r"^(?P<proto>socks5|socks4)://(?P<host>[^:]+):(?P<port>\d+)")
    m = regex.match(s)
    if not m:
        return None
    proto = m.group("proto")
    host = m.group("host")
    port = int(m.group("port"))
    family = socks.SOCKS5 if proto == "socks5" else socks.SOCKS4
    return family, host, port
gclient = get_gspread_client()
sheet_id = spreadsheet_id_from_url(SPREADSHEET_ID_OR_URL)
if not sheet_id:
    raise SystemExit("Invalid SPREADSHEET_ID_OR_URL")

sh = gclient.open_by_key(sheet_id)
try:
    ws = sh.worksheet(SHEET_NAME)
except gspread.exceptions.WorksheetNotFound:
    raise SystemExit(f"Worksheet named '{SHEET_NAME}' not found in spreadsheet.")
# ---------------- Main logic ----------------
async def main():
    # prepare gspread and worksheet
    gclient = get_gspread_client()
    sheet_id = spreadsheet_id_from_url(SPREADSHEET_ID_OR_URL)
    if not sheet_id:
        raise SystemExit("Invalid SPREADSHEET_ID_OR_URL")

    sh = gclient.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(SHEET_NAME)
    except gspread.exceptions.WorksheetNotFound:
        raise SystemExit(f"Worksheet named '{SHEET_NAME}' not found in spreadsheet.")

    # map headers to column indices
    headers = ws.row_values(1)
    header_map = {h.strip(): i + 1 for i, h in enumerate(headers)}  # 1-based index for gspread.update_cell
    if HEADER_LINK not in header_map:
        raise SystemExit(f"Header '{HEADER_LINK}' not found in sheet '{SHEET_NAME}'.")
    # create job/number columns if missing

    # ensure job / number / reason columns
    if HEADER_JOB not in header_map:
        queue_update(1, len(headers) + 1, HEADER_JOB)
        header_map[HEADER_JOB] = len(headers) + 1
        headers.append(HEADER_JOB)
    if HEADER_NUMBER_OF_VIDEOS not in header_map:
        queue_update(1, len(headers) + 1, HEADER_NUMBER_OF_VIDEOS)
        header_map[HEADER_NUMBER_OF_VIDEOS] = len(headers) + 1
        headers.append(HEADER_NUMBER_OF_VIDEOS)
    if HEADER_REASON not in header_map:
        queue_update(1, len(headers) + 1, HEADER_REASON)
        header_map[HEADER_REASON] = len(headers) + 1
        headers.append(HEADER_REASON)
    if HEADER_NEXT_TRY not in header_map:
        queue_update(1, len(headers) + 1, HEADER_NEXT_TRY)
        header_map[HEADER_NEXT_TRY] = len(headers) + 1
        headers.append(HEADER_NEXT_TRY)

    # Telethon client with (optional) socks proxy
    socks_conf = parse_socks_env(TOR_SOCKS_ENV)
    proxy = None
    if socks_conf:
        proxy = (socks_conf[0], socks_conf[1], socks_conf[2], True)  # rdns=True

    # load/create session
    session_file = SESSION_NAME
    # Telethon can accept proxy param in constructor
    client = TelegramClient(session_file, API_ID, API_HASH, proxy=proxy)

    await client.connect()
    if not await client.is_user_authorized():
        if FORCE_RELOGIN and os.path.exists(session_file + ".session"):
            os.remove(session_file + ".session")
        print("Signing in. You will receive a code on your phone/telegram client.")
        await client.send_code_request(PHONE)
        code = input("Enter the code you received: ").strip()
        try:
            await client.sign_in(PHONE, code)
        except errors.SessionPasswordNeededError:
            pw = input("Two-step verification enabled. Enter your password: ")
            await client.sign_in(password=pw)

    # resolve bot entity
    try:
        bot_entity = await client.get_entity(TARGET_BOT_USERNAME)
    except Exception as e:
        print(f"Could not resolve bot {TARGET_BOT_USERNAME}: {e}")
        await client.disconnect()
        return

    # fetch all rows as list of dicts to preserve order
    records = ws.get_all_records()
    # iterate rows: index in gsheet is i+2 (header row is 1)
    for i, row in enumerate(records):
        row_idx = i + 2
        link_value = (row.get(HEADER_LINK) or "").strip()
        job_value = (row.get(HEADER_JOB) or "").strip().lower()
        next_try = (row.get(HEADER_NEXT_TRY) or "").strip()
        if next_try:
            try:
                next_dt = datetime.fromisoformat(next_try.replace("Z", ""))
                if next_dt > datetime.utcnow():
                    print(f"Row {row_idx}: next_try_at {next_try} in future — skipping for now.")
                    continue
            except Exception:
                # parsing failed -> attempt processing anyway
                pass

        # skip empty link or already processed
        if not link_value:
            continue
        if job_value in ("skip", "forwarded"):
            print(f"Row {row_idx}: already job='{job_value}', skipping.")
            continue

        print(f"Row {row_idx}: processing link: {link_value}")

        # ---------------- Attempt to get target entity (channel/group) from link ----------------
        target_entity = None
        reason_for_skip = None  # collect concise human-readable reason

        try:
            # If URL looks like an invite (joinchat/ or t.me/+), extract invite hash
            invite_hash = None
            if link_value.startswith("http"):
                m_inv = re.search(r"(?:joinchat/|t\.me/\+)([^/?&]+)", link_value)
                if m_inv:
                    invite_hash = m_inv.group(1)
                    try:
                        print(f"Attempting to import invite hash {invite_hash} ...")
                        await client(functions.messages.ImportChatInviteRequest(invite_hash))
                    except Exception as e:
                        txt = str(e)
                        # parse "A wait of N seconds is required"
                        m_wait = re.search(r"wait of (\d+)\s*seconds", txt, flags=re.IGNORECASE)
                        if m_wait:
                            wait_s = int(m_wait.group(1))
                            reason_for_skip = f"invite wait {wait_s}s required"
                            print(reason_for_skip)

                            # Option: auto-wait-and-retry (blocks entire script)
                            if AUTO_WAIT_AND_RETRY and wait_s <= MAX_FLOOD_WAIT_SECONDS:
                                print(f"Auto-wait enabled — sleeping {wait_s+1}s then retrying import...")
                                await asyncio.sleep(wait_s + 1)
                                try:
                                    await client(functions.messages.ImportChatInviteRequest(invite_hash))
                                    print("Import succeeded after wait.")
                                    reason_for_skip = None
                                except Exception as e_retry:
                                    # failed after wait, schedule retry
                                    print(f"Import still failed after wait: {e_retry}")
                                    # fall-through to schedule below
                            else:
                                # schedule retry time (do not block)
                                next_try_ts = datetime.utcnow().timestamp() + wait_s
                                # write job=skip, reason and next_try_at to sheet
                                try:
                                    queue_update(row_idx, header_map[HEADER_JOB], "skip")
                                    queue_update(row_idx, header_map[HEADER_REASON], reason_for_skip)
                                    # ISO8601 UTC timestamp
                                    ts_iso = (datetime.utcnow() + timedelta(seconds=wait_s)).isoformat() + "Z"
                                    queue_update(row_idx, header_map[HEADER_NEXT_TRY], ts_iso)
                                except Exception as e_upd:
                                    print(f"Failed to write next_try_at to sheet: {e_upd}")
                                # don't attempt further fallbacks for this row right now
                                invite_hash = None
                                continue
                        elif "expired" in txt.lower():
                            reason_for_skip = "invite expired"
                            print(reason_for_skip)
                        elif "requested" in txt.lower() or "request" in txt.lower():
                            reason_for_skip = "join request pending/approval needed"
                            print(reason_for_skip)
                        else:
                            reason_for_skip = "invite import failed"
                            print(f"ImportChatInviteRequest failed: {txt.split('(caused',1)[0].strip()}")

                        # continue to try other fallbacks (get_entity/username)
            # Try get_entity directly (works for public usernames and t.me/username links)
            try:
                target_entity = await client.get_entity(link_value)
            except Exception as e_get:
                print(f"get_entity failed: {e_get}. Trying to parse username or invite code.")
                # if error message mentions expired or wait, set concise reason
                txt = str(e_get)
                if "expired" in txt.lower():
                    reason_for_skip = reason_for_skip or "invite expired"
                m_wait = re.search(r"wait of (\d+)\s*seconds", txt, flags=re.IGNORECASE)
                if m_wait:
                    reason_for_skip = reason_for_skip or f"invite wait {int(m_wait.group(1))}s required"

                # --- Robust username extraction: parse URL path (avoid resolving 'https') ---
                username = None
                # If link_value looks like a URL, extract path segment safely
                if link_value.startswith("http://") or link_value.startswith("https://"):
                    try:
                        p = urlparse(link_value)
                        # path may be like '/username', '/+invitehash', '/joinchat/AAAA', '/addlist/XYZ'
                        path = (p.path or "").lstrip("/")
                        if path:
                            parts = path.split("/")
                            first = parts[0]
                            # ignore invite forms here (they start with '+', or 'joinchat' or 'addlist')
                            if first.startswith("+"):
                                username = None
                            elif first.lower().startswith("joinchat") or first.lower().startswith("addlist"):
                                username = None
                            else:
                                cand = first
                                # Only accept valid username pattern (min 5) to avoid false positives like 'https'
                                if re.fullmatch(r"[A-Za-z0-9_]{5,32}", cand):
                                    username = cand
                    except Exception:
                        username = None
                else:
                    # Not a URL — maybe a plain username or '@username'
                    m_plain = re.match(r"^@?([A-Za-z0-9_]{5,32})$", link_value.strip())
                    if m_plain:
                        username = m_plain.group(1)

                # If we found a clean username candidate, try resolving it; otherwise skip this fallback
                if username:
                    try:
                        target_entity = await client.get_entity(username)
                    except Exception as e_user:
                        print(f"Failed to resolve username {username}: {e_user}")
                        reason_for_skip = reason_for_skip or "username resolve failed"
                else:
                    # no username candidate (likely an invite link or malformed URL) — don't try resolving 'https'
                    # keep reason_for_skip unchanged (earlier reasons like invite expired / wait might be present)
                    pass

                # Fallback: if we have an invite_hash, try import again and then find the dialog
                if not target_entity and invite_hash:
                    try:
                        print(f"Trying ImportChatInviteRequest for hash {invite_hash} ...")
                        await client(functions.messages.ImportChatInviteRequest(invite_hash))
                        # find a recent dialog (best-effort)
                        dialogs = await client.get_dialogs(limit=50)
                        if dialogs:
                            target_entity = dialogs[0].entity
                    except Exception as e_imp2:
                        txt = str(e_imp2)
                        print(f"Import invite failed (2nd attempt): {txt}")
                        m_wait2 = re.search(r"wait of (\d+)\s*seconds", txt, flags=re.IGNORECASE)
                        if m_wait2:
                            reason_for_skip = reason_for_skip or f"invite wait {int(m_wait2.group(1))}s required"
                        elif "expired" in txt.lower():
                            reason_for_skip = reason_for_skip or "invite expired"
                        elif "requested" in txt.lower() or "request" in txt.lower():
                            reason_for_skip = reason_for_skip or "join request pending/approval needed"
                        else:
                            reason_for_skip = reason_for_skip or "invite import failed"

        except Exception as e_outer:
            print(f"Unexpected error while resolving/joining: {e_outer}")
            reason_for_skip = reason_for_skip or "error resolving link"

        # If we still couldn't resolve/join, write skip + reason and continue
        if not target_entity:
            print(f"Row {row_idx}: Could not resolve/join the channel/group for link '{link_value}'. Marking skip.")
            try:
                queue_update(row_idx, header_map[HEADER_JOB], "skip")
                queue_update(row_idx, header_map[HEADER_REASON], reason_for_skip or "could not resolve/join")
            except Exception as e_upd:
                print(f"Failed to write skip/reason to sheet: {e_upd}")
            continue

        # ---------------- Ensure we are a participant (safe attribute checks) ----------------
        try:
            # safer attribute checks — some entity types don't have 'kicked' or 'left'
            is_channel = isinstance(target_entity, types.Channel)
            left = getattr(target_entity, "left", False)
            kicked = getattr(target_entity, "kicked", False)
            # if it's a channel and appears left/kicked -> try join
            if is_channel and (left or kicked):
                try:
                    await client(functions.channels.JoinChannelRequest(channel=target_entity))
                    print("Joined channel via JoinChannelRequest (if needed).")
                except Exception as e_join:
                    print(f"JoinChannelRequest returned: {e_join}")
                    # if join fails, set reason and skip
                    rtxt = str(e_join)
                    m_wait = re.search(r"wait of (\d+)\s*seconds", rtxt, flags=re.IGNORECASE)
                    if m_wait:
                        reason_for_skip = f"join wait {int(m_wait.group(1))}s required"
                    elif "private" in rtxt.lower() or "not" in rtxt.lower():
                        reason_for_skip = reason_for_skip or "cannot join (private/restricted)"
                    else:
                        reason_for_skip = reason_for_skip or "join failed"
                    try:
                        queue_update(row_idx, header_map[HEADER_JOB], "skip")
                        queue_update(row_idx, header_map[HEADER_REASON], reason_for_skip)
                    except Exception as e_upd2:
                        print(f"Failed to write skip/reason to sheet after join fail: {e_upd2}")
                    continue
            else:
                # not a channel left/kicked case — no action required
                pass
        except Exception as e_joincheck:
            # don't allow attribute access errors to crash the script
            print(f"Join attempt error: {e_joincheck}")
            reason_for_skip = reason_for_skip or "error checking/joining"
            try:
                queue_update(row_idx, header_map[HEADER_JOB], "skip")
                queue_update(row_idx, header_map[HEADER_REASON], reason_for_skip)
            except Exception as e_upd3:
                print(f"Failed to write skip/reason after join attribute error: {e_upd3}")
            continue

        # ----------------- copy-only, rate-limited block -----------------
        forwarded_count = 0
        batch = []
        async def flush_batch():
            nonlocal batch, forwarded_count
            if not batch:
                return
            # Prefer copy_messages if available (fast, no reupload)
            if hasattr(client, "copy_messages"):
                try:
                    await client.copy_messages(TARGET_BOT_USERNAME, batch, from_peer=target_entity)
                    forwarded_count += len(batch)
                    print(f"Copied batch of {len(batch)} messages to @{TARGET_BOT_USERNAME} via copy_messages")
                    batch = []
                    return
                except errors.FloodWaitError as fw:
                    wait = int(getattr(fw, "seconds", 0) or 0)
                    reason = f"FloodWait {wait}s during copy"
                    print(reason)
                    if wait > MAX_FLOOD_WAIT_SECONDS:
                        queue_update(row_idx, header_map[HEADER_JOB], "skip")
                        queue_update(row_idx, header_map[HEADER_REASON], reason)
                        flush_updates()
                        batch = []
                        raise RuntimeError("Too long FloodWait, skipping channel")
                    else:
                        print(f"Sleeping for {wait+1}s then retrying copy_messages...")
                        await asyncio.sleep(wait + 1)
                        try:
                            await client.copy_messages(TARGET_BOT_USERNAME, batch, from_peer=target_entity)
                            forwarded_count += len(batch)
                            print(f"Copied batch after wait ({len(batch)} messages).")
                            batch = []
                            return
                        except Exception as e_retry:
                            reason = f"Failed after FloodWait retry: {e_retry}"
                            queue_update(row_idx, header_map[HEADER_JOB], "skip")
                            queue_update(row_idx, header_map[HEADER_REASON], reason)
                            flush_updates()
                            batch = []
                            raise RuntimeError(reason)
                except errors.RPCError as rpc_e:
                    reason = f"RPCError during copy: {rpc_e}"
                    print(reason)
                    queue_update(row_idx, header_map[HEADER_JOB], "skip")
                    queue_update(row_idx, header_map[HEADER_REASON], reason)
                    flush_updates()
                    batch = []
                    raise RuntimeError(reason)
                except Exception as e_copy:
                    # copy_messages not supported or failed — fall back to forwarding
                    print(f"copy_messages unavailable/failed: {e_copy}; falling back to forward_messages.")
            # Fallback: forward messages (cheaper than download+upload)
            try:
                # Telethon can forward multiple messages at once: forward_messages(entity, message_ids, from_peer=source)
                await client.forward_messages(TARGET_BOT_USERNAME, batch, from_peer=target_entity)
                forwarded_count += len(batch)
                print(f"Forwarded batch of {len(batch)} messages to @{TARGET_BOT_USERNAME}")
                batch = []
                return
            except errors.FloodWaitError as fw2:
                wait2 = int(getattr(fw2, "seconds", 0) or 0)
                reason2 = f"FloodWait {wait2}s during forward"
                print(reason2)
                if wait2 > MAX_FLOOD_WAIT_SECONDS:
                    queue_update(row_idx, header_map[HEADER_JOB], "skip")
                    queue_update(row_idx, header_map[HEADER_REASON], reason2)
                    flush_updates()
                    batch = []
                    raise RuntimeError("Too long FloodWait during forward; skipping channel")
                else:
                    print(f"Sleeping for {wait2+1}s then retrying forward...")
                    await asyncio.sleep(wait2 + 1)
                    try:
                        await client.forward_messages(TARGET_BOT_USERNAME, batch, from_peer=target_entity)
                        forwarded_count += len(batch)
                        print(f"Forwarded batch after wait ({len(batch)} messages).")
                        batch = []
                        return
                    except Exception as e_retry2:
                        reason = f"Failed after forward retry: {e_retry2}"
                        queue_update(row_idx, header_map[HEADER_JOB], "skip")
                        queue_update(row_idx, header_map[HEADER_REASON], reason)
                        flush_updates()
                        batch = []
                        raise RuntimeError(reason)
            except errors.RPCError as rpc_e3:
                reason = f"RPCError during forward: {rpc_e3}"
                print(reason)
                queue_update(row_idx, header_map[HEADER_JOB], "skip")
                queue_update(row_idx, header_map[HEADER_REASON], reason)
                flush_updates()
                batch = []
                raise RuntimeError(reason)
            except Exception as e_fwd:
                reason = f"Unexpected error during forward fallback: {e_fwd}"
                print(reason)
                queue_update(row_idx, header_map[HEADER_JOB], "skip")
                queue_update(row_idx, header_map[HEADER_REASON], reason)
                flush_updates()
                batch = []
                raise

        try:
            async for message in client.iter_messages(target_entity, limit=MESSAGES_TO_SCAN):
                if message is None:
                    continue

                # detect video
                is_video = False
                if getattr(message, "video", None):
                    is_video = True
                elif getattr(message, "document", None):
                    mime = getattr(message.document, "mime_type", "") or ""
                    if mime.startswith("video/"):
                        is_video = True

                if not is_video:
                    continue

                # collect id
                batch.append(message.id)

                # flush if batch full
                if len(batch) >= BATCH_SIZE:
                    await flush_batch()
                    # gentle pause between batches
                    await asyncio.sleep(DELAY_BETWEEN_BATCHES)

                # small delay between individual messages to be polite
                await asyncio.sleep(DELAY_BETWEEN_MESSAGES)

            # flush any remaining messages after loop
            if batch:
                await flush_batch()
        except RuntimeError as rte:
            # a controlled skip (reason already written in sheet)
            print(f"Skipping channel due to: {rte}")
            flush_updates()
            continue
        except Exception as e_iter:
            reason = f"Error iterating/copying messages: {e_iter}"
            print(reason)
            queue_update(row_idx, header_map[HEADER_JOB], "skip")
            queue_update(row_idx, header_map[HEADER_REASON], reason)
            flush_updates()
            continue

        # after scanning and copying
        if forwarded_count > 0:
            queue_update(row_idx, header_map[HEADER_JOB], "forwarded")
            queue_update(row_idx, header_map[HEADER_NUMBER_OF_VIDEOS], str(forwarded_count))
            queue_update(row_idx, header_map[HEADER_REASON], "")  # clear any previous reason
            print(f"Row {row_idx}: copied {forwarded_count} videos. Pausing until Enter is pressed to continue to next channel.")
            input("Press Enter to continue to the next channel...")
            flush_updates()
        else:
            queue_update(row_idx, header_map[HEADER_JOB], "skip")
            queue_update(row_idx, header_map[HEADER_REASON], "no videos found or copy failed")
            print(f"Row {row_idx}: no video copied; marked skip.")
            flush_updates()


    # finished
    await client.disconnect()
    print("Done processing all rows.")


if __name__ == "__main__":
    asyncio.run(main())
