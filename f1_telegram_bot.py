from datetime import datetime, timezone
import html
import logging
from typing import Any, Dict

def process_feed_entries(
    feed_config: Dict[str, Any],
    posted_entries: Dict[str, Any],
    remaining_quota: int,
) -> int:
    """Procesează intrările noi dintr-un feed RSS și respectă limita rămasă."""
    source_name = feed_config["name"]
    source_lang = feed_config.get("lang", "en")
    require_f1_filter = feed_config.get("require_f1_filter", False)
    posted_in_cycle = 0

    entries = fetch_feed_entries(feed_config)
    logger.info("Sursa %s: %d intrări găsite", source_name, len(entries))

    for entry in entries:
        if posted_in_cycle >= MAX_POSTS_PER_FEED_PER_CYCLE or posted_in_cycle >= remaining_quota:
            break

        link = (entry.get("link") or "").strip()
        raw_title = html.unescape((entry.get("title") or "").strip())
        raw_summary = clean_html_text(entry.get("summary") or entry.get("description") or "")

        if not link or not raw_title:
            continue

        entry_id = build_entry_id(link, raw_title)
        if entry_id in posted_entries:
            continue

        if not is_entry_recent(entry):
            continue

        if require_f1_filter and not is_formula1_news(raw_title, raw_summary, link):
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
