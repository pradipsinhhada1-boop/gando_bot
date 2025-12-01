# export_import_data.py
import os
import io
import csv
import asyncio
import asyncpg
import tempfile
import shutil
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from typing import List, Dict, Iterable, Tuple, Any, Optional
from google.auth.transport.requests import Request

import gspread
from google.oauth2.credentials import Credentials as UserCredentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload


from aiogram import Bot, Dispatcher, types
from aiogram.fsm.storage.memory import MemoryStorage

# ---------------- CONFIG ----------------
DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"   # kept for backup usage in import_all_from_sheets_or_drive
TOKEN_FILE = Path("data") / "token.json"
CLIENT_SECRET_FILE = Path("data") / "client_secret.json"


# Either the URL or spreadsheet id; if None the script will create a new sheet on export
SPREADSHEET_ID_OR_URL = "https://docs.google.com/spreadsheets/d/18ndaMfEEGfiSPaBKp55iJYABY_mgi5miM4TrIhyHv_Q/edit"

# restrict to admin(s): list of telegram numeric ids
ADMIN_IDS = {6539107741}  # <- replace/add your admin ids

# thresholds
SHEET_ROW_LIMIT = 1000000   # above this, fallback to CSV+Drive upload

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

# ---------------- Postgres CONFIG & pool ----------------
# Use env var if set, otherwise local dev DB
PG_DSN = os.environ.get("PG_DSN", "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando")

_pg_pool: Optional[asyncpg.Pool] = None
# Per-table column type hints. Keys are table names; values are maps col_name -> hint.
# Hints: "int", "decimal", "datetime", "text".
COL_TYPE_HINTS = {
    "users": {
        "user_id": "int",
        "username": "text",
        "role": "text",
        "coins": "decimal",
        "appid_1": "text",
        "appid_2": "text",
        "total_spent": "decimal",
        "total_earned": "decimal",
        "desc": "text",
        "registered_at": "datetime",
    },
    "listings": {
        "listing_id": "text",
        "seller_id": "int",
        "appid_1": "text",
        "appid_2": "text",
        "title": "text",
        "album": "text",
        "price": "decimal",
        "file_id": "text",
        "file_type": "text",
        "file_text": "text",
        "from_chat_id_user": "int",
        "message_id_user": "int",
        "from_chat_id_channel": "int",
        "message_id_channel": "int",
        "created_at": "datetime",
        "status": "text",
        "album_seq": "int",
        "last_error": "text",
        "retries": "int",
        "preview_file_id": "text",
        "duration": "int",
        "file_size": "int",
        "from_chat_id_channel_preview": "int",
        "message_id_channel_preview": "int",
        "preview_upload_file_id": "text",
    },
    "ledger": {
        "tx_id": "text",
        "buyer_id": "text",
        "seller_id": "text",
        "listing_id": "text",
        "amount": "decimal",
        "fee": "decimal",
        "timestamp": "datetime",
        "type": "text",
    },
    "requests": {
        "from_user_id": "int",
        "from_appid": "text",
        "to_user_id": "int",
        "archived_message_id": "int",
        "ist_time": "datetime",
    },
}

import re
from datetime import timezone

