"""Hand staged items to an editor as events, and take the editor's verdicts back.

``build_digest`` reads the items still waiting (``FETCHED``) in a window, groups them by
category and then by event (:mod:`keel_crawler.rss.cluster`), and returns plain data an
editor, human or model, can read in one pass. ``apply_verdicts`` writes the editor's
answer back onto the rows. Neither judges anything: the selection is the host's.
"""
from __future__ import annotations

import re
from datetime import timedelta
from html import unescape
from typing import Any, Iterable

from django.db import transaction
from django.utils import timezone

from keel_crawler.models import FeedItemCandidate
from keel_crawler.rss.cluster import cluster_items

SUMMARY_CHARS = 400


def _plain(text: str, limit: int = SUMMARY_CHARS) -> str:
    text = re.sub(r"<[^>]+>", " ", unescape(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "..."


def _item_row(item: FeedItemCandidate) -> dict[str, Any]:
    return {
        "id": item.pk,
        "title": item.title,
        "link": item.link,
        "source": item.source.name or item.source.url,
        "weight": item.source.weight,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "summary": _plain(item.summary),
    }


def pending_items(*, hours: float | None = None, categories: Iterable[str] | None = None,
                  statuses: Iterable[str] = (FeedItemCandidate.Status.FETCHED,)):
    qs = FeedItemCandidate.objects.filter(status__in=list(statuses)).select_related("source")
    if hours:
        qs = qs.filter(published_at__gte=timezone.now() - timedelta(hours=hours))
    if categories is not None:
        qs = qs.filter(source__category__in=list(categories))
    return qs.order_by("-published_at")


def build_digest(*, hours: float | None = 72, categories: Iterable[str] | None = None,
                 threshold: float = 0.5, min_shared: int = 3) -> dict[str, Any]:
    """{category: [event, ...]} for the waiting items, biggest events first.

    Items are grouped into events across every feed at once, so one event reported by a
    topic feed and a general feed is one event. It is then filed under the category most
    of its categorised items carry (ties: the heaviest source's); an event only general
    feeds carry is listed under ``"general"``.

    Each event is ``{"event": "<category>-<n>", "sources": <distinct feeds>, "items": [...]}``.
    """
    from collections import Counter

    items = list(pending_items(hours=hours, categories=categories))
    by_cat: dict[str, list] = {}
    for cluster in cluster_items(items, threshold=threshold, min_shared=min_shared):
        cats = Counter(i.source.category for i in cluster.items if i.source.category)
        if cats:
            top = max(cats.values())
            tied = {c for c, n in cats.items() if n == top}
            lead = next(i for i in sorted(cluster.items, key=lambda i: -i.source.weight)
                        if i.source.category in tied)
            cat = lead.source.category
        else:
            cat = "general"
        by_cat.setdefault(cat, []).append(cluster)

    out: dict[str, Any] = {}
    for cat in sorted(by_cat, key=lambda c: (c == "general", c)):
        out[cat] = [{
            "event": f"{cat}-{n}",
            "sources": cluster.source_count,
            "items": [_item_row(i) for i in cluster.items],
        } for n, cluster in enumerate(by_cat[cat], start=1)]
    return out


def digest_markdown(digest: dict[str, Any], *, title: str = "Feed intake") -> str:
    """The digest as Markdown, one heading per category, one bullet group per event."""
    lines = [f"# {title}", ""]
    for cat, events in digest.items():
        count = sum(len(e["items"]) for e in events)
        lines += [f"## {cat} ({len(events)} events, {count} items)", ""]
        for ev in events:
            lead = ev["items"][0]
            lines.append(f"- **{ev['event']}** ({ev['sources']} source(s)): {lead['title']}")
            for it in ev["items"]:
                when = (it["published_at"] or "")[:16].replace("T", " ")
                lines.append(f"    - [{it['id']}] {when} {it['source']}: {it['title']} <{it['link']}>")
        lines.append("")
    return "\n".join(lines)


VERDICTS = {
    "selected": FeedItemCandidate.Status.SELECTED,
    "discarded": FeedItemCandidate.Status.DISCARDED,
    "processed": FeedItemCandidate.Status.PROCESSED,
}


def apply_verdicts(verdicts: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Write verdicts ``{"id": <pk>, "status": selected|discarded|processed, "reason": "", "score": 0.8}``.

    Unknown ids are counted, never raised, so a stale verdict file cannot half-apply.
    """
    verdicts = list(verdicts)
    stats = {"updated": 0, "missing": 0}
    for v in verdicts:
        if v.get("status") not in VERDICTS:
            raise ValueError(f"verdict for item {v.get('id')}: status must be one of {sorted(VERDICTS)}")
    rows = FeedItemCandidate.objects.in_bulk([int(v["id"]) for v in verdicts])
    now = timezone.now()
    changed = []
    with transaction.atomic():
        for v in verdicts:
            item = rows.get(int(v["id"]))
            if item is None:
                stats["missing"] += 1
                continue
            item.status = VERDICTS[v["status"]]
            if v.get("reason") is not None:
                item.triage_reason = str(v["reason"])
            if v.get("score") is not None:
                item.relevance_score = float(v["score"])
            item.updated_at = now
            changed.append(item)
        if changed:
            FeedItemCandidate.objects.bulk_update(
                changed, ["status", "triage_reason", "relevance_score", "updated_at"], batch_size=500)
    stats["updated"] = len(changed)
    return stats
