"""
BOT TELEGRAM AUTOMAT PENTRU ȘTIRI FORMULA 1 (ÎN LIMBA ROMÂNĂ)
Rulează atât local, cât și în GitHub Actions (când RUN_ONCE=true).
"""
from datetime import datetime, timezone
import html
import json
import logging
import os
import re
import time
from typing import Dict, List, Optional, Set, Tuple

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
MAX_POSTS_PER_FEED_PER_CYCLE = int(os.getenv("MAX_POSTS_PER_FEED_PER_CYCLE", "2"))
MAX_NEWS_AGE_HOURS = int(os.getenv("MAX_NEWS_AGE_HOURS", "24"))
DEFAULT_F1_IMAGE_URL = os.getenv(
    "DEFAULT_F1_IMAGE_URL",
    "https://media.formula1.com/image/upload/f_auto,c_limit,w_1440,q_auto/f_auto/d_f1_default_poster.png/f1_default_poster",
)

F1_KEYWORDS_PATTERN = re.compile(
    r"\b("
    r"formula\s*1|formula\s*one|f1|grand\s*prix|gp|fia|paddock|pit\s*stop|pitlane|pole\s*position|"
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
        "name": "Google News F1 (RO)",
        "url": "https://news.google.com/rss/search?q=%22Formula+1%22+OR+F1+when:1d&hl=ro&gl=RO&ceid=RO:ro",
        "lang": "ro",
        "strict_f1": "true",
    },
    {
        "name": "Google News F1 (EN)",
        "url": "https://news.google.com/rss/search?q=%22Formula+1%22+when:1d&hl=en-US&gl=US&ceid=US:en",
        "lang": "en",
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
    ),
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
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


def fetch_article_details(link: str, source_lang: str = "en") -> str:
    """Extrage paragrafe suplimentare din articol și le traduce în română pentru completare."""
    if not link:
        return ""
    try:
        resp = requests.get(link, headers=HTTP_HEADERS, timeout=10)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        paragraphs = [
            clean_html_text(p.get_text(" ", strip=True))
            for p in soup.find_all("p")
            if len(clean_html_text(p.get_text(" ", strip=True))) > 60
        ]
        if not paragraphs:
            return ""
        combined = " ".join(paragraphs[:3])
        return translate_to_romanian(combined[:1200], source_lang)
    except Exception as exc:
        logger.debug("Nu s-au putut extrage detalii suplimentare din %s: %s", link, exc)
        return ""


def build_telegram_caption(
    title_ro: str,
    summary_ro: str,
    extra_details_ro: str,
    link: str,
    source_name: str,
    min_chars: int = 950,
    max_chars: int = 1024,
) -> str:
    """Construiește caption-ul/mesajul calibrat între 950 și 1024 de caractere."""
    safe_title = html.escape(title_ro)
    safe_source = html.escape(source_name)
    safe_link = html.escape(link)

    footer = (
        f'\n\n📰 Sursă: <i>{safe_source}</i> | '
        f'<a href="{safe_link}">Citește articolul</a>\n#Formula1 #F1 #StiriF1'
    )
    header = f"🏎️ <b>{safe_title}</b>\n\n"

    base_body = summary_ro.strip()
    if extra_details_ro.strip():
        base_body = f"{base_body}\n\n{extra_details_ro.strip()}".strip()

    filler_sentences = [
        " Urmărește canalul pentru rezultate, telemetrie, calificări și reacții oficiale din paddock.",
        " Analizele tehnice, penalizările și strategiile de pneuri rămân în prim-plan pe tot parcursul sezonului.",
        " Toate noutățile esențiale despre echipe, piloți și regulamente sunt centralizate aici.",
    ]

    body_escaped = html.escape(base_body)
    candidate = f"{header}{body_escaped}{footer}"

    filler_idx = 0
    while len(candidate) < min_chars and filler_idx < len(filler_sentences):
        base_body = (base_body + filler_sentences[filler_idx]).strip()
        filler_idx += 1
        body_escaped = html.escape(base_body)
        candidate = f"{header}{body_escaped}{footer}"

    if len(candidate) < min_chars:
        padding_needed = min_chars - len(candidate)
        candidate = candidate + ("\u200b" * padding_needed)

    if len(candidate) > max_chars:
        available_for_body = max_chars - len(header) - len(footer)
        if available_for_body < 50:
            return candidate[:max_chars]
        trimmed_body = truncate_text(html.unescape(body_escaped), available_for_body)
        candidate = f"{header}{html.escape(trimmed_body)}{footer}"
        if len(candidate) > max_chars:
            candidate = candidate[:max_chars]

    return candidate