def _coerce_cell_value(v, hint: str | None):
    """
    Coerce raw sheet/string values into appropriate Python types for asyncpg,
    based on a simple type hint:
      - hint == "int"      -> int or None
      - hint == "decimal"  -> Decimal or None
      - hint == "datetime" -> datetime (tz-aware) or None
      - hint == "text"/None -> str or None (no numeric conversion)
    """
    if v is None:
        return None

    # already proper types
    if isinstance(v, (int, float, Decimal, datetime)):
        # if datetime and naive, attach UTC for timestamptz columns
        if isinstance(v, datetime) and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v

    if isinstance(v, str):
        s = v.strip()
        if s == "":
            return None

        if hint == "datetime":
            # normalize common variants, try multiple parsing strategies
            candidate = s

            # convert "YYYY-MM-DD HH:MM:SS..." -> "YYYY-MM-DDTHH:MM:SS..."
            if " " in candidate and "T" not in candidate:
                candidate = candidate.replace(" ", "T", 1)

            # quick attempt with fromisoformat
            try:
                dt = datetime.fromisoformat(candidate)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except Exception:
                pass

            # handle single-digit hour like "YYYY-MM-DD 1:26:30" -> pad hour to "01"
            m = re.match(r"^(\d{4}-\d{2}-\d{2})[T\s]+(\d{1,2}:\d{2}:\d{2}(?:\.\d+)?)(.*)$", s)
            if m:
                datepart, timepart, rest = m.groups()
                # ensure hour is zero-padded
                h_rest = timepart.split(":", 1)
                hour = h_rest[0].zfill(2)
                rest_time = ":" + h_rest[1] if len(h_rest) > 1 else ""
                rebuilt = f"{datepart}T{hour}{rest_time}{rest}"
                try:
                    dt = datetime.fromisoformat(rebuilt)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt
                except Exception:
                    pass

            # try a few common strptime formats (no tz)
            fmts = [
                "%Y-%m-%dT%H:%M:%S.%f%z",
                "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f%z",
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S%z",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
            ]
            for fmt in fmts:
                try:
                    dt = datetime.strptime(s, fmt)
                    # attach UTC if naive
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt
                except Exception:
                    continue

            # last resort: return original string so caller can see a readable error
            return s

        if hint == "int":
            if s.lstrip("+-").isdigit():
                try:
                    return int(s)
                except Exception:
                    return s
            return None

        if hint == "decimal":
            try:
                return Decimal(s)
            except Exception:
                return None

        # default: treat as text
        return s

    # fallback: keep original
    return v

async def get_pg_pool() -> asyncpg.Pool:
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(dsn=PG_DSN, min_size=1, max_size=5)
    return _pg_pool

# ---------------- helpers to access DB (Postgres) ----------------
async def read_table_rows(table_name: str) -> List[Dict[str, Any]]:
    """Return list of dict rows for given table (all rows) from Postgres."""
    pool = await get_pg_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT * FROM {table_name}")
        return [dict(r) for r in rows]

async def replace_table_rows(table_name: str, cols, rows):
    """
    Replace table contents in Postgres.
    cols: list of column names.
    rows: iterable of tuples/lists matching cols order.
    This deletes all rows then inserts the provided rows in batches.
    """
    if not cols:
        return

    pool = await get_pg_pool()

    # Prepare per-column type hints based on table name and column names
    table_hints = COL_TYPE_HINTS.get(table_name, {})
    col_hints = [table_hints.get(c, None) for c in cols]

    cols_sql = ", ".join(f'"{c}"' for c in cols)
    placeholders = ", ".join(f"${i+1}" for i in range(len(cols)))
    insert_sql = f"INSERT INTO {table_name} ({cols_sql}) VALUES ({placeholders})"

    BATCH_SIZE = 500

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(f"DELETE FROM {table_name}")

            if rows:
                batch = []
                for row in rows:
                    seq = list(row)
                    cleaned = []
                    for idx, v in enumerate(seq):
                        hint = col_hints[idx] if idx < len(col_hints) else None
                        cleaned.append(_coerce_cell_value(v, hint))
                    batch.append(tuple(cleaned))

                    if len(batch) >= BATCH_SIZE:
                        await conn.executemany(insert_sql, batch)
                        batch.clear()

                if batch:
                    await conn.executemany(insert_sql, batch)

# ---------------- Google creds / clients ----------------
def creds_from_oauth():
    """
    Load user OAuth credentials from token.json if available,
    otherwise run browser flow using client_secret.json and save token.
    """
    creds = None
    if TOKEN_FILE.exists():
        creds = UserCredentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    # If no valid creds (or expired without refresh token), run flow
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())  # optional if you import google.auth.transport.requests.Request
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CLIENT_SECRET_FILE),
                SCOPES,
            )
            creds = flow.run_local_server(port=0)
        # Save the credentials for next runs
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
    return creds

def get_gspread_client():
    creds = creds_from_oauth()
    return gspread.authorize(creds)

def get_drive_service():
    creds = creds_from_oauth()
    return build("drive", "v3", credentials=creds)

# ---------------- Utilities ----------------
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

