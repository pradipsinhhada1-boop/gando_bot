# telethon_tor_listen_777000_fixed.py
import os
import sys
import asyncio
import re
import time
import urllib.parse

import aiohttp
from aiohttp_socks import ProxyConnector
import socks  # PySocks
from telethon import TelegramClient, errors, events, types

# ---------------- CONFIG ----------------
API_ID = int("30793128")
API_HASH = "7732257cf69e043987a78e826962d3b4"
TOR_SOCKS_ENV = "socks5://127.0.0.1:9150"
SESSION_NAME = "telethon_tor_session"
PHONE = "+918985387018"
FORCE_RELOGIN = False

# what we want to catch
SERVICE_NUMERIC_ID = 777000         # numeric id to match
SERVICE_USERNAME = "777000"         # sometimes appears as username
LOGFILE = "latest_777000_codes.log"
CODE_RE = re.compile(r"\b(\d{4,8})\b")  # digits 4-8

# tor candidates
CANDIDATES = [
    TOR_SOCKS_ENV,
    "socks5://127.0.0.1:9150",
    "socks5://127.0.0.1:9050",
    "127.0.0.1:9150",
    "127.0.0.1:9050",
]

# ---------------- helpers ----------------
async def probe_proxy(proxy_url: str, timeout: float = 5.0) -> bool:
    if not proxy_url:
        return False
    if not proxy_url.startswith("socks"):
        if "://" not in proxy_url:
            proxy_url = "socks5://" + proxy_url
        else:
            proxy_url = "socks5://" + proxy_url.split("://", 1)[1]
    try:
        connector = ProxyConnector.from_url(proxy_url)
        async with aiohttp.ClientSession(connector=connector) as sess:
            async with sess.get("https://api.ipify.org?format=json", timeout=timeout) as resp:
                txt = await resp.text()
                if re.search(r"\d+\.\d+\.\d+\.\d+", txt):
                    print("[DBG] probe ok ->", txt.strip())
                    return True
                return False
    except Exception as e:
        print("[DBG] probe failed for", proxy_url, ":", repr(e))
        return False

async def choose_tor_socks() -> str | None:
    for cand in CANDIDATES:
        if not cand:
            continue
        ok = await probe_proxy(cand)
        if ok:
            if not cand.startswith("socks"):
                if "://" not in cand:
                    cand = "socks5://" + cand
                else:
                    cand = "socks5://" + cand.split("://", 1)[1]
            print(f"[INFO] Using Tor SOCKS: {cand}")
            return cand
    print("[FATAL] No working Tor SOCKS proxy found. Aborting.")
    return None

def parse_socks_url(s: str):
    if not s:
        raise ValueError("Empty socks url")
    if not s.startswith("socks"):
        if "://" not in s:
            s = "socks5://" + s
        else:
            s = "socks5://" + s.split("://", 1)[1]
    parsed = urllib.parse.urlparse(s)
    if parsed.scheme.startswith("socks"):
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 9050
        return host, port
    raise ValueError("Not a socks URL: " + s)

def append_code_to_log(code: str, text: str, sender: str):
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    line = f"{ts}\tfrom={sender}\tcode={code}\tfull_msg={text!r}\n"
    with open(LOGFILE, "a", encoding="utf-8") as f:
        f.write(line)

def print_logged_in_info(me, session_name):
    uid = getattr(me, "id", None)
    uname = getattr(me, "username", None)
    phone = getattr(me, "phone", None)
    session_file = session_name + ".session"
    print("\n=== AUTH OK ===")
    print("Session file:", os.path.abspath(session_file))
    print(f"Logged in as: id={uid} username={uname} phone={phone}")
    print("Keep the .session file safe. This process will now listen for service messages.")
    print("================\n")

