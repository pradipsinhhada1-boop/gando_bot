# migrate_listings.py
import csv
import os
import shutil

LISTINGS_CSV = os.path.join("data", "listings.csv")
TMP_CSV = LISTINGS_CSV + ".tmp"

# Desired columns (order matters for readability)
NEW_HEADER = [
    "listing_id",
    "seller_id",
    "title",
    "price",
    "file_id",
    "file_type",
    "file_text",
    "from_chat_id",
    "message_id",
    "created_at",
]

def migrate():
    if not os.path.exists(LISTINGS_CSV):
        print(f"Listings file not found: {LISTINGS_CSV}")
        return

    with open(LISTINGS_CSV, newline="", encoding="utf-8") as fin:
        reader = csv.DictReader(fin)
        old_header = reader.fieldnames or []
        rows = list(reader)

    # If file already has file_text/from_chat_id/message_id, just ensure header includes them
    existing_fields = set(old_header)
    already_migrated = {"file_text", "from_chat_id", "message_id"}.issubset(existing_fields)
    if already_migrated:
        print("Listings already contain file_text/from_chat_id/message_id columns. No migration needed.")
        return

    # Normalize and create new rows
    new_rows = []
    for r in rows:
        # ensure we have keys for new columns
        nr = {k: (r.get(k, "") if k in r else "") for k in NEW_HEADER}

        # Best-effort: when file_type == 'text' and there's no file_text,
        # copy the title into file_text so deliver can send it.
        ftype = (r.get("file_type") or "").lower()
        file_text = (r.get("file_text") or "").strip()
        if ftype == "text" and not file_text:
            # copy from title (common-case where user used title as text)
            nr["file_text"] = r.get("title", "")
            # optionally you might want to keep title short; we keep both for safety
        new_rows.append(nr)

    # Write to tmp file
    with open(TMP_CSV, "w", newline="", encoding="utf-8") as fout:
        writer = csv.DictWriter(fout, fieldnames=NEW_HEADER)
        writer.writeheader()
        for nr in new_rows:
            writer.writerow(nr)

    # Backup original and replace
    backup = LISTINGS_CSV + ".bak"
    shutil.move(LISTINGS_CSV, backup)
    shutil.move(TMP_CSV, LISTINGS_CSV)
    print(f"Migration complete. Original backed up as {backup}.")

if __name__ == "__main__":
    migrate()
