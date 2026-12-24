"""
BOT TELEGRAM AUTOMAT PENTRU ȘTIRI FORMULA 1 (ÎN LIMBA ROMÂNĂ)
Rulează atât local, cât și în GitHub Actions (când RUN_ONCE=true).
"""

import html
import json
import logging
import os
import time
from typing import Dict, List, Optional, Set, Tuple
import re

import feedparser
import requests
from bs4 import BeautifulSoup
from deep_translator import GoogleTranslator, MyMemoryTranslator

# ==============================================================================
# 1. CONFIGURARE
# ==============================================================================

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "PUNE_AICI_TOKENUL_DE_LA_BOTFATHER")
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "@username_canalul_tau_f1")

CHECK_INTERVAL_SECONDS = 7200
HISTORY_FILE = "posted_f1_news.json"
RUN_ONCE = os.getenv("RUN_ONCE", "false").lower() in ("1", "true", "yes")
MAX_POSTS_PER_FEED_PER_CYCLE = 2

F1_KEYWORDS_PATTERN = re.compile(
    r"\b("
    r"formula\s*1|formula\s*one|f1|grand\s*prix|gp| FIA|paddock|pit\s*stop|pitlane|pole\s*position|"
    r"drs|ers|verstappen|leclerc|hamilton|norris|russell|piastri|alonso|sainz|antonelli|bearman|"
    r"red\s*bull|ferrari|mercedes|mclaren|aston\s*martin|alpine|williams|haas|racing\s*bulls|audi|cadillac"
    r")\b",
    re.IGNORECASE,
)

RSS_FEEDS: List[Dict[str, str]] = [
    {
        "name": "Formula 1 Oficial",
        "url": "https://www.formula1.com/en/latest/all.xml",
        "lang": "en",
        "strict_f1": "false",
    },
    {
        "name": "Motorsport.com F1",
        "url": "https://www.motorsport.com/rss/f1/news/",
        "lang": "en",
        "strict_f1": "false",
    },
    {
        "name": "Autosport F1",
        "url": "https://www.autosport.com/rss/f1/news/",
        "lang": "en",
        "strict_f1": "false",
    },
    {
        "name": "Eurosport RO",
        "url": "https://www.eurosport.ro/rss.xml",
        "lang": "ro",
        "strict_f1": "true",
    },
    {
        "name": "MotorsportNews RO",
        "url": "https://www.motorsportnews.ro/feed/",
        "lang": "ro",
        "strict_f1": "true",
    },
    {
        "name": "Formula 1 Oficial (YouTube)",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCB_qr75-ydFVKSF9Dmo6izg",
        "lang": "en",
        "strict_f1": "false",
    },
]

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("F1TelegramBot")


# ==============================================================================
# 2. ISTORIC ANTI-DUPLICATE
# ==============================================================================

def load_posted_history() -> Set[str]:
    """Încarcă ID-urile/link-urile deja postate."""
    if not os.path.exists(HISTORY_FILE):
        return set()
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Nu s-a putut citi istoricul (%s). Pornim cu istoric gol.", exc)
        return set()


