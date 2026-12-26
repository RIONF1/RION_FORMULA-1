# ... existing code ...
from collections import Counter
from datetime import datetime, timezone
import html
import logging
import re
from typing import Any, Dict, List
# ... existing code ...
def normalize_topic_key(title: str) -> str:
    """Generează o cheie simplificată pentru a măsura de câte ori apare un subiect."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (title or "").lower())
    tokens = [t for t in cleaned.split() if len(t) > 2 and t not in {"the", "and", "for", "with", "from", "f1", "formula"}]
    return " ".join(tokens[:6])


def compute_popularity_score(
    entry: Dict[str, Any],
    feed_config: Dict[str, Any],
    topic_counts: Counter,
    feed_index: int,
) -> float:
    """Calculează un scor de popularitate/vizibilitate pentru ordonarea știrilor."""
    title = html.unescape((entry.get("title") or "").strip())
    summary = clean_html_text(entry.get("summary") or entry.get("description") or "")
    text = f"{title} {summary}".lower()

    # 1. Vizibilitate cross-source (câte feed-uri raportează același subiect)
    topic_key = normalize_topic_key(title)
    cross_source_hits = topic_counts.get(topic_key, 1) if topic_key else 1
    score = (cross_source_hits - 1) * 35.0

    # 2. Prioritate sursă (sursele mai sus în listă au pondere mai mare)
    source_weight = feed_config.get("popularity_weight", max(5.0, 25.0 - feed_index * 2.5))
    score += float(source_weight)

    # 3. Semnale de trending / interes ridicat
    trending_keywords = (
        "breaking", "official", "confirmed", "exclusive", "revealed",
        "launch", "livery", "contract", "penalty", "crash", "pole",
        "win", "victory", "championship", "ferrari", "hamilton",
        "verstappen", "leclerc", "norris", "mclaren", "red bull", "mercedes",
    )
    score += sum(4.0 for kw in trending_keywords if kw in text)

    # 4. Bonus pentru noutate (articolele mai recente urcă în clasament)
    age_hours = get_entry_age_hours(entry)
    if age_hours is not None:
        score += max(0.0, 24.0 - min(age_hours, 24.0)) * 0.8

    return score


def process_feed_entries(
    feed_config: Dict[str, Any],
    posted_entries: Dict[str, Any],
    remaining_quota: int,
    all_feed_entries: List[tuple] | None = None,
) -> int:
    """Procesează intrările noi dintr-un feed RSS, prioritizând cele mai vizionate."""
    source_name = feed_config["name"]
    source_lang = feed_config.get("lang", "en")
    require_f1_filter = feed_config.get("require_f1_filter", False)
    posted_in_cycle = 0

    entries = fetch_feed_entries(feed_config)
    logger.info("Sursa %s: %d intrări găsite", source_name, len(entries))

    # Construim un contor global al subiectelor pentru a estima vizibilitatea
    pool = all_feed_entries if all_feed_entries is not None else [(0, feed_config, entries)]
    topic_counts: Counter = Counter()
    for _, _, feed_entries in pool:
        seen_in_feed = set()
        for item in feed_entries:
            key = normalize_topic_key(html.unescape((item.get("title") or "").strip()))
            if key and key not in seen_in_feed:
                topic_counts[key] += 1
                seen_in_feed.add(key)

    ranked_entries = sorted(
        entries,
        key=lambda e: compute_popularity_score(e, feed_config, topic_counts, 0),
        reverse=True,
    )

    for entry in ranked_entries:
        if posted_in_cycle >= MAX_POSTS_PER_FEED_PER_CYCLE or posted_in_cycle >= remaining_quota:
            break

        link = (entry.get("link") or "").strip()
        raw_title = html.unescape((entry.get("title") or "").strip())
        raw_summary = clean_html_text(entry.get("summary") or entry.get("description") or "")

        if not link or not raw_title:
            continue

        entry_id = build_entry_id(link, raw_title)
        if entry_id in posted_entries:
            logger.debug("Sărită (deja postată): %s", raw_title)
            continue

        if not is_entry_recent(entry):
            logger.debug("Sărită (prea veche / fără dată): %s", raw_title)
            continue

        if require_f1_filter and not is_formula1_news(raw_title, raw_summary, link):
            logger.debug("Sărită (filtrul F1): %s", raw_title)
            continue

        try:
            title_ro = translate_to_romanian(raw_title, source_lang)
            summary_ro = translate_to_romanian(raw_summary, source_lang)
            extra_details_ro = ""
            if len(f"{title_ro} {summary_ro}") < 980:
                extra_details_ro = fetch_article_details(link, source_lang)
            media_type, media_url = extract_media_from_entry(entry)

            if post_news_to_telegram(
                title_ro=title_ro,
                summary_ro=summary_ro,
                extra_details_ro=extra_details_ro,
                link=link,
                source_name=source_name,
                media_type=media_type,
                media_url=media_url,
            ):
                posted_entries[entry_id] = {
                    "title": title_ro,
                    "link": link,
                    "source": source_name,
                    "posted_at": datetime.now(timezone.utc).isoformat(),
                }
                save_posted_history(posted_entries)
                posted_in_cycle += 1
                logger.info("Publicat (%d/%d): %s", posted_in_cycle, remaining_quota, title_ro)
        except Exception as exc:
            logger.error("Eroare la procesarea știrii '%s': %s", raw_title, exc)

    return posted_in_cycle
# ... existing code ...