# convert list of dicts to rows (header + rows)
def dicts_to_sheet_rows(dict_rows):
    if not dict_rows:
        return []
    headers = list(dict_rows[0].keys())
    out = [headers]
    for d in dict_rows:
        out.append([ ("" if d.get(h) is None else str(d.get(h))) for h in headers ])
    return out

# convert sheet rows (list of lists) to list of dicts using headers
def sheet_rows_to_dicts(rows):
    if not rows or len(rows) < 1:
        return []
    headers = rows[0]
    out = []
    for row in rows[1:]:
        d = {}
        for i, h in enumerate(headers):
            d[h] = row[i] if i < len(row) else ""
        out.append(d)
    return out

# safe file upload to Drive, return file webViewLink
def upload_file_to_drive(file_bytes: bytes, filename: str, mime_type="text/csv"):
    svc = get_drive_service()
    media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype=mime_type, resumable=True)
    file_metadata = {"name": filename}
    f = svc.files().create(body=file_metadata, media_body=media, fields="id, webViewLink").execute()
    file_id = f.get("id")
    web_link = f.get("webViewLink")
    return file_id, web_link

# ---------------- Export / Import actions ----------------
async def export_all_to_sheets_or_drive(bot_chat_id: int, spreadsheet_id_or_url=None):
    """
    Export four tables to a single Google Spreadsheet (one sheet per table).
    If a table is large (>SHEET_ROW_LIMIT), export as CSV and upload to Drive instead.
    Returns a list of results messages (strings).
    """
    results = []
    gc = get_gspread_client()
    sid = spreadsheet_id_from_url(spreadsheet_id_or_url)

    # if no SID provided create a new spreadsheet
    if not sid:
        sh = gc.create(f"gando-export-{datetime.utcnow().isoformat()}")
        sid = sh.id
        results.append(f"Created new spreadsheet: {sh.url}")
    else:
        try:
            sh = gc.open_by_key(sid)
        except Exception as e:
            # maybe URL given; try open_by_url (fallback using open_by_key still)
            sh = gc.open_by_key(sid)

    # tables to export: users, listings, ledger, requests
    tables = ["users", "listings", "ledger", "requests"]
    for t in tables:
        rows = await read_table_rows(t)
        n = len(rows)
        if n == 0:
            results.append(f"{t}: 0 rows (skipped)")
            continue

        # If too big, export CSV and upload to Drive
        if n > SHEET_ROW_LIMIT:
            # write CSV bytes
            headers = list(rows[0].keys())
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(headers)
            for r in rows:
                w.writerow([r.get(h, "") for h in headers])
            csv_bytes = buf.getvalue().encode("utf-8")
            filename = f"gando_{t}_{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.csv"
            file_id, web_link = upload_file_to_drive(csv_bytes, filename, mime_type="text/csv")
            results.append(f"{t}: exported {n} rows as CSV and uploaded to Drive: {web_link}")
            continue

        # else write into a sheet/tab
        # create or clear worksheet with title = table name
        try:
            try:
                worksheet = sh.worksheet(t)
                sh.del_worksheet(worksheet)
            except Exception:
                pass
            worksheet = sh.add_worksheet(title=t, rows=str(max(100, n+10)), cols="50")
            sheet_rows = dicts_to_sheet_rows(rows)
            # batch update
            worksheet.update(sheet_rows)
            results.append(f"{t}: written {n} rows to sheet '{t}'")
        except Exception as e:
            results.append(f"{t}: failed to write to sheet: {e}. Falling back to CSV upload.")
            # fallback to CSV upload
            headers = list(rows[0].keys())
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(headers)
            for r in rows:
                w.writerow([r.get(h, "") for h in headers])
            csv_bytes = buf.getvalue().encode("utf-8")
            filename = f"gando_{t}_{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.csv"
            file_id, web_link = upload_file_to_drive(csv_bytes, filename, mime_type="text/csv")
            results.append(f"{t}: exported {n} rows as CSV and uploaded to Drive: {web_link}")

    return sid, results

