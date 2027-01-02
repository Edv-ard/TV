import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

# --- ԿԱՐԳԱՎՈՐՈՒՄՆԵՐ ---
TELEGRAM_CHANNEL = "TELEVIZORcha"
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

STATE_FILE = Path("state.json")
NOTIFY_IF_EMPTY = False  # True՝ եթե ուզում ես նոր հղում չլինելու դեպքում էլ գրի

HEAD_CHECK_BYTES = 16 * 1024       # Առաջին 16 ԿԲ-ը՝ #EXTM3U ստուգելու համար
MAX_PLAYLIST_BYTES = 10 * 1024 * 1024  # Առավելագույնը 10 ՄԲ մեկ փլեյլիստի համար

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

# Բացառվող բառեր
EXCLUDE_KEYWORDS = [
    "mm спорт",
    "acestream",
]

# Դոմեններ, որոնցով իմաստ չունի մտնել փլեյլիստ փնտրելու
IGNORED_DOMAINS = {
    "t.me",
    "telegram.me",
    "telegram.dog",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "vk.com",
    "ok.ru",
    "instagram.com",
    "www.instagram.com",
    "facebook.com",
    "www.facebook.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "play.google.com",
    "apps.apple.com",
    "donationalerts.com",
    "boosty.to",
}

IGNORED_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico",
    ".mp4", ".mkv", ".avi", ".mov", ".mp3", ".ogg",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".apk", ".exe", ".pdf",
)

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


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip(".,);]\"'>")

    # github.com/user/repo/blob/branch/file -> raw.githubusercontent.com/user/repo/branch/file
    m_gh = re.match(
        r"^https?://github\.com/([^/]+/[^/]+)/blob/(.+)$", url, re.IGNORECASE
    )
    if m_gh:
        return f"https://raw.githubusercontent.com/{m_gh.group(1)}/{m_gh.group(2)}"

    # pastebin.com/AbCdEf -> pastebin.com/raw/AbCdEf
    m_pb = re.match(r"^https?://(?:www\.)?pastebin\.com/([A-Za-z0-9]+)$", url, re.IGNORECASE)
    if m_pb:
        return f"https://pastebin.com/raw/{m_pb.group(1)}"

    return url


def should_skip_url(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return True
    # Telegram-ը երբեմն տեքստում կրճատում է երկար հղումները «…» նշանով
    if "…" in url or url.endswith("..."):
        return True

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if not host or host in IGNORED_DOMAINS:
        return True
    if any(host.endswith("." + d) for d in IGNORED_DOMAINS):
        return True
    if any(path.endswith(ext) for ext in IGNORED_EXTENSIONS):
        return True

    return False


def fetch_urls_from_telegram(channel: str) -> List[str]:
    url = f"https://t.me/s/{channel}"
    resp = requests.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    found: List[str] = []
    url_pattern = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

    for msg in soup.select(".tgme_widget_message_text"):
        # 1) HTML <a href="..."> հղումներ (ամբողջական URL-ներ)
        for a in msg.find_all("a", href=True):
            candidate = normalize_url(a["href"])
            if not should_skip_url(candidate):
                found.append(candidate)

        # 2) Պարզ տեքստում գրված հղումներ
        text = msg.get_text(" ", strip=True)
        for m in url_pattern.findall(text):
            candidate = normalize_url(m)
            if not should_skip_url(candidate):
                found.append(candidate)

    return list(dict.fromkeys(found))


def fetch_playlist_or_stream(
    url: str, visited_final_urls: Set[str]
) -> Tuple[Optional[str], Optional[str]]:
    """
    Մտնում է հղումով (անցնելով redirect-ներով) և ստուգում՝ արդյոք ներսում M3U փլեյլիստ է։
    Վերադարձնում է:
      ("playlist", text) — եթե գտնվել է ալիքների փլեյլիստ
      ("direct_stream", final_url) — եթե հղումը հենց ուղիղ .m3u8 հոսք է
      (None, None) — եթե փլեյլիստ չէ կամ անհասանելի է
    """
    try:
        with requests.get(
            url, headers=HEADERS, timeout=20, allow_redirects=True, stream=True
        ) as resp:
            if resp.status_code != 200:
                return None, None

            final_url = resp.url
            if final_url in visited_final_urls:
                return None, None
            visited_final_urls.add(final_url)

            # Եթե redirect-ից հետո պարզվի՝ անպետք դոմեն/ֆայլ է
            if should_skip_url(final_url):
                return None, None

            buf = bytearray()
            head_checked = False

            for chunk in resp.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                buf.extend(chunk)

                # Առաջին 16 ԿԲ-ով ստուգում ենք՝ արդյոք M3U բովանդակություն է
                if not head_checked and len(buf) >= HEAD_CHECK_BYTES:
                    head_lower = buf.decode("utf-8", errors="ignore").lower()
                    if "#extm3u" not in head_lower and "#extinf" not in head_lower:
                        return None, None
                    head_checked = True

                if len(buf) >= MAX_PLAYLIST_BYTES:
                    break

            text = buf.decode("utf-8-sig", errors="replace")
            text_lower = text.lower()

            if "#extm3u" not in text_lower and "#extinf" not in text_lower:
                return None, None

            # Տարբերակում ենք՝ սա ուղիղ HLS հոսք է (մեկ ալիք), թե բազմաալիք փլեյլիստ
            is_hls_manifest = (
                "#ext-x-stream-inf" in text_lower
                or "#ext-x-targetduration" in text_lower
            )
            if is_hls_manifest:
                if ".m3u8" in final_url.lower():
                    return "direct_stream", final_url
                return None, None

            if "#extinf" in text_lower:
                return "playlist", text

            return None, None
    except Exception as exc:
        print(f"Skip {url}: {exc}")
        return None, None


def parse_m3u(content: str) -> List[Tuple[str, str]]:
    """Վերադարձնում է (channel_name, stream_url) զույգերի ցանկ։"""
    channels: List[Tuple[str, str]] = []
    current_name = None

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("#EXTINF"):
            last_quote = line.rfind('"')
            comma_idx = (
                line.find(",", last_quote + 1)
                if last_quote != -1
                else line.find(",")
            )
            current_name = (
                line[comma_idx + 1:].strip()
                if comma_idx != -1
                else line.split(",")[-1].strip()
            )
        elif line.startswith("#"):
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
        tg_urls = fetch_urls_from_telegram(TELEGRAM_CHANNEL)
    except Exception as exc:
        print(f"Telegram fetch error: {exc}")
        tg_urls = []

    all_urls = list(dict.fromkeys(tg_urls + EXTRA_PLAYLIST_URLS))
    print(f"Checking {len(all_urls)} candidate URLs...")

    visited_final_urls: Set[str] = set()
    new_streams: Dict[str, Tuple[str, str]] = {}

    for candidate_url in all_urls:
        kind, payload = fetch_playlist_or_stream(candidate_url, visited_final_urls)
        if not kind or not payload:
            continue

        if kind == "direct_stream":
            if payload not in seen_urls and payload not in new_streams:
                new_streams[payload] = ("Direct Stream", candidate_url)
            continue

        if kind == "playlist":
            for name, stream_url in parse_m3u(payload):
                if stream_url in seen_urls or stream_url in new_streams:
                    continue
                if is_matching_channel(name, stream_url):
                    new_streams[stream_url] = (name, candidate_url)

    if not new_streams:
        print("No new matching streams found.")
        if NOTIFY_IF_EMPTY:
            send_telegram_message(
                f"📺 <b>@{TELEGRAM_CHANNEL}</b> — այսօր նոր սպորտային .m3u8 հղումներ չկան։"
            )
        return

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
