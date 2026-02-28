#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "telethon>=1.36",
#   "qrcode>=7.4",
# ]
# ///

import argparse
import asyncio
import getpass
import json
import os
import sys

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.tl.types import PeerChannel


def extract_channels(data):
    seen = set()
    result = []

    for section in ("chats", "left_chats"):
        container = data.get(section, {})
        items = container.get("list", [])
        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue

            channel_id = item.get("id")
            channel_name = item.get("name", "")
            if not isinstance(channel_id, int):
                continue

            if channel_id in seen:
                continue

            seen.add(channel_id)
            result.append({"id": channel_id, "name": channel_name})

    return result


async def resolve_usernames(channels, api_id, api_hash, session):
    resolved = []
    seen_usernames = set()
    unresolved = []

    client = TelegramClient(session, api_id, api_hash)
    await client.connect()
    try:
        await ensure_qr_login(client)

        dialogs_map = {}
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            username = getattr(entity, "username", None)
            entity_id = getattr(entity, "id", None)
            if isinstance(entity_id, int) and username:
                dialogs_map[entity_id] = username

        for channel in channels:
            channel_id = channel["id"]
            username = dialogs_map.get(channel_id)

            if not username:
                try:
                    entity = await client.get_entity(PeerChannel(channel_id))
                    username = getattr(entity, "username", None)
                except Exception:  # noqa: BLE001
                    username = None

            if username and username not in seen_usernames:
                seen_usernames.add(username)
                resolved.append({"username": username, "name": channel.get("name", "")})
            elif not username:
                unresolved.append(channel_id)
    finally:
        await client.disconnect()

    return resolved, unresolved


def _print_qr(url):
    try:
        import qrcode

        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception:  # noqa: BLE001
        print(url)


async def ensure_qr_login(client):
    if await client.is_user_authorized():
        return

    print("Telegram login required. Scan QR in Telegram app:")
    print("Settings -> Devices -> Link Desktop Device")

    for attempt in range(1, 6):
        qr_login = await client.qr_login()
        _print_qr(qr_login.url)
        print(f"Waiting for scan/confirmation (attempt {attempt}/5)...")

        try:
            await qr_login.wait(timeout=120)
            print("Login successful.")
            return
        except SessionPasswordNeededError:
            password = getpass.getpass("2FA password: ")
            await client.sign_in(password=password)
            print("Login successful.")
            return
        except (TimeoutError, asyncio.TimeoutError):
            print("QR expired, generating a new one...")

    raise RuntimeError("QR login timed out after multiple attempts")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Print Telegram channel usernames from an exported JSON file."
    )
    parser.add_argument("json_path", help="Path to Telegram export JSON file")
    parser.add_argument(
        "--api-id",
        type=int,
        default=int(os.getenv("TELEGRAM_API_ID", "0")),
        help="Telegram API ID (or TELEGRAM_API_ID env var)",
    )
    parser.add_argument(
        "--api-hash",
        default=os.getenv("TELEGRAM_API_HASH", ""),
        help="Telegram API hash (or TELEGRAM_API_HASH env var)",
    )
    parser.add_argument(
        "--session",
        default=os.getenv("TELEGRAM_SESSION", "channel_links"),
        help="Telethon session name/path",
    )
    return parser.parse_args()


async def amain():
    args = parse_args()

    if not args.api_id or not args.api_hash:
        print(
            "Missing Telegram API credentials. Provide --api-id/--api-hash or set "
            "TELEGRAM_API_ID and TELEGRAM_API_HASH.",
            file=sys.stderr,
        )
        return 1

    try:
        with open(args.json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        print(f"File not found: {args.json_path}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as err:
        print(f"Invalid JSON: {err}", file=sys.stderr)
        return 1

    channels = extract_channels(data)
    resolved, unresolved = await resolve_usernames(
        channels,
        args.api_id,
        args.api_hash,
        args.session,
    )

    for item in resolved:
        print(f"{item['username']} - {item['name']}")

    if unresolved:
        print(
            f"Warning: could not resolve username for {len(unresolved)} channel id(s).",
            file=sys.stderr,
        )

    return 0


def main():
    try:
        return asyncio.run(amain())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