async def import_all_from_sheets_or_drive(bot_chat_id: int, spreadsheet_id_or_url=None):
    """
    Import tables back from the spreadsheet. This will:
      1) backup DB file to backups folder (if DB_PATH exists)
      2) read each worksheet; if missing, skip
      3) replace table contents with sheet data
    """
    # create DB backup (only if sqlite file exists)
    bkdir = Path(DATA_DIR) / "backups"
    bkdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    backup_path = bkdir / f"gando.db.backup.{ts}"
    if DB_PATH.exists():
        shutil.copy2(DB_PATH, backup_path)
        results = [f"DB backup created: {backup_path}"]
    else:
        results = [f"DB backup skipped (no local sqlite file at {DB_PATH})"]

    gc = get_gspread_client()
    sid = spreadsheet_id_from_url(spreadsheet_id_or_url)
    if not sid:
        raise RuntimeError("No spreadsheet id provided for import.")

    sh = gc.open_by_key(sid)

    # For each sheet, if present, read rows and replace DB table
    table_map = {
        "users": "users",
        "listings": "listings",
        "ledger": "ledger",
        "requests": "requests"
    }

    for sheet_name, table_name in table_map.items():
        try:
            ws = sh.worksheet(sheet_name)
        except Exception:
            results.append(f"{sheet_name}: worksheet not found (skipped)")
            continue

        all_values = ws.get_all_values()
        dict_rows = sheet_rows_to_dicts(all_values)
        if not dict_rows:
            results.append(f"{sheet_name}: no rows (skipped)")
            continue

        # Optional cleanup for specific tables
        if table_name == "listings":
            # Drop rows with bad/empty listing_id and deduplicate by listing_id
            original_count = len(dict_rows)
            filtered: List[Dict[str, Any]] = []
            seen_ids = set()

            for d in dict_rows:
                lid = (d.get("listing_id") or "").strip()

                # Treat obvious junk IDs as invalid
                if not lid or lid in ("0", "0.0", "0.00", "0.00E+00"):
                    continue

                # Skip duplicates, keep first occurrence
                if lid in seen_ids:
                    continue

                seen_ids.add(lid)
                filtered.append(d)

            skipped = original_count - len(filtered)
            dict_rows = filtered
            if skipped > 0:
                results.append(
                    f"{sheet_name}: skipped {skipped} row(s) with empty/invalid/duplicate listing_id"
                )

            if not dict_rows:
                results.append(f"{sheet_name}: no valid rows after filtering (skipped)")
                continue

        # Convert dict_rows into insert rows with columns in DB schema order
        cols = list(dict_rows[0].keys())

        # prepare rows as tuples matching cols
        insert_rows: List[Tuple] = []
        for d in dict_rows:
            rowtuple = tuple(d.get(c, "") for c in cols)
            insert_rows.append(rowtuple)

        # Replace table contents. (This deletes all existing rows.)
        await replace_table_rows(table_name, cols, insert_rows)
        results.append(f"{sheet_name}: replaced {len(insert_rows)} rows into DB table '{table_name}'.")

    return results

# ---------------- Telegram handlers ----------------
async def is_admin(user_id: int):
    return int(user_id) in ADMIN_IDS

async def cmd_export(message: types.Message):
    # if not await is_admin(message.from_user.id):
    #     await message.reply("Unauthorized.")
    #     return
    await message.reply("Starting export... This can take a while for large tables. I will reply with results.")
    try:
        sid, results = await export_all_to_sheets_or_drive(message.from_user.id, SPREADSHEET_ID_OR_URL)
        msg = [f"Spreadsheet ID: {sid}"] + results
        await message.reply("\n".join(msg))
    except Exception as e:
        await message.reply(f"Export failed: {e}")

async def cmd_import(message: types.Message):
    # if not await is_admin(message.from_user.id):
    #     await message.reply("Unauthorized.")
    #     return
    await message.reply("Starting import... Creating DB backup and replacing tables. This is destructive.")
    try:
        results = await import_all_from_sheets_or_drive(message.from_user.id, SPREADSHEET_ID_OR_URL)
        await message.reply("\n".join(results))
    except Exception as e:
        await message.reply(f"Import failed: {e}")

# ---------------- optional test runner ----------------
if __name__ == "__main__":
    # quick local test (exports to your SPREADSHEET_ID_OR_URL or creates a new one)
    async def _test_export():
        sid, results = await export_all_to_sheets_or_drive(0, SPREADSHEET_ID_OR_URL)
        print("SID:", sid)
        for r in results:
            print(r)
    asyncio.run(_test_export())