# robust extractor for sender id / username from event
def extract_sender_identity(event) -> tuple:
    """
    Return (numeric_id_or_None, username_or_None, human_sender_name)
    Examines: event.message.sender_id, event.message.from_id (UserId/PeerUser),
    event.message.peer_id (for channels), and forwarded_from info.
    """
    msg = getattr(event, "message", None)
    if not msg:
        return (None, None, "unknown")

    # try sender_id (common)
    sid = getattr(msg, "sender_id", None)
    if sid:
        # numeric id present
        uname = None
        # if from_id is a PeerUser or similar with user_id and username available:
        from_id = getattr(msg, "from_id", None)
        if isinstance(from_id, types.PeerUser):
            uname = None
        # Try to get username from .sender - not always populated
        sender = getattr(event, "sender", None)
        if sender:
            uname = getattr(sender, "username", None)
            human = getattr(sender, "username", None) or getattr(sender, "first_name", None) or str(sid)
        else:
            human = str(sid)
        return (sid, uname, human)

    # if no sender_id try peer_id (e.g., channel posts)
    peer = getattr(msg, "peer_id", None)
    if isinstance(peer, types.PeerChannel) or isinstance(peer, types.PeerChat) or isinstance(peer, types.PeerUser):
        uid = getattr(peer, "user_id", None)
        if uid:
            return (uid, None, str(uid))

    # forwarded messages: check forwarded sender
    fwd = getattr(msg, "fwd_from", None)
    if fwd:
        # fwd_from.from_id (PeerUser) or fwd_from.channel_id etc
        from_id = getattr(fwd, "from_id", None)
        if hasattr(from_id, "user_id"):
            return (from_id.user_id, None, f"fwd:{from_id.user_id}")

    return (None, None, "unknown")

# ---------------- main flow ----------------
async def main():
    proxy_url = await choose_tor_socks()
    if not proxy_url:
        raise SystemExit(1)

    host, port = parse_socks_url(proxy_url)
    proxy_tuple = (socks.SOCKS5, host, port, True, None, None)

    print(f"[INFO] Creating TelegramClient session='{SESSION_NAME}' using proxy {host}:{port}")
    client = TelegramClient(SESSION_NAME, API_ID, API_HASH, proxy=proxy_tuple)

    try:
        await client.connect()
    except Exception as e:
        print("[FATAL] Telethon failed to connect via proxy:", repr(e))
        try:
            await client.disconnect()
        except Exception:
            pass
        raise SystemExit(2)

    try:
        authorized = await client.is_user_authorized()
        if not authorized or FORCE_RELOGIN:
            phone = PHONE.strip()
            if not phone.startswith("+"):
                print("[WARN] PHONE not in + format")
            print("[INFO] Requesting code for phone:", phone)
            try:
                sent = await client.send_code_request(phone)
            except errors.PhoneNumberInvalidError:
                print("[FATAL] PhoneNumberInvalidError")
                await client.disconnect()
                raise SystemExit(3)
            except Exception as e:
                print("[FATAL] send_code_request failed:", repr(e))
                await client.disconnect()
                raise SystemExit(4)

            phone_code_hash = getattr(sent, "phone_code_hash", None)
            code = input("Enter the code you received: ").strip()
            try:
                try:
                    await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
                except TypeError:
                    await client.sign_in(phone, code)
            except errors.SessionPasswordNeededError:
                pw = input("Two-step password enabled. Enter your password: ")
                await client.sign_in(password=pw)
            except Exception as e:
                print("[FATAL] sign_in failed:", repr(e))
                await client.disconnect()
                raise SystemExit(5)

        me = await client.get_me()
        print_logged_in_info(me, SESSION_NAME)

        # ---------------- listen globally ----------------
        @client.on(events.NewMessage(incoming=True))
        async def global_handler(event):
            try:
                msg_text = (event.message.message or "") if event.message else ""
            except Exception:
                msg_text = ""

            # try multiple ways to detect sender identity
            sid, uname, human = extract_sender_identity(event)

            # some messages may include a username in .sender.username; fallback:
            uname = uname or getattr(getattr(event, "sender", None), "username", None)

            # check if numeric id matches or username matches
            matched = False
            if sid == SERVICE_NUMERIC_ID:
                matched = True
                sender_label = f"id:{sid}"
            elif uname == SERVICE_USERNAME:
                matched = True
                sender_label = f"@{uname}"
            else:
                # sometimes peer/channel id is a negative channel id - check fwd info text
                # also check if the visible 'via_bot' or text contains 'Telegram' etc (less reliable)
                sender_label = human

            if not matched:
                return  # ignore other messages

            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
            print(f"[{ts}] Captured message from {sender_label}: {msg_text!r}")

            m = CODE_RE.search(msg_text)
            if m:
                code = m.group(1)
                print(f"[{ts}] Detected code: {code}")
                append_code_to_log(code, msg_text, sender_label)
            else:
                append_code_to_log("", msg_text, sender_label)

        print("[INFO] Listening globally for messages — press Ctrl+C to stop.")
        await client.run_until_disconnected()

    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

if __name__ == "__main__":
    asyncio.run(main())
