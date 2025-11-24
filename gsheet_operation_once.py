#!/usr/bin/env python3
"""
Download Google Sheet as CSV, dedupe by file_id preserving best row by metadata,
create a LOCAL CSV backup, and write results back to the sheet (or save deduped CSV locally
if sheet is too large or write fails).

Requires helper functions/constants in export_import_data:
  - creds_from_sa_file()
  - get_gspread_client()
  - spreadsheet_id_from_url()
  - SPREADSHEET_ID_OR_URL, SHEET_ROW_LIMIT

Run: python gsheet_operation_once.py
"""

import csv
import io
import sys
import time
from pathlib import Path
import datetime
from export_import_data import creds_from_sa_file, get_gspread_client, spreadsheet_id_from_url, SPREADSHEET_ID_OR_URL, SHEET_ROW_LIMIT
import gspread

# Local backup directory (created automatically)
LOCAL_BACKUP_DIR = Path("gando") / "gsheet_backups"
LOCAL_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
TARGET_SHEET_NAME = "listings"

# ---------- utility helpers ----------
def _is_string_present(v):
    return v is not None and str(v).strip() != ""

def _is_numeric_present(v):
    if v is None:
        return False
    s = str(v).strip()
    if s == "":
        return False
    try:
        n = float(s)
        # treat 0 as not present (same as earlier behaviour). Change if you want 0 to count.
        return n != 0
    except Exception:
        # if can't parse as number, treat as present if non-empty
        return True

def score_row_dict(row, preview_key="preview_file_id", duration_key="duration", filesize_key="file_size"):
    s = 0
    if _is_string_present(row.get(preview_key)):
        s += 1
    if _is_numeric_present(row.get(duration_key)):
        s += 1
    if _is_numeric_present(row.get(filesize_key)):
        s += 1
    return s

