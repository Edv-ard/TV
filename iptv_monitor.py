import hashlib
import html
import io
import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests
from bs4 import BeautifulSoup

# --- ՀԻՄՆԱԿԱՆ ԿԱՐԳԱՎՈՐՈՒՄՆԵՐ ---
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

STATE_FILE = Path("state.json")
OPTIONAL_EXISTING_PLAYLIST = Path("my_playlist.m3u")  # Ընտրովի՝ միայն կարդալու համար (չի փոփոխվում)

NOTIFY_IF_EMPTY = False  # True՝ եթե ուզում ես նոր հղում չլինելու դեպքում էլ գրի
SEND_M3U_FILE = False    # True՝ եթե կոդի բլոկից բացի նաև .m3u ֆայլ ես ուզում

HEAD_CHECK_BYTES = 16 * 1024
MAX_PLAYLIST_BYTES = 10 * 1024 * 1024

MAX_GITHUB_REPOS_PER_QUERY = 5
MAX_M3U_PER_GITHUB_REPO = 5

MAX_GITLAB_REPOS_PER_QUERY = 5
MAX_M3U_PER_GITLAB_REPO = 5

MAX_DDG_RESULTS_PER_QUERY = 10

# Չափազանց շատ կրկնօրինակներ չուղարկելու սահմանափակումներ (մեկ ստուգման համար)
MAX_NEW_PER_CHANNEL_NAME = 2   # Առավելագույնը 2 նոր հղում նույն անունով ալիքի համար
MAX_NEW_PER_CATEGORY = 15      # Առավելագույնը 15 նոր հղում մեկ բաժնում

# 1) Բաց Telegram ալիքներ (առանց @ նշանի)
TELEGRAM_CHANNELS = [
    "TELEVIZORcha",
    "iptvm3uplay",
    "IPTVPlaylistZONE",
    "iptvlinksm3u8",
    "andrij10301985",
    "IPTVXTREAM_FREE",
    "m3umax_freeiptv",
    "sorenab2",
    "cccamfree56",
    "i_STAR_APK",
    
]

# 2) Մշտական փլեյլիստեր
EXTRA_PLAYLIST_URLS = [
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/avto.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/provayder.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/vpn.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/tva5.m3u",
    "https://raw.githubusercontent.com/slava-67/TV/refs/heads/IPTV/tva1.m3u",
]

# 3) GitHub-ի որոնում
ENABLE_GITHUB_SEARCH = True
GITHUB_SEARCH_QUERIES = [
    "iptv m3u ru sport",
    "iptv playlist m3u8",
]

# 4) GitLab-ի որոնում (անվճար, առանց բանալիի)
ENABLE_GITLAB_SEARCH = True
GITLAB_SEARCH_QUERIES = [
    "iptv m3u",
    "iptv playlist",
]

# 5) DuckDuckGo վեբ-որոնում (անվճար, առանց բանալիի)
ENABLE_DDG_SEARCH = True
DDG_SEARCH_QUERIES = [
    'iptv playlist ".m3u" sport OR russia',
    'site:raw.githubusercontent.com ".m3u" iptv',
    'site:gitlab.com ".m3u" iptv',
    'site:pastebin.com "#EXTM3U" m3u8',
]

CYRILLIC_TO_LATIN = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d",
    "е": "e", "ё": "e", "є": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "i", "і": "i", "ї": "i", "ы": "i", "э": "e",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h",
    "ц": "c", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ь": "", "ю": "yu", "я": "ya",
})

ARMENIAN_TO_LATIN = str.maketrans({
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e", "զ": "z",
    "է": "e", "ը": "y", "թ": "t", "ժ": "zh", "ի": "i", "լ": "l",
    "խ": "kh", "ծ": "ts", "կ": "k", "հ": "h", "ձ": "dz", "ղ": "gh",
    "ճ": "ch", "մ": "m", "յ": "y", "ն": "n", "շ": "sh", "ո": "o",
    "չ": "ch", "պ": "p", "ջ": "j", "ռ": "r", "ս": "s", "վ": "v",
    "տ": "t", "ր": "r", "ց": "ts", "ւ": "u", "փ": "p", "ք": "q",
    "և": "ev", "օ": "o", "ֆ": "f",
})

