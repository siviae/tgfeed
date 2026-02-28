#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "beautifulsoup4>=4.11",
#   "fastapi>=0.115",
#   "requests>=2.31",
#   "uvicorn>=0.30",
# ]
# ///

import argparse
import asyncio
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html import escape

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse, Response
import uvicorn

TELEGRAM_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_13_6) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/77.0.3865.90 Safari/537.36 TelegramBot (like TwitterBot)"
)
ATOM_NS = "http://www.w3.org/2005/Atom"
IMAGE_LINK_RE = re.compile(r"\.(jpg|jpeg|png|gif|webp)(?:$|[?#])", re.IGNORECASE)
VIDEO_LINK_RE = re.compile(r"\.mp4(?:$|[?#])", re.IGNORECASE)


class TelegramAtomFeedAPI:
    def __init__(self):
        self.headers = {"user-agent": TELEGRAM_USER_AGENT}

    @staticmethod
    def _dedupe(urls):
        return list(dict.fromkeys([u for u in urls if u]))

    @staticmethod
    def _extract_image_urls(message):
        image_urls = []
        for media in message.select(".tgme_widget_message_photo_wrap"):
            style = media.get("style", "")
            match = re.search(r"background-image:url\('([^']+)'\)", style)
            if match:
                image_urls.append(match.group(1))
        return TelegramAtomFeedAPI._dedupe(image_urls)

    @staticmethod
    def _extract_video_urls(message):
        video_urls = []
        for video in message.select("video"):
            src = video.get("src")
            if src:
                video_urls.append(src)
        return TelegramAtomFeedAPI._dedupe(video_urls)

    @staticmethod
    def _parse_datetime(datetime_str):
        if not datetime_str:
            return datetime.now(timezone.utc)
        try:
            return datetime.fromisoformat(datetime_str.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(timezone.utc)

    @staticmethod
    def _extract_message_html(message):
        text_node = message.select_one(".tgme_widget_message_text")
        return text_node.decode_contents() if text_node else ""

    @staticmethod
    def _extract_title(message, post_id):
        text_node = message.select_one(".tgme_widget_message_text")
        if not text_node:
            return f"Post {post_id}"
        title = text_node.get_text(" ", strip=True)
        if not title:
            return f"Post {post_id}"
        return title[:80]

    @staticmethod
    def _is_image_url(url):
        return bool(url and IMAGE_LINK_RE.search(url))

    @staticmethod
    def _is_video_url(url):
        return bool(url and VIDEO_LINK_RE.search(url))

    @staticmethod
    def _render_media_links_in_html(html_fragment):
        if not html_fragment:
            return html_fragment

        fragment = BeautifulSoup(html_fragment, "html.parser")
        for link in fragment.find_all("a", href=True):
            href = link.get("href", "")
            if TelegramAtomFeedAPI._is_image_url(href):
                img_tag = fragment.new_tag("img", src=href, alt="Image")
                link.replace_with(img_tag)
            elif TelegramAtomFeedAPI._is_video_url(href):
                video_tag = fragment.new_tag("video", src=href)
                video_tag["controls"] = ""
                video_tag.string = "Your browser does not support the video tag."
                link.replace_with(video_tag)

        return str(fragment)

    @staticmethod
    def _entry_content(base_html, image_urls, video_urls):
        parts = []
        base_html = (base_html or "").strip()
        if base_html:
            parts.append(TelegramAtomFeedAPI._render_media_links_in_html(base_html))

        if image_urls:
            images_html = "".join(
                f'<p><img src="{escape(url)}" alt="Image"/></p>'
                for url in image_urls
            )
            parts.append(f"<div>{images_html}</div>")

        if video_urls:
            videos_html = "".join(
                f'<p><video src="{escape(url)}" controls>Your browser does not support the video tag.</video></p>'
                for url in video_urls
            )
            parts.append(f"<div>{videos_html}</div>")

        if not parts:
            return "<p>Unsupported message content.</p>"
        return "<br/><br/>".join(parts)

    def scrape_channel(self, channel_id):
        channel_url = f"https://t.me/s/{channel_id}"
        response = requests.get(channel_url, headers=self.headers, timeout=30)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        title_node = soup.select_one(".tgme_channel_info_header_title")
        channel_title = title_node.get_text(strip=True) if title_node else channel_id

        posts = []
        for message in soup.select(".tgme_widget_message"):
            data_post = message.get("data-post", "")
            if "/" not in data_post:
                continue

            post_id = data_post.split("/")[-1]
            post_url = f"https://t.me/{channel_id}/{post_id}"

            time_node = message.select_one(".tgme_widget_message_date time")
            datetime_str = time_node.get("datetime", "") if time_node else ""
            updated = self._parse_datetime(datetime_str)

            content_html = self._extract_message_html(message)
            image_urls = self._extract_image_urls(message)
            video_urls = self._extract_video_urls(message)

            posts.append(
                {
                    "id": post_id,
                    "url": post_url,
                    "title": self._extract_title(message, post_id),
                    "updated": updated,
                    "content": self._entry_content(content_html, image_urls, video_urls)
                    + f'<br/><br/><p><a href="{escape(post_url)}">Original post</a></p>',
                }
            )

        return {
            "id": channel_id,
            "title": channel_title,
            "url": channel_url,
            "posts": posts,
        }

    def build_atom_feed(self, channel_id):
        channel = self.scrape_channel(channel_id)

        ET.register_namespace("", ATOM_NS)
        feed = ET.Element(f"{{{ATOM_NS}}}feed")
        ET.SubElement(feed, f"{{{ATOM_NS}}}title").text = channel["title"]
        ET.SubElement(feed, f"{{{ATOM_NS}}}id").text = channel["url"]
        ET.SubElement(
            feed,
            f"{{{ATOM_NS}}}link",
            {"href": channel["url"], "rel": "alternate"},
        )

        latest = datetime.now(timezone.utc)
        if channel["posts"]:
            latest = max(post["updated"] for post in channel["posts"])
        ET.SubElement(feed, f"{{{ATOM_NS}}}updated").text = latest.isoformat()

        for post in channel["posts"]:
            entry = ET.SubElement(feed, f"{{{ATOM_NS}}}entry")
            ET.SubElement(entry, f"{{{ATOM_NS}}}id").text = post["url"]
            ET.SubElement(entry, f"{{{ATOM_NS}}}title").text = post["title"]
            ET.SubElement(entry, f"{{{ATOM_NS}}}link", {"href": post["url"]})
            ET.SubElement(entry, f"{{{ATOM_NS}}}updated").text = post["updated"].isoformat()
            ET.SubElement(entry, f"{{{ATOM_NS}}}published").text = post["updated"].isoformat()
            author = ET.SubElement(entry, f"{{{ATOM_NS}}}author")
            ET.SubElement(author, f"{{{ATOM_NS}}}name").text = channel["id"]
            ET.SubElement(entry, f"{{{ATOM_NS}}}content", {"type": "html"}).text = post["content"]

        return ET.tostring(feed, encoding="utf-8", xml_declaration=True)


api = TelegramAtomFeedAPI()
app = FastAPI()


@app.get("/telegram/channel/{channel_id}")
async def get_channel_feed(channel_id: str, format: str = Query(default="atom")):
    channel_id = channel_id.strip("@ ")
    if not channel_id:
        return JSONResponse(status_code=400, content={"error": "channel_id is required"})

    if format.lower() != "atom":
        return JSONResponse(status_code=400, content={"error": "only format=atom is supported"})

    try:
        payload = await asyncio.to_thread(api.build_atom_feed, channel_id)
    except requests.exceptions.RequestException as err:
        return JSONResponse(status_code=502, content={"error": str(err)})
    except Exception as err:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"error": str(err)})

    return Response(
        content=payload,
        media_type="application/atom+xml; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


def run_api_server(host, port, workers):
    print(f"[TG Feed API] Listening on http://{host}:{port}")
    if workers and workers > 1:
        module_name = Path(__file__).stem
        uvicorn.run(
            f"{module_name}:app",
            host=host,
            port=port,
            workers=workers,
            log_level="info",
        )
    else:
        uvicorn.run(app, host=host, port=port, workers=1, log_level="info")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    run_api_server(args.host, args.port, args.workers)
