"""Poll the feed watchlist, dedup on guid, stage new items. No LLM, no selection.

Uses ``feedparser`` (``[rss]`` extra). When a Layer-0 ``HttpFetcher`` is passed, feed
bytes are fetched through it (shared throttle/UA/cache); otherwise feedparser fetches
the URL itself.
"""
from __future__ import annotations

import calendar
import logging
from datetime import datetime, timezone as dt_timezone
from typing import Any, Iterable, Optional

from django.utils import timezone

from keel_crawler.config import rss_setting
from keel_crawler.models import FeedItemCandidate, FeedSource

logger = logging.getLogger(__name__)


def _parse_published(entry: Any) -> Optional[datetime]:
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st is not None:
            try:
                return datetime.fromtimestamp(calendar.timegm(st), tz=dt_timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def _entry_guid(entry: Any) -> str:
    guid = (entry.get("id") or entry.get("guid") or entry.get("link") or "").strip()
    return guid[:800]


_TRACKING = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid")


def clean_link(url: str) -> str:
    """The entry link without campaign tracking parameters, so it can be cited as is."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    if not parts.query:
        return url
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith(_TRACKING)]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def _build_candidate(source: FeedSource, entry: Any, guid: str) -> FeedItemCandidate:
    """Build (unsaved) a candidate row from a feed entry."""
    summary = (entry.get("summary") or entry.get("description") or "").strip()
    return FeedItemCandidate(
        guid=guid,
        source=source,
        title=(entry.get("title") or "").strip()[:500],
        link=clean_link((entry.get("link") or "").strip())[:1000],
        summary=summary,
        author=(entry.get("author") or "").strip()[:200],
        published_at=_parse_published(entry),
        raw={"tags": [t.get("term") for t in (entry.get("tags") or []) if t.get("term")]},
    )


def _stage_entries(source: FeedSource, entries: list[Any]) -> int:
    """Stage all unseen entries for one feed in a single query + one bulk insert.

    An entry already staged from an uncategorised feed is re-homed to this feed when
    this one has a category; its status and verdicts are kept.

    Replaces the per-entry ``get_or_create`` (N selects + N inserts) with one
    ``guid__in`` lookup and one ``bulk_create``. ``ignore_conflicts`` absorbs the
    race where a concurrent poll inserts the same guid between the lookup and write.
    """
    by_guid: dict[str, FeedItemCandidate] = {}
    for entry in entries:
        guid = _entry_guid(entry)
        if guid and guid not in by_guid:  # first spelling wins within one feed
            by_guid[guid] = _build_candidate(source, entry, guid)
    if not by_guid:
        return 0
    rows = FeedItemCandidate.objects.filter(guid__in=list(by_guid)).values_list(
        "guid", "pk", "source__category"
    )
    existing = {guid for guid, _, _ in rows}
    if source.category:
        # An item first staged from an uncategorised feed moves to this categorised one,
        # so the more specific category wins whichever feed was polled first.
        claim = [pk for _, pk, cat in rows if not cat]
        if claim:
            FeedItemCandidate.objects.filter(pk__in=claim).update(source=source)
    fresh = [cand for guid, cand in by_guid.items() if guid not in existing]
    if fresh:
        FeedItemCandidate.objects.bulk_create(fresh, ignore_conflicts=True, batch_size=500)
    return len(fresh)


def poll_feeds(
    *,
    sources: Iterable[FeedSource] | None = None,
    http_fetcher: Any = None,
    max_items_per_feed: int | None = None,
) -> dict:
    """Poll active feeds and stage new items. Returns a small stats dict."""
    try:
        import feedparser
    except Exception as exc:  # pragma: no cover - only when [rss] extra missing
        raise RuntimeError(
            "feedparser is required for RSS monitoring: install keel-crawler[rss]"
        ) from exc

    if sources is None:
        sources = FeedSource.objects.filter(is_active=True)
    # Categorised feeds first: an item two feeds carry is staged under the more specific one.
    sources = sorted(sources, key=lambda s: not s.category)
    cap = int(max_items_per_feed if max_items_per_feed is not None else rss_setting("max_items_per_feed"))

    # When a Layer-0 fetcher is available, pull every feed's bytes concurrently over the
    # one shared session/throttle, then parse + stage sequentially (DB work stays on the
    # main thread). Without a fetcher, feedparser fetches each feed URL itself.
    prefetched: list[str | None] | None = None
    if http_fetcher is not None and len(sources) > 1 and hasattr(http_fetcher, "fetch_many"):
        prefetched = [text for text, _ in http_fetcher.fetch_many([s.url for s in sources], mode="text")]

    stats = {"feeds": 0, "new_items": 0, "seen_items": 0, "errors": 0}
    polled_at = timezone.now()
    for idx, source in enumerate(sources):
        stats["feeds"] += 1
        status = "ok"
        try:
            if prefetched is not None:
                parsed = feedparser.parse(prefetched[idx] or "")
            elif http_fetcher is not None:
                parsed = feedparser.parse(http_fetcher.get_text(source.url) or "")
            else:
                parsed = feedparser.parse(source.url)
            entries = list(parsed.entries or [])[: max(0, cap)]
            new_count = _stage_entries(source, entries)
            stats["new_items"] += new_count
            stats["seen_items"] += max(0, len(entries) - new_count)
            if getattr(parsed, "bozo", 0) and not entries:
                status = f"parse warning: {getattr(parsed, 'bozo_exception', '')}"[:200]
        except Exception as exc:
            stats["errors"] += 1
            status = f"error: {exc}"[:200]
            logger.warning("poll_feeds: %s failed: %s", source.url, exc)
        source.last_polled_at = polled_at
        source.last_status = status
        source.updated_at = polled_at  # bulk_update does not fire auto_now

    # One UPDATE for the whole watchlist instead of one per feed.
    if sources:
        FeedSource.objects.bulk_update(
            sources, ["last_polled_at", "last_status", "updated_at"], batch_size=500
        )
    return stats
