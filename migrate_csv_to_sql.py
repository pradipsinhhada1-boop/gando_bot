# gando/migrate_csv_to_sqlite.py
import os
import csv
import sqlite3
from decimal import Decimal
from pathlib import Path

DATA_DIR = "gando"
DB_PATH = os.path.join(DATA_DIR, "gando.db")

USERS_CSV = os.path.join(DATA_DIR, "users.csv")
LISTINGS_CSV = os.path.join(DATA_DIR, "listings.csv")
LEDGER_CSV = os.path.join(DATA_DIR, "ledger.csv")
REQUESTS_CSV = os.path.join(DATA_DIR, "requests.csv")

def ensure_db_and_migrate():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    c = conn.cursor()

    # Create tables
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        username TEXT,
        role TEXT,
        coins TEXT,
        appid_1 TEXT,
        appid_2 TEXT,
        total_spent TEXT,
        total_earned TEXT,
        desc TEXT,
        registered_at TEXT
    );

    CREATE TABLE IF NOT EXISTS listings (
        listing_id TEXT PRIMARY KEY,
        seller_id TEXT,
        appid_1 TEXT,
        appid_2 TEXT,
        title TEXT,
        album TEXT,
        price TEXT,
        file_id TEXT,
        file_type TEXT,
        file_text TEXT,
        from_chat_id_user TEXT,
        message_id_user TEXT,
        from_chat_id_channel TEXT,
        message_id_channel TEXT,
        created_at TEXT,
        status TEXT,
        album_seq INTEGER DEFAULT NULL
    );

    CREATE TABLE IF NOT EXISTS ledger (
        tx_id TEXT PRIMARY KEY,
        buyer_id TEXT,
        seller_id TEXT,
        listing_id TEXT,
        amount TEXT,
        fee TEXT,
        timestamp TEXT,
        type TEXT
    );

    CREATE TABLE IF NOT EXISTS requests (
        from_user_id TEXT,
        from_appid TEXT,
        to_user_id TEXT,
        archived_message_id TEXT,
        ist_time TEXT
    );
    """)

    # indexes
    c.execute("CREATE INDEX IF NOT EXISTS idx_listings_album ON listings(album)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_listings_appid2 ON listings(appid_2)")
    conn.commit()

    # Import CSVs only if DB is empty
    c.execute("SELECT COUNT(1) FROM users")
    users_count = c.fetchone()[0]
    if users_count == 0 and os.path.exists(USERS_CSV):
        with open(USERS_CSV, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            rows = []
            for r in rd:
                rows.append((
                    r.get("user_id", ""),
                    r.get("username", ""),
                    r.get("role", ""),
                    r.get("coins", "0"),
                    r.get("appid_1", ""),
                    r.get("appid_2", ""),
                    r.get("total_spent", "0"),
                    r.get("total_earned", "0"),
                    r.get("desc", ""),
                    r.get("registered_at", ""),
                ))
        c.executemany("INSERT OR REPLACE INTO users VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
        print("Imported users:", len(rows))

    c.execute("SELECT COUNT(1) FROM listings")
    listings_count = c.fetchone()[0]
    if listings_count == 0 and os.path.exists(LISTINGS_CSV):
        with open(LISTINGS_CSV, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            rows = []
            for r in rd:
                rows.append((
                    r.get("listing_id",""),
                    r.get("seller_id",""),
                    r.get("appid_1",""),
                    r.get("appid_2",""),
                    r.get("title",""),
                    r.get("album",""),
                    r.get("price","0"),
                    r.get("file_id",""),
                    r.get("file_type",""),
                    r.get("file_text",""),
                    r.get("from_chat_id_user") or r.get("from_chat_id") or "",
                    r.get("message_id_user") or r.get("message_id") or "",
                    r.get("from_chat_id_channel",""),
                    r.get("message_id_channel",""),
                    r.get("created_at",""),
                    r.get("status","pending"),
                    None
                ))
        c.executemany("""
            INSERT OR REPLACE INTO listings (
                listing_id, seller_id, appid_1, appid_2, title, album, price,
                file_id, file_type, file_text, from_chat_id_user, message_id_user,
                from_chat_id_channel, message_id_channel, created_at, status, album_seq
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, rows)
        conn.commit()
        print("Imported listings:", len(rows))

    c.execute("SELECT COUNT(1) FROM ledger")
    ledger_count = c.fetchone()[0]
    if ledger_count == 0 and os.path.exists(LEDGER_CSV):
        with open(LEDGER_CSV, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            rows = []
            for r in rd:
                rows.append((
                    r.get("tx_id",""),
                    r.get("buyer_id",""),
                    r.get("seller_id",""),
                    r.get("listing_id",""),
                    r.get("amount","0"),
                    r.get("fee","0"),
                    r.get("timestamp",""),
                    r.get("type",""),
                ))
        c.executemany("INSERT OR REPLACE INTO ledger VALUES (?,?,?,?,?,?,?,?)", rows)
        conn.commit()
        print("Imported ledger:", len(rows))

    c.execute("SELECT COUNT(1) FROM requests")
    req_count = c.fetchone()[0]
    if req_count == 0 and os.path.exists(REQUESTS_CSV):
        with open(REQUESTS_CSV, newline="", encoding="utf-8") as f:
            rd = csv.DictReader(f)
            rows = []
            for r in rd:
                rows.append((
                    r.get("from_user_id",""),
                    r.get("from_appid",""),
                    r.get("to_user_id",""),
                    r.get("archived_message_id",""),
                    r.get("ist_time",""),
                ))
        c.executemany("INSERT INTO requests VALUES (?,?,?,?,?)", rows)
        conn.commit()
        print("Imported requests:", len(rows))

    conn.close()
    print("DB ready at", DB_PATH)

if __name__ == "__main__":
    ensure_db_and_migrate()