def save_posted_history(posted_ids: Set[str]) -> None:
    """Salvează ultimele 1000 de ID-uri postate."""
    try:
        trimmed = list(posted_ids)[-1000:]
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(trimmed, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        logger.error("Eroare la salvarea istoricului: %s", exc)


# ==============================================================================
# 3. CURĂȚARE ȘI TRADUCERE
# ==============================================================================

def clean_html_text(raw_html: str) -> str:
    """Elimină tag-urile HTML și normalizează spațiile."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    return " ".join(text.split())


def translate_to_romanian(text: str, source_lang: str = "en") -> str:
    """Traduce textul în română cu retry și fallback la MyMemory."""
    if not text or source_lang == "ro":
        return text

    safe_text = text[:4500]

    # Încercări cu backoff pentru GoogleTranslator (evită 429 / too many requests)
    for attempt in range(3):
        try:
            time.sleep(1.5 + attempt * 1.5)
            translated = GoogleTranslator(source=source_lang or "auto", target="ro").translate(
                safe_text
            )
            if translated and translated.strip():
                return translated.strip()
        except Exception as exc:
            logger.warning(
                "GoogleTranslator încercarea %d/3 a eșuat (%s).", attempt + 1, exc
            )

    # Fallback pe MyMemoryTranslator (limită mai mică, tăiem textul la 450 caractere)
    try:
        time.sleep(1.0)
        fallback_text = safe_text[:450]
        translated = MyMemoryTranslator(source="en-GB", target="ro-RO").translate(
            fallback_text
        )
        if translated and translated.strip():
            return translated.strip()
    except Exception as exc:
        logger.warning("MyMemoryTranslator a eșuat (%s). Se păstrează originalul.", exc)

    return text


def truncate_text(text: str, max_length: int) -> str:
    """Scurtează textul fără a tăia cuvintele la jumătate."""
    if len(text) <= max_length:
        return text
    return text[: max_length - 3].rsplit(" ", 1)[0] + "..."


# ==============================================================================
# 4. EXTRAGERE MEDIA
# ==============================================================================

def extract_media_from_entry(entry: dict) -> Tuple[str, Optional[str]]:
    """Detectează tipul de media: youtube, video, photo sau none."""
    link = entry.get("link", "")

    if "youtube.com/watch" in link or "youtu.be/" in link:
        return "youtube", link

    for enc in entry.get("enclosures", []):
        enc_type = enc.get("type", "").lower()
        href = enc.get("href") or enc.get("url")
        if href:
            if "video" in enc_type or href.lower().endswith(".mp4"):
                return "video", href
            if "image" in enc_type:
                return "photo", href

    for media in entry.get("media_content", []):
        url = media.get("url")
        m_type = media.get("type", "").lower()
        medium = media.get("medium", "").lower()
        if url:
            if "video" in m_type or medium == "video" or url.lower().endswith(".mp4"):
                return "video", url
            if "image" in m_type or medium == "image" or any(
                url.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")
            ):
                return "photo", url

    thumbnails = entry.get("media_thumbnail", [])
    if thumbnails and thumbnails[0].get("url"):
        return "photo", thumbnails[0]["url"]

    if link:
        try:
            resp = requests.get(link, headers=HTTP_HEADERS, timeout=10)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                og_video = soup.find("meta", property="og:video")
                if og_video and og_video.get("content", "").endswith(".mp4"):
                    return "video", og_video["content"]
                og_image = soup.find("meta", property="og:image")
                if og_image and og_image.get("content"):
                    return "photo", og_image["content"]
        except requests.RequestException as exc:
            logger.debug("Nu s-a putut extrage og:image din %s (%s)", link, exc)

    return "none", None


# ==============================================================================
# 5. TRIMITERE TELEGRAM
# ==============================================================================

def telegram_api_request(method: str, payload: dict) -> bool:
    """Trimite o cerere POST către Telegram Bot API."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    try:
        response = requests.post(url, json=payload, timeout=20)
        data = response.json()
        if response.status_code == 200 and data.get("ok"):
            return True
        logger.error("Eroare Telegram API (%s): %s", method, data.get("description"))
        return False
    except requests.RequestException as exc:
        logger.error("Eroare de rețea Telegram (%s): %s", method, exc)
        return False


def verify_telegram_target() -> None:
    """Verifică tokenul botului și accesul la chat/canal/grupă."""
    try:
        me_resp = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe", timeout=15
        ).json()
        if me_resp.get("ok"):
            logger.info("Bot activ: @%s", me_resp["result"].get("username"))
        else:
            logger.error("Token Telegram invalid: %s", me_resp.get("description"))

        chat_resp = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getChat",
            params={"chat_id": TELEGRAM_CHANNEL_ID},
            timeout=15,
        ).json()
        if chat_resp.get("ok"):
            res = chat_resp["result"]
            logger.info(
                "Țintă Telegram găsită: %s (type=%s, id=%s)",
                res.get("title") or res.get("username"),
                res.get("type"),
                res.get("id"),
            )
        else:
            logger.error(
                "getChat a eșuat pentru %s: %s",
                TELEGRAM_CHANNEL_ID,
                chat_resp.get("description"),
            )
    except requests.RequestException as exc:
        logger.error("Eroare la verificarea țintei Telegram: %s", exc)


