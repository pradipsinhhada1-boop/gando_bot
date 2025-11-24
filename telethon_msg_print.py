from telethon import TelegramClient
import os
import asyncio

API_ID = int(os.environ.get("API_ID", "27708647"))
API_HASH = os.environ.get("API_HASH", "6b6ffb12d92f47d94a0a95ab7ac31824")
SESSION = "meta_test"
CHAT = "@Gdid_hdj_bot"
MESSAGE_ID = 19388   # change to the message you want to inspect

async def main():
    client = TelegramClient(SESSION, API_ID, API_HASH)
    await client.start()

    msg = await client.get_messages(CHAT, ids=MESSAGE_ID)

    print("\n=== RAW MESSAGE OBJECT ===")
    print(msg.stringify())

    print("\n=== MEDIA ATTRIBUTES ===")
    if msg.media:
        print(msg.media.stringify())
    else:
        print("No media")

    print("\n=== VIDEO FIELDS (if present) ===")
    v = getattr(msg, "video", None)
    if v:
        print(v.stringify())
    else:
        print("No direct video attribute")

    await client.disconnect()

asyncio.run(main())
