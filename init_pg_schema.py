import os
import psycopg2

PG_DSN = os.environ.get(
    "PG_DSN",
    "postgresql://gando_user:gando_pass@127.0.0.1:5432/gando",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id           BIGINT PRIMARY KEY,
    username          TEXT,
    role              TEXT,
    coins             NUMERIC,
    appid_1           TEXT,
    appid_2           TEXT,
    total_spent       NUMERIC,
    total_earned      NUMERIC,
    "desc"            TEXT,
    registered_at     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS listings (
    listing_id                     TEXT PRIMARY KEY,
    seller_id                      BIGINT,
    appid_1                        TEXT,
    appid_2                        TEXT,
    title                          TEXT,
    album                          TEXT,
    price                          NUMERIC,
    file_id                        TEXT,
    file_type                      TEXT,
    file_text                      TEXT,
    from_chat_id_user              BIGINT,
    message_id_user                BIGINT,
    from_chat_id_channel           BIGINT,
    message_id_channel             BIGINT,
    created_at                     TIMESTAMPTZ,
    status                         TEXT,
    album_seq                      INTEGER,
    last_error                     TEXT,
    retries                        INTEGER,
    preview_file_id                TEXT,
    duration                       INTEGER,
    file_size                      BIGINT,
    from_chat_id_channel_preview   BIGINT,
    message_id_channel_preview     BIGINT,
    preview_upload_file_id         TEXT
);

CREATE TABLE IF NOT EXISTS ledger (
    tx_id        TEXT PRIMARY KEY,
    buyer_id     TEXT,
    seller_id    TEXT,
    listing_id   TEXT,
    amount       NUMERIC,
    fee          NUMERIC,
    "timestamp"  TIMESTAMPTZ,
    "type"       TEXT
);

CREATE TABLE IF NOT EXISTS requests (
    from_user_id         BIGINT,
    from_appid           TEXT,
    to_user_id           BIGINT,
    archived_message_id  BIGINT,
    ist_time             TIMESTAMPTZ
);
"""

def main():
    print(f"Connecting to PostgreSQL via DSN: {PG_DSN}")
    conn = psycopg2.connect(PG_DSN)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL)
        print("Schema initialized / ensured OK.")
    finally:
        conn.close()

if __name__ == "__main__":
    main()