def post_news_to_telegram(
    title_ro: str,
    summary_ro: str,
    link: str,
    media_type: str,
    media_url: Optional[str],
    source_name: str,
) -> bool:
    """Postează știrea pe Telegram cu video, poză sau mesaj text."""
    safe_title = html.escape(title_ro)
    safe_source = html.escape(source_name)
    safe_link = html.escape(link)
    short_summary = truncate_text(summary_ro, 450)
    safe_summary = html.escape(short_summary)

    if media_type == "youtube":
        message_text = (
            f"🎥 <b>{safe_title}</b>\n\n"
            f"📺 Sursă: <i>{safe_source}</i>\n"
            f"▶️ {safe_link}\n\n"
            f"#Formula1 #F1 #F1Video"
        )
        return telegram_api_request(
            "sendMessage",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "text": message_text,
                "parse_mode": "HTML",
                "disable_web_page_preview": False,
            },
        )

    body_parts = [f"🏎️ <b>{safe_title}</b>"]
    if safe_summary:
        body_parts.append(f"\n{safe_summary}")
    body_parts.append(
        f'\n📰 Sursă: <i>{safe_source}</i> | 🔗 <a href="{safe_link}">Citește articolul complet</a>'
    )
    body_parts.append("#Formula1 #F1 #StiriF1")
    caption = "\n".join(body_parts)

    if media_type == "video" and media_url:
        if telegram_api_request(
            "sendVideo",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "video": media_url,
                "caption": caption[:1024],
                "parse_mode": "HTML",
            },
        ):
            return True

    if media_type == "photo" and media_url:
        if telegram_api_request(
            "sendPhoto",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "photo": media_url,
                "caption": caption[:1024],
                "parse_mode": "HTML",
            },
        ):
            return True

    return telegram_api_request(
        "sendMessage",
        {
            "chat_id": TELEGRAM_CHANNEL_ID,
            "text": caption,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        },
    )


def is_formula1_news(title: str, summary: str, link: str) -> bool:
    """Verifică dacă o știre este strict despre Formula 1."""
    haystack = f"{title} {summary} {link}"
    if "/formula-1/" in link.lower() or "/f1/" in link.lower():
        return True
    return bool(F1_KEYWORDS_PATTERN.search(haystack))


def check_and_publish_feeds(posted_ids: Set[str], is_first_run: bool = False) -> None:
    """Verifică feed-urile RSS și publică știrile noi."""
    for feed_info in RSS_FEEDS:
        source_name = feed_info["name"]
        feed_url = feed_info["url"]
        source_lang = feed_info.get("lang", "en")
        strict_f1 = feed_info.get("strict_f1", "true").lower() == "true"

        logger.info("Verific sursa: %s", source_name)
        try:
            resp = requests.get(feed_url, headers=HTTP_HEADERS, timeout=15)
            resp.raise_for_status()
            parsed_feed = feedparser.parse(resp.text)
        except Exception as exc:
            logger.error("Nu s-a putut citi feed-ul %s: %s", source_name, exc)
            continue

        if not parsed_feed.entries:
            logger.warning("Nicio intrare găsită pentru %s.", source_name)
            continue

        entries_to_process = parsed_feed.entries
        if is_first_run:
            for old_entry in entries_to_process[1:]:
                old_id = old_entry.get("id") or old_entry.get("link")
                if old_id:
                    posted_ids.add(old_id)
            entries_to_process = entries_to_process[:1]

        posts_in_this_cycle = 0
        for entry in reversed(entries_to_process):
            entry_id = entry.get("id") or entry.get("link")
            link = entry.get("link", "")
            if not entry_id or entry_id in posted_ids:
                continue
            if posts_in_this_cycle >= MAX_POSTS_PER_FEED_PER_CYCLE:
                break

            raw_title = clean_html_text(entry.get("title", "Știre Formula 1"))
            raw_summary = clean_html_text(
                entry.get("summary", "") or entry.get("description", "")
            )

            if strict_f1 and not is_formula1_news(raw_title, raw_summary, link):
                logger.debug("Sărită (nu este F1): %s", raw_title)
                continue

            title_ro = translate_to_romanian(raw_title, source_lang)
            summary_ro = translate_to_romanian(raw_summary, source_lang)
            media_type, media_url = extract_media_from_entry(entry)

            if post_news_to_telegram(
                title_ro=title_ro,
                summary_ro=summary_ro,
                link=link,
                media_type=media_type,
                media_url=media_url,
                source_name=source_name,
            ):
                posted_ids.add(entry_id)
                save_posted_history(posted_ids)
                posts_in_this_cycle += 1
                time.sleep(3)


def main() -> None:
    """Punctul de pornire al botului."""
    if "PUNE_AICI" in TELEGRAM_BOT_TOKEN or "username_canalul_tau" in TELEGRAM_CHANNEL_ID:
        logger.error("Configurează TELEGRAM_BOT_TOKEN și TELEGRAM_CHANNEL_ID!")
        return

    logger.info("Botul de știri Formula 1 a pornit!")
    verify_telegram_target()
    is_first_run = not os.path.exists(HISTORY_FILE)
    posted_ids = load_posted_history()

    while True:
        try:
            check_and_publish_feeds(posted_ids, is_first_run=is_first_run)
            is_first_run = False
        except Exception as exc:
            logger.exception("Eroare neașteptată: %s", exc)

        if RUN_ONCE:
            logger.info("Mod RUN_ONCE activat: ciclu finalizat.")
            break

        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
