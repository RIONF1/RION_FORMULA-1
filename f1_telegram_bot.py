# ... existing code ...
CHECK_INTERVAL_SECONDS = 14400
HISTORY_FILE = "posted_f1_news.json"
RUN_ONCE = os.getenv("RUN_ONCE", "false").lower() in ("1", "true", "yes")
MAX_POSTS_PER_FEED_PER_CYCLE = int(os.getenv("MAX_POSTS_PER_FEED_PER_CYCLE", "1"))
MAX_POSTS_PER_CYCLE = int(os.getenv("MAX_POSTS_PER_CYCLE", "3"))
MAX_NEWS_AGE_HOURS = int(os.getenv("MAX_NEWS_AGE_HOURS", "24"))
CAPTION_MIN_CHARS = int(os.getenv("CAPTION_MIN_CHARS", "1000"))
CAPTION_MAX_CHARS = int(os.getenv("CAPTION_MAX_CHARS", "1024"))
DEFAULT_F1_IMAGE_URL = os.getenv(
    "DEFAULT_F1_IMAGE_URL",
    "https://upload.wikimedia.org/wikipedia/commons/thumb/3/33/F1.svg/1280px-F1.svg.png",
)
# ... existing code ...
def polish_romanian_text(text: str) -> str:
    """Corectează diacriticele, spațierea și expresiile uzuale din Formula 1 în română."""
    if not text:
        return ""

    cleaned = " ".join(text.split())
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?])([^\s\d])", r"\1 \2", cleaned)

    replacements = [
        (r"\bpole position-ul\b", "pole position-ul"),
        (r"\bpit stop-uri\b", "opriri la boxe"),
        (r"\bpit stops\b", "opriri la boxe"),
        (r"\bpitstop\b", "oprire la boxe"),
        (r"\bqualifying\b", "calificări"),
        (r"\bstewards\b", "comisarii de cursă"),
        (r"\bteam radio\b", "comunicațiile radio"),
        (r"\btyres?\b", "pneuri"),
        (r"\bFormula One\b", "Formula 1"),
        (r"\bGrand Prix\b", "Marele Premiu"),
        (r"\bin Formula 1\b", "în Formula 1"),
        (r"\bsezonul F1\b", "sezonul de Formula 1"),
        (r"\bÎn altă ordine de idei,\s*,", "În altă ordine de idei,"),
    ]
    for pattern, replacement in replacements:
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)

    return cleaned.strip()


def translate_to_romanian(text: str, source_lang: str = "en") -> str:
    """Traduce textul în română pe segmente cu retry, fallback și finisare stilistică."""
    if not text:
        return ""

    normalized = " ".join(text.split())
    if source_lang == "ro":
        return polish_romanian_text(normalized)

    # Împărțim pe fraze/segmente pentru a evita trunchierea și rate-limit-ul pe texte lungi
    chunks = re.split(r"(?<=[.!?])\s+", normalized)
    grouped_chunks: List[str] = []
    current = ""
    for chunk in chunks:
        if not chunk:
            continue
        if len(current) + len(chunk) + 1 <= 900:
            current = f"{current} {chunk}".strip()
        else:
            if current:
                grouped_chunks.append(current)
            current = chunk[:900]
    if current:
        grouped_chunks.append(current)

    translated_parts: List[str] = []
    for part in grouped_chunks:
        part_translated: Optional[str] = None
        for attempt in range(3):
            try:
                time.sleep(1.2 + attempt * 1.4)
                res = GoogleTranslator(source=source_lang or "auto", target="ro").translate(part)
                if res and res.strip():
                    part_translated = res.strip()
                    break
            except Exception as exc:
                logger.warning(
                    "GoogleTranslator încercarea %d/3 a eșuat (%s).", attempt + 1, exc
                )

        if not part_translated:
            try:
                time.sleep(1.0)
                res = MyMemoryTranslator(source="en-GB", target="ro-RO").translate(part[:450])
                if res and res.strip():
                    part_translated = res.strip()
            except Exception as exc:
                logger.warning("MyMemoryTranslator a eșuat (%s).", exc)

        translated_parts.append(part_translated or part)

    return polish_romanian_text(" ".join(translated_parts))


def truncate_text(text: str, max_length: int) -> str:
    """Scurtează textul fără a tăia cuvintele la jumătate."""
    if len(text) <= max_length:
        return text
    trimmed = text[: max_length - 3]
    if " " in trimmed:
        trimmed = trimmed.rsplit(" ", 1)[0]
    return trimmed.rstrip(" ,;:-") + "..."
