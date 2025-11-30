#!/usr/bin/env python3
"""
Dump tables from old SQLite gando.db to CSV files.

- Expects a SQLite file at DB_PATH
- Writes CSVs (users.csv, listings.csv, ledger.csv, requests.csv) in the same folder as the DB
"""

import sqlite3
import csv
from pathlib import Path

# ====== CONFIG ======

# Path to your old SQLite DB (adjust if needed)
# For you: C:\Users\pradi\Desktop\pyworkspace\gando\gando.db
DB_PATH = Path(r"C:\Users\pradi\Desktop\pyworkspace\gando\gando.db")

# Tables to export and their CSV filenames
TABLES = {
    "users": "users.csv",
    "listings": "listings.csv",
    "ledger": "ledger.csv",
    "requests": "requests.csv",
}

# ====== IMPLEMENTATION ======

def export_table_to_csv(conn: sqlite3.Connection, table_name: str, csv_path: Path):
    print(f"[INFO] Exporting table '{table_name}' to '{csv_path}'")

    cur = conn.cursor()
    cur.execute(f"SELECT * FROM {table_name}")
    rows = cur.fetchall()
    col_names = [desc[0] for desc in cur.description]

    csv_path.parent.mkdir(parents=True, exist_ok=True)

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        # header
        writer.writerow(col_names)
        # rows
        for row in rows:
            writer.writerow(row)

    print(f"[OK] {table_name}: {len(rows)} rows written")


def main():
    if not DB_PATH.exists():
        print(f"[FATAL] SQLite DB not found at: {DB_PATH}")
        return

    out_dir = DB_PATH.parent
    print(f"[INFO] Using DB: {DB_PATH}")
    print(f"[INFO] CSVs will be written in: {out_dir}")

    conn = sqlite3.connect(str(DB_PATH))

    try:
        for table, filename in TABLES.items():
            csv_path = out_dir / filename
            try:
                export_table_to_csv(conn, table, csv_path)
            except Exception as e:
                print(f"[WARN] Failed to export table '{table}': {e}")
    finally:
        conn.close()
        print("[INFO] Done.")

if __name__ == "__main__":
    main()