# ---------- CSV read/write helpers ----------
def rows_to_csv_bytes(rows, header):
    """rows: list of dicts (keys header). Returns bytes of CSV (utf-8)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header)
    w.writeheader()
    for r in rows:
        # ensure all header keys present
        out = {k: ("" if r.get(k) is None else r.get(k)) for k in header}
        w.writerow(out)
    data = buf.getvalue().encode("utf-8")
    buf.close()
    return data

def csv_bytes_to_rows(csv_bytes):
    s = csv_bytes.decode("utf-8")
    buf = io.StringIO(s)
    reader = csv.DictReader(buf)
    rows = [dict(r) for r in reader]
    header = reader.fieldnames
    buf.close()
    return header, rows

# ---------- main dedupe logic ----------
def dedupe_rows_by_fileid(rows, header):
    """
    rows: list of dicts (raw as read from sheet/CSV)
    returns (kept_rows, removed_count, groups_info)
    """
    groups = {}  # file_id -> list of (index, row)
    for idx, r in enumerate(rows):
        fid = (r.get("file_id") or "").strip()
        # treat empty file_id as its own group but we won't dedupe them across rows
        groups.setdefault(fid, []).append((idx, r))

    kept_rows = []
    removed_count = 0
    groups_info = {}
    for fid, items in groups.items():
        if fid == "":
            # preserve all rows with empty file_id (not considered duplicates by file_id)
            for _, r in items:
                kept_rows.append(r)
            groups_info[fid] = {"kept": len(items), "removed": 0}
            continue

        if len(items) == 1:
            kept_rows.append(items[0][1])
            groups_info[fid] = {"kept": 1, "removed": 0}
            continue

        # choose best by score
        best_idx = None
        best_score = -1
        best_row = None
        for i, r in items:
            sc = score_row_dict(r)
            if sc > best_score:
                best_score = sc
                best_idx = i
                best_row = r
        # keep best, remove others
        kept_rows.append(best_row)
        removed = len(items) - 1
        removed_count += removed
        groups_info[fid] = {"kept": 1, "removed": removed, "best_score": best_score}

    return kept_rows, removed_count, groups_info

# ---------- high-level flow ----------
def fetch_sheet_rows(gs_client, spreadsheet_id):
    """
    Use gspread to fetch worksheet values and convert to list-of-dicts.
    Returns (header, rows_list_of_dicts, worksheet_object, spreadsheet_title)
    """
    sh = gs_client.open_by_key(spreadsheet_id)
    ws = sh.worksheet(TARGET_SHEET_NAME)
    values = ws.get_all_values()  # returns list of rows (list of lists)
    if not values:
        return [], [], ws, sh.title
    header = values[0]
    data_rows = values[1:]
    rows = []
    for r in data_rows:
        # pad shorter rows
        padded = r + [""] * max(0, len(header) - len(r))
        d = {header[i]: padded[i] for i in range(len(header))}
        rows.append(d)
    return header, rows, ws, sh.title

def write_rows_back_to_worksheet(ws, header, rows):
    """
    Clears the worksheet and writes header + rows back (values only).
    Uses gspread update(values) which sets whole-range in one call; this is fine for small/medium sheets.
    """
    # Prepare values as list of lists
    values = [header]
    for r in rows:
        rowvals = [r.get(h, "") for h in header]
        values.append(rowvals)
    # clear and write
    ws.clear()
    ws.update(values)
    return True

# ---------- main runnable ----------
def main():
    print("[START] dedupe_gsheet_via_csv.py (local-only backup + dedupe)")
    # resolve spreadsheet id
    sid = spreadsheet_id_from_url(SPREADSHEET_ID_OR_URL)
    if not sid:
        print("SPREADSHEET_ID_OR_URL not set or invalid. Aborting.")
        return

    client = get_gspread_client()
    print("Fetching sheet...")
    header, rows, ws, spreadsheet_title = fetch_sheet_rows(client, sid)
    if not header:
        print("Empty sheet or no header found. Aborting.")
        return

    total_rows = len(rows)
    print(f"Downloaded {total_rows} rows (excluding header).")

    # create local backup CSV (write to LOCAL_BACKUP_DIR)
    csv_bytes = rows_to_csv_bytes(rows, header)
    ts = int(time.time())
    ts_readable = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    backup_fname = f"{spreadsheet_title}_{ws.title}_backup_{ts_readable}_{ts}.csv"
    backup_path = LOCAL_BACKUP_DIR / backup_fname
    backup_path.write_bytes(csv_bytes)
    print("Local backup saved to:", str(backup_path.resolve()))

    # dedupe
    kept_rows, removed_count, groups_info = dedupe_rows_by_fileid(rows, header)
    print(f"Dedupe done. Kept {len(kept_rows)} rows, removed {removed_count} rows.")

    # decide whether to write back to sheet or fallback to local CSV (large sheet)
    if len(kept_rows) + 1 <= SHEET_ROW_LIMIT:
        print("Writing deduped data back to sheet (this may be slow for very large sheets)...")
        try:
            write_rows_back_to_worksheet(ws, header, kept_rows)
            print("Sheet updated successfully.")
            print(f"Removed {removed_count} duplicate rows.")
        except Exception as e:
            print("Failed to write back to sheet:", e)
            # fallback: save deduped CSV locally for manual upload
            out_bytes = rows_to_csv_bytes(kept_rows, header)
            dedup_fname = f"{spreadsheet_title}_{ws.title}_deduped_{ts_readable}_{ts}.csv"
            dedup_path = LOCAL_BACKUP_DIR / dedup_fname
            dedup_path.write_bytes(out_bytes)
            print("Saved deduped CSV locally instead:", str(dedup_path.resolve()))
            print("You can manually import this CSV into Google Sheets if desired.")
    else:
        print(f"Sheet row limit {SHEET_ROW_LIMIT} exceeded; skipping direct sheet update.")
        out_bytes = rows_to_csv_bytes(kept_rows, header)
        dedup_fname = f"{spreadsheet_title}_{ws.title}_deduped_{ts_readable}_{ts}.csv"
        dedup_path = LOCAL_BACKUP_DIR / dedup_fname
        dedup_path.write_bytes(out_bytes)
        print("Uploaded deduped CSV to local file:", str(dedup_path.resolve()))
        print("Please import this CSV into Google Sheets manually (or reduce SHEET_ROW_LIMIT).")

    print("[DONE]")

if __name__ == "__main__":
    main()