STRIP_SUFFIX_RE = re.compile(
    r"\b(?:hd|fhd|uhd|4k|sd|hevc|orig|original|1080p|720p|576p|480p|50fps|"
    r"ru|ua|am|arm|geo|ge|en|es|fr|pl|cz|lv|lt|ee|kz|sub|subt|pahestayin)\b"
)

CATEGORY_RULES = [
    ("Հայկական", {
        "contains": [
            "armenia tv", "armeniatv", "armenia 1", "armenia1", "armenia premium",
            "arrajin aliq", "arajin aliq", "arrajini lratvakan", "arajini lratvakan",
            "hanrayin", "1tv arm", "1tv am",
            "shant tv", "shanttv", "shant news", "shant music", "shant premium", "shant serial",
            "a tivi", "atv arm", "atv am",
            "kentron", "yerkir media", "erkir media", "yerkirmedia",
            "nor hayastan", "usarmenia", "usa armenia", "aabc", "artn",
            "h1 arm", "h2 arm", "h1 am", "h2 am", "armtv", "haykakan",
        ],
        "exact_base": ["armenia", "shant", "amtv"],
        "exact_words": [],
    }),
    ("Սպորտ", {
        "contains": [
            "setanta",
            "match tv", "match hd", "match fhd", "match futbol", "match football",
            "match premier", "match premer", "match premyer",
            "match arena", "match boec", "match boets", "match igra",
            "match strana", "match planeta",
            "okko", "eurosport", "euro sport", "evrosport",
            "fast sport", "prima sport", "canal sport", "kanal sport",
            "1tv sport", "gpb 2tv", "2tv geo",
            "qazsport", "kazsport", "qfootball", "suspilne sport",
            "bein sport", "beinsport", "boks tv", "box tv",
            "mma tv", "bellator", "pfl mma", "persiana fight",
            "sport tv", "sporttv", "eurovision sport", "m4 sport",
            "sportivnii", "sportivni", "sportcast", "sportkast",
            "espn", "fifa",
        ],
        "exact_base": ["match"],
        "exact_words": ["khl"],
    }),
    ("Ճանաչողական", {
        "contains": [
            "discovery", "food network", "foodnetwork",
            "viju history", "viasat history", "vijuhistory",
            "viju nature", "viasat nature", "vijunature",
            "viju explore", "viasat explore", "vijuexplorer",
            "moya planeta", "ohota i ribalka", "ohota ribalka", "oxotaribalka",
            "ohotnik i ribolov",
        ],
        "exact_base": ["tlc", "planeta"],
        "exact_words": ["tlc"],
    }),
    ("Կինո և Սերիալներ", {
        "contains": [
            "amedia", "tv1000", "tv 1000", "shot tv", "shottv",
            "mosfilm", "zolotaya kollekciya", "tv xxi", "tvxxi", "tv 21", "tv21",
            "ntv serial", "ntvserial", "ntv hit", "ntv xit", "ntvxit",
            "antenna",
        ],
        "exact_base": ["black", "cinema"],
        "exact_words": [],
    }),
    ("Ռուսական", {
        "contains": [
            "rossiya 1", "rossiya1", "russia 1", "russia1",
            "rossiya 24", "rossiya24", "russia 24", "russia24",
            "pyatnica", "piatnica", "pyatnitsa",
            "ren tv", "rentv", "ntv mir", "ntvmir",
            "subbota", "subota",
        ],
        "exact_base": ["tnt", "tnt4", "tnt 4", "sts", "ctc", "che", "mir", "mir tv"],
        "exact_words": [],
    }),
    ("Վրացական", {
        "contains": [
            "imedi", "bmg tv", "palitra", "rioni", "abaza", "apsua",
            "1tv geo", "gpb 1tv", "pirveli arhi",
        ],
        "exact_base": ["1tv", "bmg"],
        "exact_words": [],
    }),
    ("Միջազգային լուրեր", {
        "contains": [
            "euronews", "evronyus",
        ],
        "exact_base": [],
        "exact_words": [],
    }),
]

