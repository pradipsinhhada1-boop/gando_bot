#!/usr/bin/env python3
"""
migrate_ledger.py

Safely migrate data/ledger.csv to normalized format:
tx_id,buyer_id,seller_id,listing_id,amount,fee,timestamp,type

Stop the bot before running.
"""

import csv
import os
import shutil
from datetime import datetime
from decimal import Decimal

DATA_DIR = "data"
LEDGER_CSV = os.path.join(DATA_DIR, "ledger.csv")


def _is_decimal_text(s: str) -> bool:
    try:
        Decimal(str(s))
        return True
    except Exception:
        return False


def read_raw_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def parse_rows_resilient(raw_rows):
    parsed = []
    if not raw_rows:
        return parsed

    header = raw_rows[0]
    data = raw_rows[1:] if len(raw_rows) > 1 else []

    header_lower = [h.strip().lower() for h in header]
    if "listing_id" in header_lower:
        # already normalized
        for row in data:
            row_padded = row + [""] * max(0, len(header_lower) - len(row))
            d = dict(zip(header_lower, row_padded))
            tx_id = d.get("tx_id", "")
            buyer_id = d.get("buyer_id", "")
            seller_id = d.get("seller_id", "")
            listing_id = d.get("listing_id", "")
            amount_raw = d.get("amount", "0")
            fee_raw = d.get("fee", "0")
            timestamp = d.get("timestamp", "")
            type_ = d.get("type", "purchase")
            try:
                amount = Decimal(amount_raw)
            except Exception:
                amount = Decimal("0")
            try:
                fee = Decimal(fee_raw)
            except Exception:
                fee = Decimal("0")
            parsed.append({
                "tx_id": tx_id,
                "buyer_id": buyer_id,
                "seller_id": seller_id,
                "listing_id": listing_id,
                "amount": amount,
                "fee": fee,
                "timestamp": timestamp,
                "type": type_ or "purchase"
            })
        return parsed

    # legacy or malformed format; try to salvage
    for raw in data:
        if not raw:
            continue
        tx_id = raw[0] if len(raw) > 0 else ""
        buyer_id = raw[1] if len(raw) > 1 else ""
        seller_id = raw[2] if len(raw) > 2 else ""
        rest = raw[3:] if len(raw) > 3 else []

        listing_id = ""
        amount = Decimal("0")
        fee = Decimal("0")
        timestamp = ""
        type_ = "purchase"

        numeric_indices = [i for i, tok in enumerate(rest) if _is_decimal_text(tok)]

        if len(numeric_indices) >= 2:
            amount_idx = numeric_indices[0]
            fee_idx = numeric_indices[1]
            if amount_idx > 0:
                listing_id = ",".join(rest[:amount_idx])
            try:
                amount = Decimal(rest[amount_idx])
            except Exception:
                amount = Decimal("0")
            try:
                fee = Decimal(rest[fee_idx])
            except Exception:
                fee = Decimal("0")
            if fee_idx + 1 < len(rest):
                timestamp = rest[fee_idx + 1]
            if fee_idx + 2 < len(rest):
                type_ = rest[fee_idx + 2]
        elif len(numeric_indices) == 1:
            amount_idx = numeric_indices[0]
            if amount_idx > 0:
                listing_id = ",".join(rest[:amount_idx])
            try:
                amount = Decimal(rest[amount_idx])
            except Exception:
                amount = Decimal("0")
            if amount_idx + 1 < len(rest) and _is_decimal_text(rest[amount_idx + 1]):
                try:
                    fee = Decimal(rest[amount_idx + 1])
                except Exception:
                    fee = Decimal("0")
                if amount_idx + 2 < len(rest):
                    timestamp = rest[amount_idx + 2]
                if amount_idx + 3 < len(rest):
                    type_ = rest[amount_idx + 3]
            else:
                if amount_idx + 1 < len(rest):
                    timestamp = rest[amount_idx + 1]
                if amount_idx + 2 < len(rest):
                    type_ = rest[amount_idx + 2]
        else:
            if rest:
                listing_id = ",".join(rest)

        parsed.append({
            "tx_id": tx_id,
            "buyer_id": buyer_id,
            "seller_id": seller_id,
            "listing_id": listing_id,
            "amount": amount,
            "fee": fee,
            "timestamp": timestamp,
            "type": type_ or "purchase"
        })
    return parsed


def migrate():
    if not os.path.exists(LEDGER_CSV):
        print("No ledger file to migrate.")
        return

    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    backup = LEDGER_CSV + f".bak.{ts}"
    shutil.copy2(LEDGER_CSV, backup)
    print(f"Backup created: {backup}")

    raw = read_raw_rows(LEDGER_CSV)
    parsed = parse_rows_resilient(raw)

    with open(LEDGER_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["tx_id", "buyer_id", "seller_id", "listing_id", "amount", "fee", "timestamp", "type"])
        for r in parsed:
            writer.writerow([
                r.get("tx_id", ""),
                r.get("buyer_id", ""),
                r.get("seller_id", ""),
                r.get("listing_id", ""),
                str(r.get("amount", Decimal("0"))),
                str(r.get("fee", Decimal("0"))),
                r.get("timestamp", ""),
                r.get("type", "purchase")
            ])

    print(f"Migration complete: {LEDGER_CSV}. Rows written: {len(parsed)}")


if __name__ == "__main__":
    migrate()
