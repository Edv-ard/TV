import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Set, Tuple

import requests
from bs4 import BeautifulSoup

# --- ԿԱՐԳԱՎՈՐՈՒՄՆԵՐ ---
TELEGRAM_CHANNEL = "TELEVIZORcha"
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = Path("state.json")
NOTIFY_IF_EMPTY = False  # True՝ եթե ուզում ես նոր հղում չլինելու դեպքում էլ գրի

# Մշտական փլեյլիստեր, որոնք կարող են թարմանալ GitHub-ում առանց Telegram-ում նոր գրառման
EXTRA_PLAYLIST_URLS = [
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/avto.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/provayder.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/vpn.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/tva5.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/tva1.m3u",
]

# Քո ուզած ալիքների բանալի բառերը (փոքրատառով)
TARGET_KEYWORDS = [
    "setanta",
    "матч! футбол",
    "матч футбол",
    "матч! премьер",
    "матч премьер",
    "match! premier",
    "матч! тв",
    "матч! hd",
    "матч! арена",
    "матч! боец",
    "матч! игра",
    "матч! страна",
    "матч! планета",
    "okko",
    "окко",
    "eurosport",
    "euro sport",
    "fast sport",
    "prima sport",
    "canal+ sport",
    "1tv sport",
    "qazsport",
    "суспільне спорт",
    "espn",
    "bein sport",
]

# Բացառվող բառեր (օրինակ՝ կինոալիքներ, որոնց անունում կա «спорт»)
EXCLUDE_KEYWORDS = [
    "mm спорт",
    "acestream",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


def load_state() -> Set[str]:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return set(data.get("seen_urls", []))
        except Exception:
            return set()
    return set()


def save_state(seen_urls: Set[str]) -> None:
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "seen_urls": sorted(seen_urls),
    }
    STATE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def fetch_playlist_urls_from_telegram(channel: str) -> List[str]:
    url = f"https://t.me/s/{channel}"
    resp = requests.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    found: List[str] = []
    url_pattern = re.compile(r"https?://[^\s<>\"']+\.(?:m3u8?|txt)", re.IGNORECASE)

    for msg in soup.select(".tgme_widget_message_text"):
        # 1) HTML <a href="..."> հղումներ
        for a in msg.find_all("a", href=True):
            href = a["href"].strip()
            if "t.me/" in href:
                continue
            if re.search(r"\.(?:m3u8?|txt)(?:\?.*)?$", href, re.IGNORECASE):
                found.append(href)

        # 2) Տեքստի մեջ դրված հղումներ
        text = msg.get_text(" ", strip=True)
        for m in url_pattern.findall(text):
            cleaned = m.rstrip(".,);]\"'")
            if "t.me/" not in cleaned:
                found.append(cleaned)

    # Պահում ենք հերթականությունը՝ հեռացնելով կրկնությունները
    return list(dict.fromkeys(found))


def parse_m3u(content: str) -> List[Tuple[str, str]]:
    """Վերադարձնում է (channel_name, stream_url) զույգերի ցանկ։"""
    channels: List[Tuple[str, str]] = []
    current_name = None

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("#EXTINF"):
            current_name = line.split(",")[-1].strip()
        elif line.startswith("#"):
            # Բաց ենք թողնում #EXTGRP, #EXTVLCOPT և այլն
            continue
        elif line.startswith(("http://", "https://")):
            if current_name:
                channels.append((current_name, line))
                current_name = None

    return channels


def is_matching_channel(name: str, stream_url: str) -> bool:
    url_lower = stream_url.lower()
    name_lower = name.lower()

    # Միայն .m3u8 (VIDAA-ի համար) և առանց Ace Stream-ի
    if ".m3u8" not in url_lower:
        return False
    if "127.0.0.1" in url_lower or "localhost" in url_lower:
        return False
    if any(bad in name_lower for bad in EXCLUDE_KEYWORDS):
        return False

    return any(kw in name_lower for kw in TARGET_KEYWORDS)


def send_telegram_message(text: str) -> None:
    resp = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    resp.raise_for_status()


def send_telegram_document(filename: str, content: str, caption: str) -> None:
    files = {"document": (filename, io.BytesIO(content.encode("utf-8")))}
    data = {"chat_id": CHAT_ID, "caption": caption[:1024], "parse_mode": "HTML"}
    resp = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
        data=data,
        files=files,
        timeout=30,
    )
    resp.raise_for_status()


def main() -> None:
    seen_urls = load_state()

    try:
        tg_playlists = fetch_playlist_urls_from_telegram(TELEGRAM_CHANNEL)
    except Exception as exc:
        print(f"Telegram fetch error: {exc}")
        tg_playlists = []

    all_playlists = list(dict.fromkeys(tg_playlists + EXTRA_PLAYLIST_URLS))
    print(f"Checking {len(all_playlists)} playlist URLs...")

    new_streams: Dict[str, Tuple[str, str]] = {}  # stream_url -> (name, source_playlist)

    for pl_url in all_playlists:
        # Եթե ալիքում ուղիղ .m3u8 է դրված (ոչ թե փլեյլիստ)
        if pl_url.lower().endswith(".m3u8"):
            if pl_url not in seen_urls:
                new_streams[pl_url] = ("Direct Stream", pl_url)
            continue

        try:
            r = requests.get(pl_url, headers=HEADERS, timeout=20)
            if r.status_code != 200 or "#EXTINF" not in r.text:
                continue
        except Exception as exc:
            print(f"Skip {pl_url}: {exc}")
            continue

        for name, stream_url in parse_m3u(r.text):
            if stream_url in seen_urls or stream_url in new_streams:
                continue
            if is_matching_channel(name, stream_url):
                new_streams[stream_url] = (name, pl_url)

    if not new_streams:
        print("No new matching streams found.")
        if NOTIFY_IF_EMPTY:
            send_telegram_message(
                f"📺 <b>@{TELEGRAM_CHANNEL}</b> — այսօր նոր սպորտային .m3u8 հղումներ չկան։"
            )
        return

    # Պատրաստում ենք մաքուր .m3u ֆայլ՝ պատրաստ VLC-ով ստուգելու համար
    m3u_lines = ["#EXTM3U"]
    summary_names: List[str] = []

    for stream_url, (name, _) in new_streams.items():
        clean_name = name.replace("\n", " ").strip()
        m3u_lines.append(f'#EXTINF:-1 group-title="Սպորտ",{clean_name}')
        m3u_lines.append(stream_url)
        summary_names.append(f"• {clean_name}")
        seen_urls.add(stream_url)

    m3u_content = "\n".join(m3u_lines) + "\n"
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"new_sports_{today_str}.m3u"

    preview_list = "\n".join(summary_names[:20])
    extra_note = (
        f"\n… և ևս {len(summary_names) - 20} ալիք (տես կից ֆայլը)"
        if len(summary_names) > 20
        else ""
    )
    caption = (
        f"⚽ <b>Գտնվել է {len(new_streams)} նոր սպորտային հղում</b> (@{TELEGRAM_CHANNEL})\n\n"
        f"{preview_list}{extra_note}"
    )

    send_telegram_document(filename, m3u_content, caption)
    save_state(seen_urls)
    print(f"Sent {len(new_streams)} new streams and updated state.")


if __name__ == "__main__":
    main()