CATEGORY_ORDER = [cat for cat, _ in CATEGORY_RULES]

EXCLUDE_GROUP_KEYWORDS = ["18+", "xxx", "adult", "erotik", "porno", "vzrosl"]
EXCLUDE_NAME_KEYWORDS = ["mm sport", "acestream", "matchbox", "tnt sport", "bcu ", "kinowalk"]

IGNORED_DOMAINS = {
    "t.me", "telegram.me", "telegram.dog",
    "youtube.com", "www.youtube.com", "youtu.be",
    "vk.com", "ok.ru", "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "tiktok.com",
    "twitter.com", "x.com", "play.google.com", "apps.apple.com",
    "donationalerts.com", "boosty.to", "duckduckgo.com",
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


def github_headers() -> Dict[str, str]:
    hdrs = {
        "Accept": "application/vnd.github+json",
        "User-Agent": HEADERS["User-Agent"],
    }
    if GITHUB_TOKEN:
        hdrs["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return hdrs


def hash_url(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


def normalize_name(name: str) -> str:
    text = name.lower().translate(CYRILLIC_TO_LATIN).translate(ARMENIAN_TO_LATIN)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def base_name(norm: str) -> str:
    return re.sub(r"\s+", " ", STRIP_SUFFIX_RE.sub("", norm)).strip()


def load_state() -> Set[str]:
    hashes: Set[str] = set()
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            hashes.update(data.get("seen_hashes", []))
            for old_url in data.get("seen_urls", []):
                hashes.add(hash_url(old_url))
        except Exception:
            pass

    # Եթե ռեպոզիտորիայում կա my_playlist.m3u, միայն կարդում ենք՝ արդեն ունեցած հղումները բաց թողնելու համար
    if OPTIONAL_EXISTING_PLAYLIST.exists():
        try:
            content = OPTIONAL_EXISTING_PLAYLIST.read_text(encoding="utf-8-sig")
            for _, _, url in parse_m3u(content):
                hashes.add(hash_url(url.strip()))
        except Exception:
            pass

    return hashes


def save_state(seen_hashes: Set[str]) -> None:
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "seen_hashes": sorted(seen_hashes),
    }
    STATE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip(".,);]\"'>")

    m_gh = re.match(
        r"^https?://github\.com/([^/]+/[^/]+)/blob/(.+)$", url, re.IGNORECASE
    )
    if m_gh:
        return f"https://raw.githubusercontent.com/{m_gh.group(1)}/{m_gh.group(2)}"

    m_gl = re.match(
        r"^https?://gitlab\.com/(.+?)/-/blob/(.+)$", url, re.IGNORECASE
    )
    if m_gl:
        return f"https://gitlab.com/{m_gl.group(1)}/-/raw/{m_gl.group(2)}"

    m_pb = re.match(
        r"^https?://(?:www\.)?pastebin\.com/([A-Za-z0-9]+)$", url, re.IGNORECASE
    )
    if m_pb:
        return f"https://pastebin.com/raw/{m_pb.group(1)}"

    return url


def should_skip_url(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return True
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


# --- ԱՂԲՅՈՒՐ 1․ ԲԱԶՄԱԹԻՎ TELEGRAM ԱԼԻՔՆԵՐ ---
def fetch_urls_from_telegram(channel: str) -> List[str]:
    clean_channel = channel.strip().lstrip("@")
    url = f"https://t.me/s/{clean_channel}"
    resp = requests.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    found: List[str] = []
    url_pattern = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

    for msg in soup.select(".tgme_widget_message_text"):
        for a in msg.find_all("a", href=True):
            candidate = normalize_url(a["href"])
            if not should_skip_url(candidate):
                found.append(candidate)

        text = msg.get_text(" ", strip=True)
        for m in url_pattern.findall(text):
            candidate = normalize_url(m)
            if not should_skip_url(candidate):
                found.append(candidate)

    return list(dict.fromkeys(found))


def fetch_urls_from_all_telegram_channels(channels: List[str]) -> List[str]:
    all_found: List[str] = []
    for ch in channels:
        try:
            urls = fetch_urls_from_telegram(ch)
            print(f"Telegram @{ch}: found {len(urls)} candidate URLs")
            all_found.extend(urls)
        except Exception as exc:
            print(f"Telegram @{ch} error: {exc}")
    return list(dict.fromkeys(all_found))


# --- ԱՂԲՅՈՒՐ 2․ GITHUB-Ի ԲԱՑ ՌԵՊՈԶԻՏՈՐԻԱՆԵՐԻ ՈՐՈՆՈՒՄ ---
def extract_m3u_from_github_repo(
    repo_full_name: str, max_files: int = MAX_M3U_PER_GITHUB_REPO
) -> List[str]:
    api_url = f"https://api.github.com/repos/{repo_full_name}/contents"
    found: List[str] = []
    try:
        resp = requests.get(api_url, headers=github_headers(), timeout=15)
        if resp.status_code != 200:
            return []
        items = resp.json()
        if not isinstance(items, list):
            return []

        for item in items:
            if item.get("type") != "file":
                continue
            name = (item.get("name") or "").lower()
            size = item.get("size") or 0
            dl_url = item.get("download_url")
            if dl_url and name.endswith((".m3u", ".m3u8")) and size <= MAX_PLAYLIST_BYTES:
                found.append(dl_url)
                if len(found) >= max_files:
                    break
    except Exception as exc:
        print(f"GitHub repo inspect error ({repo_full_name}): {exc}")
    return found


def expand_github_repo_url_if_needed(url: str) -> List[str]:
    m = re.match(r"^https?://github\.com/([^/]+/[^/]+)/?$", url.strip(), re.IGNORECASE)
    if not m:
        return [url]
    repo = m.group(1)
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    expanded = extract_m3u_from_github_repo(repo)
    return expanded if expanded else []


def search_github_m3u_playlists() -> List[str]:
    if not ENABLE_GITHUB_SEARCH:
        return []

    found_urls: List[str] = []
    seen_repos: Set[str] = set()

    for query in GITHUB_SEARCH_QUERIES:
        try:
            resp = requests.get(
                "https://api.github.com/search/repositories",
                params={
                    "q": query,
                    "sort": "updated",
                    "order": "desc",
                    "per_page": MAX_GITHUB_REPOS_PER_QUERY,
                },
                headers=github_headers(),
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"GitHub search status {resp.status_code} for '{query}'")
                continue

            for repo in resp.json().get("items", []):
                full_name = repo.get("full_name")
                if not full_name or full_name in seen_repos:
                    continue
                seen_repos.add(full_name)
                found_urls.extend(extract_m3u_from_github_repo(full_name))
        except Exception as exc:
            print(f"GitHub search error ('{query}'): {exc}")

    unique = list(dict.fromkeys(found_urls))
    print(f"GitHub search: found {len(unique)} .m3u URLs across {len(seen_repos)} repos")
    return unique


# --- ԱՂԲՅՈՒՐ 3․ GITLAB-Ի ԲԱՑ ՌԵՊՈԶԻՏՈՐԻԱՆԵՐԻ ՈՐՈՆՈՒՄ ---
def extract_m3u_from_gitlab_project(
    project_id_or_path: str,
    path_with_namespace: str,
    default_branch: str = "main",
    max_files: int = MAX_M3U_PER_GITLAB_REPO,
) -> List[str]:
    encoded_id = quote(str(project_id_or_path), safe="")
    api_url = f"https://gitlab.com/api/v4/projects/{encoded_id}/repository/tree"
    found: List[str] = []
    try:
        resp = requests.get(
            api_url,
            params={"per_page": 100},
            headers=HEADERS,
            timeout=15,
        )
        if resp.status_code != 200:
            return []
        items = resp.json()
        if not isinstance(items, list):
            return []

        branch = default_branch or "main"
        for item in items:
            if item.get("type") != "blob":
                continue
            name = (item.get("name") or "").lower()
            file_path = item.get("path") or ""
            if file_path and name.endswith((".m3u", ".m3u8")):
                raw_url = (
                    f"https://gitlab.com/{path_with_namespace}/-/raw/"
                    f"{quote(branch, safe='/')}/{quote(file_path, safe='/')}"
                )
                found.append(raw_url)
                if len(found) >= max_files:
                    break
    except Exception as exc:
        print(f"GitLab project inspect error ({path_with_namespace}): {exc}")
    return found


def expand_gitlab_repo_url_if_needed(url: str) -> List[str]:
    m = re.match(r"^https?://gitlab\.com/([^/]+/[^/]+)/?$", url.strip(), re.IGNORECASE)
    if not m:
        return [url]
    repo_path = m.group(1)
    if repo_path.lower().endswith(".git"):
        repo_path = repo_path[:-4]
    try:
        encoded = quote(repo_path, safe="")
        info_resp = requests.get(
            f"https://gitlab.com/api/v4/projects/{encoded}",
            headers=HEADERS,
            timeout=15,
        )
        if info_resp.status_code != 200:
            return []
        info = info_resp.json()
        branch = info.get("default_branch") or "main"
        return extract_m3u_from_gitlab_project(repo_path, repo_path, branch)
    except Exception:
        return []


def search_gitlab_m3u_playlists() -> List[str]:
    if not ENABLE_GITLAB_SEARCH:
        return []

    found_urls: List[str] = []
    seen_projects: Set[int] = set()

    for query in GITLAB_SEARCH_QUERIES:
        try:
            resp = requests.get(
                "https://gitlab.com/api/v4/projects",
                params={
                    "search": query,
                    "visibility": "public",
                    "order_by": "last_activity_at",
                    "sort": "desc",
                    "per_page": MAX_GITLAB_REPOS_PER_QUERY,
                },
                headers=HEADERS,
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"GitLab search status {resp.status_code} for '{query}'")
                continue

            projects = resp.json()
            if not isinstance(projects, list):
                continue

            for proj in projects:
                pid = proj.get("id")
                path_ns = proj.get("path_with_namespace")
                branch = proj.get("default_branch") or "main"
                if not pid or not path_ns or pid in seen_projects:
                    continue
                seen_projects.add(pid)
                found_urls.extend(
                    extract_m3u_from_gitlab_project(str(pid), path_ns, branch)
                )
        except Exception as exc:
            print(f"GitLab search error ('{query}'): {exc}")

    unique = list(dict.fromkeys(found_urls))
    print(
        f"GitLab search: found {len(unique)} .m3u URLs across {len(seen_projects)} projects"
    )
    return unique


# --- ԱՂԲՅՈՒՐ 4․ DUCKDUCKGO ԱՆՎՃԱՐ ՎԵԲ-ՈՐՈՆՈՒՄ ---
def unwrap_ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        uddg = qs.get("uddg")
        if uddg:
            return unquote(uddg[0])
    return href


def search_web_with_duckduckgo() -> List[str]:
    if not ENABLE_DDG_SEARCH:
        return []

    raw_candidates: List[str] = []

    for idx, query in enumerate(DDG_SEARCH_QUERIES):
        try:
            resp = requests.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query, "kl": "wt-wt"},
                headers={
                    "User-Agent": HEADERS["User-Agent"],
                    "Referer": "https://html.duckduckgo.com/",
                },
                timeout=20,
            )
            if resp.status_code != 200:
                print(f"DuckDuckGo status {resp.status_code} for '{query}'")
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            links = soup.select("a.result__a")
            count = 0
            for a in links:
                href = a.get("href")
                if not href:
                    continue
                target = normalize_url(unwrap_ddg_url(href))
                if should_skip_url(target):
                    continue
                raw_candidates.append(target)
                count += 1
                if count >= MAX_DDG_RESULTS_PER_QUERY:
                    break
        except Exception as exc:
            print(f"DuckDuckGo search error ('{query}'): {exc}")

        if idx < len(DDG_SEARCH_QUERIES) - 1:
            time.sleep(1.5)

    unique = list(dict.fromkeys(raw_candidates))
    print(f"DuckDuckGo web search: found {len(unique)} candidate URLs")
    return unique


# --- ՓԼԵՅԼԻՍՏԻ ՆԵՐԲԵՌՆՈՒՄ, ՎԵՐԼՈՒԾՈՒԹՅՈՒՆ ԵՎ ԶՏՈՒՄ ---
def fetch_playlist_or_stream(
    url: str, visited_final_urls: Set[str]
) -> Tuple[Optional[str], Optional[str]]:
    try:
        with requests.get(
            url, headers=HEADERS, timeout=(10, 20), allow_redirects=True, stream=True
        ) as resp:
            if resp.status_code != 200:
                return None, None

            final_url = resp.url
            if final_url in visited_final_urls:
                return None, None
            visited_final_urls.add(final_url)

            if should_skip_url(final_url):
                return None, None

            buf = bytearray()
            head_checked = False

            for chunk in resp.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                buf.extend(chunk)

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


def parse_m3u(content: str) -> List[Tuple[str, str, str]]:
    channels: List[Tuple[str, str, str]] = []
    current_name: Optional[str] = None
    current_group = ""

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("#EXTINF"):
            m_grp = re.search(r'group-title="([^"]*)"', line)
            current_group = m_grp.group(1).strip() if m_grp else ""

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
        elif line.startswith("#EXTGRP:"):
            if not current_group:
                current_group = line.split(":", 1)[1].strip()
        elif line.startswith("#"):
            continue
        elif line.startswith(("http://", "https://")):
            if current_name:
                channels.append((current_name, current_group, line))
                current_name = None
                current_group = ""

    return channels


def classify_channel(name: str, group: str, stream_url: str) -> Optional[str]:
    url_lower = stream_url.lower()

    if ".m3u8" not in url_lower:
        return None
    if "127.0.0.1" in url_lower or "localhost" in url_lower:
        return None

    norm_group = normalize_name(group)
    if any(b in group.lower() or b in norm_group for b in EXCLUDE_GROUP_KEYWORDS):
        return None

    raw_lower = name.lower().strip()
    if raw_lower in {"հ2", "հ1"} or "հ2 " in raw_lower or " հ2" in raw_lower:
        return "Հայկական"

    norm_name = normalize_name(name)
    if any(b in norm_name for b in EXCLUDE_NAME_KEYWORDS):
        return None

    b_name = base_name(norm_name)

    for category, rules in CATEGORY_RULES:
        if b_name in rules["exact_base"] or norm_name in rules["exact_base"]:
            if category == "Վրացական" and b_name == "1tv" and not any(
                x in url_lower or x in norm_name for x in [".ge/", "gpb", "georgia", "geo"]
            ):
                continue
            if category == "Կինո և Սերիալներ" and b_name == "black" and any(
                x in norm_group for x in ["muzik", "music"]
            ):
                continue
            return category

        if any(kw in norm_name for kw in rules["contains"]):
            return category

        if any(re.search(rf"\b{re.escape(w)}\b", norm_name) for w in rules["exact_words"]):
            return category

    return None


def build_code_chunks(
    grouped: Dict[str, List[Tuple[str, str]]],
    max_escaped_chars: int = 3600,
) -> List[str]:
    """Կազմում է քո ցանկի ֆորմատով կոդի բլոկներ՝ տեղավորվելով Telegram-ի 4096 նիշի մեջ։"""
    ordered_cats = CATEGORY_ORDER + [c for c in grouped if c not in CATEGORY_ORDER]
    chunks: List[str] = []
    current_parts: List[str] = []
    current_len = 0

    for cat in ordered_cats:
        items = grouped.get(cat, [])
        if not items:
            continue

        for idx, (name, url) in enumerate(items):
            entry = f'#EXTINF:-1 group-title="{cat}",{name}\n{url}'
            sep = "\n\n" if (idx == 0 and current_parts) else ("\n" if current_parts else "")
            entry_escaped_len = len(html.escape(sep + entry))

            if current_parts and current_len + entry_escaped_len > max_escaped_chars:
                chunks.append("".join(current_parts))
                current_parts = [entry]
                current_len = len(html.escape(entry))
            else:
                current_parts.append(sep + entry)
                current_len += entry_escaped_len

    if current_parts:
        chunks.append("".join(current_parts))

    return chunks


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
    seen_hashes = load_state()

    tg_urls = fetch_urls_from_all_telegram_channels(TELEGRAM_CHANNELS)
    gh_urls = search_github_m3u_playlists()
    gl_urls = search_gitlab_m3u_playlists()
    ddg_urls = search_web_with_duckduckgo()

    raw_all = list(
        dict.fromkeys(tg_urls + EXTRA_PLAYLIST_URLS + gh_urls + gl_urls + ddg_urls)
    )
    all_urls: List[str] = []
    for u in raw_all:
        for u_gh in expand_github_repo_url_if_needed(u):
            all_urls.extend(expand_gitlab_repo_url_if_needed(u_gh))
    all_urls = list(dict.fromkeys(all_urls))
    print(f"Total unique candidate URLs to check: {len(all_urls)}")

    visited_final_urls: Set[str] = set()
    grouped: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    added_per_cat: Dict[str, int] = defaultdict(int)
    added_per_name: Dict[str, int] = defaultdict(int)
    newly_accepted_hashes: Set[str] = set()
    total_new = 0

    for candidate_url in all_urls:
        kind, payload = fetch_playlist_or_stream(candidate_url, visited_final_urls)
        if not kind or not payload:
            continue

        if kind == "direct_stream":
            u_hash = hash_url(payload)
            if u_hash in seen_hashes or u_hash in newly_accepted_hashes:
                continue
            if added_per_cat["Այլ"] >= MAX_NEW_PER_CATEGORY:
                continue
            grouped["Այլ"].append(("Direct Stream", payload))
            added_per_cat["Այլ"] += 1
            newly_accepted_hashes.add(u_hash)
            total_new += 1
            continue

        if kind == "playlist":
            for name, group, stream_url in parse_m3u(payload):
                u_hash = hash_url(stream_url)
                if u_hash in seen_hashes or u_hash in newly_accepted_hashes:
                    continue

                category = classify_channel(name, group, stream_url)
                if not category:
                    continue

                clean_name = name.replace("\n", " ").strip()
                norm_ch_key = f"{category}::{normalize_name(clean_name)}"

                if added_per_cat[category] >= MAX_NEW_PER_CATEGORY:
                    continue
                if added_per_name[norm_ch_key] >= MAX_NEW_PER_CHANNEL_NAME:
                    continue

                grouped[category].append((clean_name, stream_url))
                added_per_cat[category] += 1
                added_per_name[norm_ch_key] += 1
                newly_accepted_hashes.add(u_hash)
                total_new += 1

    if total_new == 0:
        print("No new matching streams found.")
        save_state(seen_hashes)
        if NOTIFY_IF_EMPTY:
            send_telegram_message("📺 Այսօր քո ալիքների համար նոր .m3u8 հղումներ չգտնվեցին։")
        return

    chunks = build_code_chunks(grouped)
    total_parts = len(chunks)

    for idx, chunk in enumerate(chunks, start=1):
        part_label = f" (մաս {idx}/{total_parts})" if total_parts > 1 else ""
        header = f"📺 <b>Թարմ .m3u8 հղումներ՝ {total_new} ալիք</b>{part_label}\n\n"
        msg = f"{header}<pre>{html.escape(chunk)}</pre>"
        send_telegram_message(msg)
        if idx < total_parts:
            time.sleep(0.5)

    if SEND_M3U_FILE:
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        full_new_m3u = "#EXTM3U\n" + "\n\n".join(chunks) + "\n"
        send_telegram_document(
            f"new_channels_{today_str}.m3u",
            full_new_m3u,
            f"📎 Նույն {total_new} թարմ հղումները՝ .m3u ֆայլով",
        )

    seen_hashes.update(newly_accepted_hashes)
    save_state(seen_hashes)
    print(f"Sent {total_new} fresh streams in {total_parts} code message(s).")


if __name__ == "__main__":
    main()
