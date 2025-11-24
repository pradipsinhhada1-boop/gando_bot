# export_import_data.py
import os
import io
import csv
import asyncio
import aiosqlite
import tempfile
import shutil
from pathlib import Path
from datetime import datetime
from decimal import Decimal

import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

from aiogram import Bot, Dispatcher, types
from aiogram.fsm.storage.memory import MemoryStorage

# ---------------- CONFIG ----------------
DATA_DIR = "gando"
DB_PATH = Path(DATA_DIR) / "gando.db"
SERVICE_ACCOUNT_FILE = Path("data") / "google_cred.json"

# Either the URL or spreadsheet id; if None the script will create a new sheet on export
SPREADSHEET_ID_OR_URL = "https://docs.google.com/spreadsheets/d/18ndaMfEEGfiSPaBKp55iJYABY_mgi5miM4TrIhyHv_Q/edit"

# restrict to admin(s): list of telegram numeric ids
ADMIN_IDS = {6539107741}  # <- replace/add your admin ids

# thresholds
SHEET_ROW_LIMIT = 10000   # above this, fallback to CSV+Drive upload

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

# ---------------- helpers to access DB ----------------
# NOTE: these should match your storage_sql helpers; we implement local minimal versions here
async def read_table_rows(table_name):
    """Return list of dict rows for given table (all rows)."""
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(f"SELECT * FROM {table_name}")
        rows = await cur.fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]

async def replace_table_rows(table_name, cols, rows):
    """
    Replace table contents. cols: list of column names. rows: list of tuples/iterables matching cols.
    This deletes all rows then inserts the provided rows.
    """
    async with aiosqlite.connect(str(DB_PATH)) as conn:
        await conn.execute("BEGIN")
        await conn.execute(f"DELETE FROM {table_name}")
        if rows:
            placeholders = ",".join(["?"] * len(cols))
            sql = f"INSERT INTO {table_name} ({','.join(cols)}) VALUES ({placeholders})"
            await conn.executemany(sql, rows)
        await conn.commit()

# ---------------- Google creds / clients ----------------
def creds_from_sa_file():
    return Credentials.from_service_account_file(str(SERVICE_ACCOUNT_FILE), scopes=SCOPES)

def get_gspread_client():
    creds = creds_from_sa_file()
    return gspread.authorize(creds)

def get_drive_service():
    creds = creds_from_sa_file()
    return build("drive", "v3", credentials=creds)

# ---------------- Utilities ----------------
def spreadsheet_id_from_url(url_or_id):
    if not url_or_id:
        return None
    if "docs.google.com" in url_or_id:
        # extract between '/d/' and next '/'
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
            # maybe URL given; try open_by_url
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
      1) backup DB file to backups folder
      2) read each worksheet; if missing, skip
      3) replace table contents with sheet data
    """
    # create DB backup
    bkdir = Path(DATA_DIR) / "backups"
    bkdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    backup_path = bkdir / f"gando.db.backup.{ts}"
    shutil.copy2(DB_PATH, backup_path)
    results = [f"DB backup created: {backup_path}"]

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

        # Convert dict_rows into insert rows with columns in DB schema order
        cols = list(dict_rows[0].keys())

        # prepare rows as tuples matching cols. For safety, convert empty strings to NULLs if desired.
        insert_rows = []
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