# ... existing code ...
def build_telegram_caption(
    title_ro: str,
    summary_ro: str,
    extra_details_ro: str,
    link: str,
    source_name: str,
    min_chars: int = CAPTION_MIN_CHARS,
    max_chars: int = CAPTION_MAX_CHARS,
) -> str:
    """Construiește caption-ul/mesajul calibrat strict între 1000 și 1024 de caractere."""
    min_chars = max(1000, min(min_chars, 1024))
    max_chars = max(min_chars, min(max_chars, 1024))

    safe_title = html.escape(polish_romanian_text(title_ro))
    safe_source = html.escape(source_name)
    safe_link = html.escape(link)

    footer = (
        f'\n\n📰 Sursă: <i>{safe_source}</i> | '
        f'<a href="{safe_link}">Citește articolul</a>\n#Formula1 #F1 #StiriF1'
    )
    header = f"🏎️ <b>{safe_title}</b>\n\n"

    base_body = polish_romanian_text(summary_ro)
    extra_clean = polish_romanian_text(extra_details_ro)
    if extra_clean and extra_clean.lower() not in base_body.lower():
        base_body = f"{base_body}\n\n{extra_clean}".strip()

    filler_sentences = [
        " Detaliile din paddock confirmă o luptă strânsă la vârf, cu accent pe ritmul de cursă și execuția la boxe.",
        " Echipele analizează datele de telemetrie și degradarea pneurilor pentru a optimiza strategia în următoarele sesiuni.",
        " Rămâi pe canal pentru analize tehnice, reacții oficiale, calificări și toate noutățile din Marele Circ.",
    ]

    body_escaped = html.escape(base_body)
    candidate = f"{header}{body_escaped}{footer}"

    filler_idx = 0
    while len(candidate) < min_chars and filler_idx < len(filler_sentences):
        base_body = polish_romanian_text(f"{base_body}{filler_sentences[filler_idx]}")
        filler_idx += 1
        body_escaped = html.escape(base_body)
        candidate = f"{header}{body_escaped}{footer}"

    if len(candidate) < min_chars:
        needed = min_chars - len(candidate)
        pad_phrases = [
            " #F1News",
            " #Motorsport",
            " #GrandPrix",
            " #Racing",
        ]
        while len(candidate) < min_chars:
            for phrase in pad_phrases:
                if len(candidate) >= min_chars:
                    break
                candidate += phrase[: max(1, min_chars - len(candidate))]

    if len(candidate) > max_chars:
        available_for_body = max_chars - len(header) - len(footer)
        if available_for_body < 60:
            return candidate[:max_chars].strip()
        trimmed_body = truncate_text(html.unescape(body_escaped), available_for_body)
        candidate = f"{header}{html.escape(trimmed_body)}{footer}"
        if len(candidate) > max_chars:
            candidate = candidate[:max_chars].strip()

    return candidate.strip()
    """Postează știrea pe Telegram garantând prezența unei poze și lungimea 1000-1024."""
    safe_title = html.escape(polish_romanian_text(title_ro))
    safe_source = html.escape(source_name)
    safe_link = html.escape(link)
    photo_url = media_url if (media_url and str(media_url).startswith("http")) else DEFAULT_F1_IMAGE_URL

    if media_type == "youtube":
        base_yt = (
            f"🎥 <b>{safe_title}</b>\n\n"
            f"📺 Sursă: <i>{safe_source}</i>\n"
            f"▶️ {safe_link}\n\n"
            f"Clip oficial din Formula 1 cu secvențe din paddock, reacții și momente cheie."
        )
        yt_padding = " Urmărește canalul pentru rezumate, analize tehnice și noutăți."
        while len(base_yt) < CAPTION_MIN_CHARS:
            base_yt = (base_yt + yt_padding)[:CAPTION_MAX_CHARS]
            if len(base_yt) >= CAPTION_MIN_CHARS:
                break
        message_text = base_yt[:CAPTION_MAX_CHARS]

        if telegram_api_request(
            "sendPhoto",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "photo": photo_url,
                "caption": message_text,
                "parse_mode": "HTML",
            },
        ):
            return True
        if photo_url != DEFAULT_F1_IMAGE_URL:
            return telegram_api_request(
                "sendPhoto",
                {
                    "chat_id": TELEGRAM_CHANNEL_ID,
                    "photo": DEFAULT_F1_IMAGE_URL,
                    "caption": message_text,
                    "parse_mode": "HTML",
                },
            )
        return False

    caption = build_telegram_caption(
        title_ro=title_ro,
        summary_ro=summary_ro,
        extra_details_ro=extra_details_ro,
        link=link,
        source_name=source_name,
        min_chars=CAPTION_MIN_CHARS,
        max_chars=CAPTION_MAX_CHARS,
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

    if telegram_api_request(
        "sendPhoto",
        {
            "chat_id": TELEGRAM_CHANNEL_ID,
            "photo": photo_url,
            "caption": caption,
            "parse_mode": "HTML",
        },
    ):
        return True

    if photo_url != DEFAULT_F1_IMAGE_URL:
        return telegram_api_request(
            "sendPhoto",
            {
                "chat_id": TELEGRAM_CHANNEL_ID,
                "photo": DEFAULT_F1_IMAGE_URL,
                "caption": caption,
                "parse_mode": "HTML",
            },
        )

    return False
# ... existing code ...
            title_ro = translate_to_romanian(raw_title, source_lang)
            summary_ro = translate_to_romanian(raw_summary, source_lang)
            extra_details_ro = ""
            if len(f"{title_ro} {summary_ro}") < 980:
                extra_details_ro = fetch_article_details(link, source_lang)
            media_type, media_url = extract_media_from_entry(entry)
# ... existing code ...
