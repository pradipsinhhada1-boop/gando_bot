"""
payments.py
Money operations and ledger helpers.
"""
# payments.py
from decimal import Decimal, ROUND_DOWN
from datetime import datetime
import time, traceback

from storage import (
    read_users,
    write_users,
    append_ledger,
    read_ledger,
    get_user_record,
    assign_appid2_for_user,
    get_user_by_appid,
    get_appid_for_telegram_id,  # used by has_purchased and below
)

COMMISSION_RATE = Decimal("0.01")  # 1%
DECIMALS = Decimal("0.01")


async def transfer_coins(buyer_identifier, seller_identifier, amount):
    """
    buyer_identifier/seller_identifier can be telegram id (int/str) or appid (U.., B.., S..)
    Returns (success: bool, message: str, fee: Decimal)
    """
    t0 = time.monotonic()

    # 1) resolve user records
    try:
        b = await get_user_record(buyer_identifier)

        s = await get_user_record(seller_identifier)
    except Exception as e:
        return False, "Internal error resolving users", Decimal("0")

    if not b:
        return False, "Buyer not registered", Decimal("0")
    if not s:
        return False, "Seller not registered", Decimal("0")

    # 2) validate funds
    try:
        amount = Decimal(amount)
    except Exception as e:
        return False, "Invalid amount", Decimal("0")

    if b["coins"] < amount:
        return False, "Insufficient balance", Decimal("0")

    fee = (amount * COMMISSION_RATE).quantize(DECIMALS, rounding=ROUND_DOWN)
    seller_gets = (amount - fee).quantize(DECIMALS, rounding=ROUND_DOWN)

    # 3) apply balances (read->modify->write)
    try:
        users = await read_users()
    except Exception as e:
        return False, "Internal read error", Decimal("0")

    try:
        # mutate in-memory list
        for i, u in enumerate(users):
            if u["user_id"] == b["user_id"]:
                users[i]["coins"] = (u["coins"] - amount).quantize(DECIMALS, rounding=ROUND_DOWN)
                users[i]["total_spent"] = (u["total_spent"] + amount).quantize(DECIMALS, rounding=ROUND_DOWN)
            if u["user_id"] == s["user_id"]:
                users[i]["coins"] = (u["coins"] + seller_gets).quantize(DECIMALS, rounding=ROUND_DOWN)
                users[i]["total_earned"] = (u["total_earned"] + seller_gets).quantize(DECIMALS, rounding=ROUND_DOWN)            
        await write_users(users)

    except Exception as e:
        print("[transfer_coins] write_users FAILED:", repr(e))
        traceback.print_exc()
        # while debugging you can expose the error:
        return False, f"Internal write error: {e}", Decimal("0")
        # later you can go back to:
        # return False, "Internal write error", Decimal("0")

    # 4) ensure appid_2s (best-effort, non-fatal)
    try:
        if not (b.get("appid_2")):
            await assign_appid2_for_user(b["user_id"], kind="buyer")
        if not (s.get("appid_2")):
            await assign_appid2_for_user(s["user_id"], kind="seller")

        # After possible assignment, fetch resulting appids for logs (non-fatal)
        try:
            buyer_appid = await get_appid_for_telegram_id(b["user_id"])
            seller_appid = await get_appid_for_telegram_id(s["user_id"])
        except Exception:
            pass
    except Exception as e:
        print("[transfer] assign_appid2_for_user FAILED: %s", e)
        # non-fatal for the payment result
    return True, f"Transferred {amount} coins (fee {fee})", fee

async def has_purchased(buyer_identifier, listing_id):
    t0 = time.monotonic()
    try:
        if str(buyer_identifier).isdigit():
            buyer_appid = await get_appid_for_telegram_id(buyer_identifier)
        else:
            buyer_appid = str(buyer_identifier)

        ledger = await read_ledger()
        for r in ledger:
            if (
                r.get("buyer_id") == str(buyer_appid)
                and r.get("listing_id") == str(listing_id)
                and r.get("type") in ("purchase", "deliver_no_charge")
            ):
                return True
        return False
    finally:
        print("[has_purchased] elapsed=%.1fms", (time.monotonic() - t0) * 1000)

async def record_purchase(buyer_id, seller_id, listing_id, amount, fee, charged=True):
    """
    Record a ledger row. Normalize buyer_id and seller_id to their appids
    (prefer appid_2; fall back to appid_1). This ensures ledger rows hold
    appids like BAA0001 / SAA0001 as in your CSV format.
    """
    # resolve buyer -> appid
    if str(buyer_id).isdigit():
        buyer_appid = await get_appid_for_telegram_id(buyer_id)
    else:
        buyer_appid = str(buyer_id)

    # resolve seller -> appid
    if str(seller_id).isdigit():
        seller_appid = await get_appid_for_telegram_id(seller_id)
    else:
        seller_appid = str(seller_id)

    # If either resolution failed, store whatever we have (avoid crashing)
    buyer_val = buyer_appid or str(buyer_id)
    seller_val = seller_appid or str(seller_id)

    type_ = "purchase" if charged else "deliver_no_charge"
    return await append_ledger(buyer_val, seller_val, listing_id, amount, fee, type_=type_)