# ==============================================================================
# 4. TELEGRAM API
# ==============================================================================

def telegram_api_request(method: str, payload: Dict[str, object]) -> bool:
    """Trimite o cerere către Telegram Bot API și tratează erorile."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    try:
        resp = requests.post(url, json=payload, timeout=20)
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            return True
        logger.error("Eroare Telegram API (%s): %s", method, data.get("description", resp.text))
        return False
    except requests.RequestException as exc:
        logger.error("Eroare de rețea Telegram API (%s): %s", method, exc)
        return False


def extract_media_from_entry(entry: object) -> Tuple[str, Optional[str]]:
    """Extrage tipul media și URL-ul (video/photo/youtube) dintr-o intrare RSS."""
    link = entry.get("link", "") if hasattr(entry, "get") else ""
    if "youtube.com/watch" in link or "youtu.be/" in link:
        video_id = ""
        if "v=" in link:
            video_id = link.split("v=", 1)[1].split("&", 1)[0]
        elif "youtu.be/" in link:
            video_id = link.split("youtu.be/", 1)[1].split("?", 1)[0]
        thumb = (
            f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"
            if video_id
            else DEFAULT_F1_IMAGE_URL
        )
        return "youtube", thumb

    media_content = entry.get("media_content") if hasattr(entry, "get") else None
    if isinstance(media_content, list):
        for item in media_content:
            url = item.get("url")
            medium = (item.get("medium") or "").lower()
            if url and ("video" in medium or url.endswith(".mp4")):
                return "video", url
        for item in media_content:
            url = item.get("url")
            if url:
                return "photo", url

    enclosures = entry.get("enclosures") if hasattr(entry, "get") else None
    if isinstance(enclosures, list):
        for enc in enclosures:
            url = enc.get("href") or enc.get("url")
            mime = (enc.get("type") or "").lower()
            if url and mime.startswith("video/"):
                return "video", url
            if url and mime.startswith("image/"):
                return "photo", url

    media_thumbnail = entry.get("media_thumbnail") if hasattr(entry, "get") else None
    if isinstance(media_thumbnail, list) and media_thumbnail:
        url = media_thumbnail[0].get("url")
        if url:
            return "photo", url

    summary_html = (
        (entry.get("summary") or entry.get("description") or "")
        if hasattr(entry, "get")
        else ""
    )
    if summary_html:
        soup = BeautifulSoup(summary_html, "html.parser")
        img = soup.find("img")
        if img and img.get("src"):
            return "photo", img.get("src")

    og_image = fetch_article_image(link)
    if og_image:
        return "photo", og_image

    return "photo", DEFAULT_F1_IMAGE_URL


def fetch_article_image(link: str) -> Optional[str]:
    """Extrage imaginea principală (og:image / twitter:image) din pagina articolului."""
    if not link or "news.google.com" in link:
        return None
    try:
        resp = requests.get(link, headers=HTTP_HEADERS, timeout=10)
        if resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        for attr_name, attr_val in (
            ("property", "og:image"),
            ("name", "twitter:image"),
            ("property", "twitter:image"),
        ):
            tag = soup.find("meta", attrs={attr_name: attr_val})
            if tag and tag.get("content"):
                img_url = str(tag.get("content")).strip()
                if img_url.startswith("http"):
                    return img_url
    except Exception as exc:
        logger.debug("Nu s-a putut extrage imaginea din %s: %s", link, exc)
    return None


def verify_telegram_target() -> None:
    """Verifică token-ul botului și accesul la canalul/grupa configurată."""
    try:
        me_resp = requests.get(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getMe",
            timeout=15,
        ).json()
        if me_resp.get("ok"):
            bot_info = me_resp.get("result", {})
            logger.info(
                "Bot activ: @%s",
                bot_info.get("username") or bot_info.get("first_name"),
            )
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
    extra_details_ro: str = "",
) -> bool:
    """Postează știrea pe Telegram cu video, poză sau mesaj text."""
    safe_title = html.escape(title_ro)
    safe_source = html.escape(source_name)
    safe_link = html.escape(link)

    if media_type == "youtube":
        message_text = (
            f"🎥 <b>{safe_title}</b>\n\n"
            f"📺 Sursă: <i>{safe_source}</i>\n"
            f"▶️ {safe_link}\n\n"
            f"#Formula1 #F1 #F1Video"
        )
        if media_url and telegram_api_request(
            "sendPhoto",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "photo": media_url,
                "caption": message_text[:1024],
                "parse_mode": "HTML",
            },
        ):
            return True
        return telegram_api_request(
            "sendMessage",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "text": message_text[:1024],
                "parse_mode": "HTML",
                "disable_web_page_preview": False,
            },
        )

    caption = build_telegram_caption(
        title_ro=title_ro,
        summary_ro=summary_ro,
        extra_details_ro=extra_details_ro,
        link=link,
        source_name=source_name,
        min_chars=950,
        max_chars=1024,
    )

    if media_type == "video" and media_url:
        if telegram_api_request(
            "sendVideo",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "video": media_url,
                "caption": caption,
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
                "caption": caption,
                "parse_mode": "HTML",
            },
        ):
            return True

    if media_url != DEFAULT_F1_IMAGE_URL and telegram_api_request(
        "sendPhoto",
        {
            "chat_id": TELEGRAM_CHANNEL_ID,
            "photo": DEFAULT_F1_IMAGE_URL,
            "caption": caption,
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


# ==============================================================================
# 5. FILTRARE ȘI CICLU PRINCIPAL
# ==============================================================================

def is_formula1_news(title: str, summary: str, link: str) -> bool:
    """Verifică dacă o știre este strict despre Formula 1."""
    haystack = f"{title} {summary} {link}"
    if "/formula-1/" in link.lower() or "/f1/" in link.lower():
        return True
    return bool(F1_KEYWORDS_PATTERN.search(haystack))


def is_entry_recent(entry: object, max_age_hours: int = MAX_NEWS_AGE_HOURS) -> bool:
    """Verifică dacă o intrare RSS este suficient de recentă (nu este știre veche)."""
    parsed_time = None
    if hasattr(entry, "get"):
        parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")

    if not parsed_time:
        return True

    try:
        published_dt = datetime.fromtimestamp(time.mktime(parsed_time), tz=timezone.utc)
        now_dt = datetime.now(timezone.utc)
        age_hours = (now_dt - published_dt).total_seconds() / 3600.0
        if age_hours < -2:
            return True
        return age_hours <= max_age_hours
    except (OverflowError, ValueError, TypeError):
        return True


def check_and_publish_feeds(posted_ids: Set[str], is_first_run: bool = False) -> None:
    """Verifică feed-urile RSS și publică știrile noi pe Telegram."""
    for feed_info in RSS_FEEDS:
        source_name = feed_info["name"]
        feed_url = feed_info["url"]
        source_lang = feed_info.get("lang", "en")
        strict_f1 = feed_info.get("strict_f1", "true").lower() == "true"

        logger.info("Verific sursa: %s (%s)", source_name, feed_url)
        try:
            resp = requests.get(feed_url, headers=HTTP_HEADERS, timeout=15)
            resp.raise_for_status()
            parsed_feed = feedparser.parse(resp.text)
        except Exception as exc:
            logger.error("Nu s-a putut citi feed-ul %s: %s", source_name, exc)
            continue

        entries_count = len(parsed_feed.entries or [])
        if entries_count == 0:
            logger.warning("Nicio intrare găsită pentru %s (HTTP %s).", source_name, resp.status_code)
            continue
        logger.info("Sursa %s: %d intrări găsite.", source_name, entries_count)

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
            if not is_entry_recent(entry):
                logger.info(
                    "Sărită (știre veche > %dh): %s",
                    MAX_NEWS_AGE_HOURS,
                    entry.get("title", ""),
                )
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
            extra_details_ro = ""
            if len(f"{title_ro} {summary_ro}") < 850:
                extra_details_ro = fetch_article_details(link, source_lang)
            media_type, media_url = extract_media_from_entry(entry)

            telegram_ok = post_news_to_telegram(
                title_ro=title_ro,
                summary_ro=summary_ro,
                link=link,
                media_type=media_type,
                media_url=media_url,
                source_name=source_name,
                extra_details_ro=extra_details_ro,
            )

            if telegram_ok:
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
