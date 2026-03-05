#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

import argparse
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse
import xml.etree.ElementTree as ET


def parse_channels_file(path):
    channels = []

    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            if " - " in line:
                username, name = line.split(" - ", 1)
            else:
                username, name = line, line

            username = username.strip().lstrip("@")
            name = name.strip()

            if not username:
                continue

            channels.append({"username": username, "name": name or username})

    return channels


def parse_feed_urls_file(path):
    urls = []

    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            urls.append(line)

    return urls


def normalize_base_url(api_base):
    parsed = urlparse(api_base)
    if not parsed.scheme:
        api_base = f"http://{api_base}"

    return api_base.rstrip("/")


def build_opml(channels, api_base, title, extra_feed_urls=None):
    if extra_feed_urls is None:
        extra_feed_urls = []

    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")

    opml = ET.Element("opml", version="2.0")
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = title
    ET.SubElement(head, "dateCreated").text = now

    body = ET.SubElement(opml, "body")

    for channel in channels:
        username = channel["username"]
        name = channel["name"]

        xml_url = f"{api_base}/telegram/channel/{quote(username, safe='')}?format=atom"
        html_url = f"https://t.me/{quote(username, safe='')}"

        ET.SubElement(
            body,
            "outline",
            {
                "text": name,
                "title": name,
                "type": "atom",
                "xmlUrl": xml_url,
                "htmlUrl": html_url,
            },
        )

    for feed_url in extra_feed_urls:
        ET.SubElement(
            body,
            "outline",
            {
                "text": feed_url,
                "title": feed_url,
                "type": "rss",
                "xmlUrl": feed_url,
                "htmlUrl": feed_url,
            },
        )

    ET.indent(opml, space="  ")
    return ET.tostring(opml, encoding="utf-8", xml_declaration=True)


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Generate OPML from a channels list file formatted as "
            "'username - channel name' per line."
        )
    )
    parser.add_argument("channels_file", help="Path to channels text file")
    parser.add_argument(
        "api_base",
        help="Telegram feed API base, e.g. 0.0.0.0:8080 or http://127.0.0.1:8080",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="channels.opml",
        help="Output OPML file path (default: channels.opml)",
    )
    parser.add_argument(
        "--title",
        default="Telegram Channel Feeds",
        help="OPML title (default: Telegram Channel Feeds)",
    )
    parser.add_argument(
        "--additional-feeds-file",
        help=(
            "Optional path to a text file with one existing RSS/Atom feed URL "
            "per line. These feeds are appended to the OPML output."
        ),
    )
    return parser.parse_args()


def main():
    args = parse_args()
    channels = parse_channels_file(args.channels_file)
    extra_feed_urls = (
        parse_feed_urls_file(args.additional_feeds_file)
        if args.additional_feeds_file
        else []
    )
    api_base = normalize_base_url(args.api_base)
    opml_bytes = build_opml(channels, api_base, args.title, extra_feed_urls)

    output_path = Path(args.output)
    output_path.write_bytes(opml_bytes)

    print(f"Wrote {len(channels) + len(extra_feed_urls)} feed(s) to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
