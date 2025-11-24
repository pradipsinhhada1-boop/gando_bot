# promote_bot_admin.py
import os, sys, asyncio
import urllib.parse
import socks
from telethon import TelegramClient, errors, functions, types

API_ID = int(os.environ.get("API_ID", "30793128"))
API_HASH = os.environ.get("API_HASH", "7732257cf69e043987a78e826962d3b4")
SESSION_NAME = os.environ.get("SESSION_NAME", "telethon_tor_session")
TOR_SOCKS = os.environ.get("TOR_SOCKS", "socks5://127.0.0.1:9150")

BOT_USERNAME = "FileVidSupplierBot"   # without @
CHANNEL_ID = -1003451234970

def parse_socks_url(s: str):
    if not s:
        raise ValueError("Empty socks url")
    if not s.startswith("socks"):
        if "://" not in s:
            s = "socks5://" + s
        else:
            s = "socks5://" + s.split("://", 1)[1]
    parsed = urllib.parse.urlparse(s)
    return parsed.hostname or "127.0.0.1", parsed.port or 9050

async def main():
    host, port = parse_socks_url(TOR_SOCKS)
    proxy_tuple = (socks.SOCKS5, host, port, True, None, None)

    client = TelegramClient(SESSION_NAME, API_ID, API_HASH, proxy=proxy_tuple)
    await client.connect()

    try:
        if not await client.is_user_authorized():
            print("Session not authorized: run your login flow first.")
            return 1

        # resolve entities
        try:
            bot_ent = await client.get_entity("@" + BOT_USERNAME)
        except Exception as e:
            print("Could not resolve bot:", e); return 2

        try:
            ch_ent = await client.get_entity(CHANNEL_ID)
        except Exception as e:
            print("Could not resolve channel:", e); return 3

        print(f"Attempting to promote @{BOT_USERNAME} ({getattr(bot_ent,'id',None)}) in channel {CHANNEL_ID}...")

        # build desired admin rights
        rights = types.ChatAdminRights(
            change_info=True,
            post_messages=True,
            edit_messages=True,
            delete_messages=True,
            ban_users=True,
            invite_users=True,
            pin_messages=True,
            add_admins=False  # careful: add_admins allows granting admin rights to others
        )

        try:
            res = await client(functions.channels.EditAdminRequest(
                channel=ch_ent,
                user_id=bot_ent,
                admin_rights=rights,
                rank="bot"
            ))
            print("EditAdminRequest result:", type(res), res)
            print("Bot should now be admin (if no exception was raised).")
        except errors.ChatAdminRequiredError:
            print("ERROR: Your account is not allowed to add/promote admins in this channel.")
        except errors.UserPrivacyRestrictedError:
            print("ERROR: Bot's privacy settings may prevent promotion.")
        except errors.UserAlreadyParticipantError:
            print("INFO: Bot is already present (but may not be admin).")
        except errors.FloodWaitError as f:
            print("FLOOD WAIT:", f.seconds)
        except Exception as e:
            print("Invite/promote failed:", repr(e))

    finally:
        await client.disconnect()
    return 0

if __name__ == "__main__":
    code = asyncio.run(main())
    sys.exit(code)
