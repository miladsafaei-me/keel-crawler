"""Group staged feed items that report the same event. Deterministic, no LLM.

Five outlets reporting one liquidation cascade arrive as five candidates. An editor
wants one row with five sources, both to judge the event once and to write one story
from several reports. This module does that grouping from the headlines alone:

* a headline becomes a set of meaningful tokens (stop words dropped, numbers kept,
  because "399m" or "41,666" is the strongest sign two headlines share an event);
* two items join when they share at least ``min_shared`` tokens and those cover at
  least ``threshold`` of the shorter headline (containment, not Jaccard: a short
  headline inside a long one is the same story);
* items further apart in time than ``window_hours`` never join;
* grouping is single-link through a union-find, so A~B and B~C put A, B, C together.

A missed join costs an editor one extra row; a false join hides an event inside
another. The defaults lean towards missing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

_WORD = re.compile(r"[a-z0-9][a-z0-9.,$%]*")

#: Function words plus headline filler. Deliberately small and domain-free.
_STOP = {
    "the", "a", "an", "of", "in", "on", "for", "and", "or", "to", "with", "by", "as",
    "is", "are", "was", "were", "be", "been", "its", "it", "this", "that", "from", "at",
    "after", "before", "over", "under", "into", "amid", "about", "than", "but", "not",
    "new", "says", "said", "report", "reports", "news", "today", "now", "update",
    "how", "why", "what", "who", "will", "can", "could", "may", "might", "has", "have",
    "his", "her", "their", "our", "you", "your", "here", "there", "out", "up", "down",
}


def headline_tokens(text: str) -> frozenset[str]:
    """Meaningful tokens of a headline. Numbers keep their digits; trailing punctuation goes."""
    out = set()
    for raw in _WORD.findall((text or "").lower()):
        tok = raw.rstrip(".,%$")
        tok = tok.replace(",", "") if any(c.isdigit() for c in tok) else tok
        if not tok or tok in _STOP:
            continue
        if len(tok) < 3 and not tok.isdigit():
            continue
        out.add(tok)
    return frozenset(out)


@dataclass
class Cluster:
    """One event and the items that report it, newest first."""

    items: list[Any] = field(default_factory=list)

    @property
    def lead(self) -> Any:
        """The item an editor sees first: the heaviest source, then the earliest report."""
        return sorted(
            self.items,
            key=lambda i: (-_weight(i), _published(i) or datetime.max),
        )[0]

    @property
    def source_count(self) -> int:
        return len({_source_key(i) for i in self.items})


def _get(item: Any, name: str, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _published(item: Any):
    """The item's time as naive UTC, so aware and naive values compare."""
    value = _get(item, "published_at")
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value if isinstance(value, datetime) else None


def _weight(item: Any) -> int:
    weight = _get(item, "weight")
    if weight is None:
        source = _get(item, "source")
        weight = _get(source, "weight", 0) if source is not None else 0
    return int(weight or 0)


def _source_key(item: Any) -> str:
    source = _get(item, "source")
    if source is not None and not isinstance(source, str):
        return str(_get(source, "pk", None) or _get(source, "url", ""))
    return str(source or _get(item, "source_name", "") or _get(item, "link", ""))


def _related(a: frozenset, b: frozenset, *, threshold: float, min_shared: int) -> bool:
    if not a or not b:
        return False
    shared = len(a & b)
    if shared < min_shared:
        return False
    return shared / min(len(a), len(b)) >= threshold


def cluster_items(
    items: Iterable[Any],
    *,
    threshold: float = 0.5,
    min_shared: int = 3,
    window_hours: float = 48,
) -> list[Cluster]:
    """Group items (model rows or dicts with ``title`` and ``published_at``) by event.

    Returns clusters ordered by size, then by their newest item, so the most widely
    reported events come first.
    """
    items = list(items)
    tokens: Sequence[frozenset] = [headline_tokens(_get(i, "title", "")) for i in items]
    parent = list(range(len(items)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    window = window_hours * 3600
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            ti, tj = _published(items[i]), _published(items[j])
            if ti is not None and tj is not None and abs((ti - tj).total_seconds()) > window:
                continue
            if _related(tokens[i], tokens[j], threshold=threshold, min_shared=min_shared):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)

    groups: dict[int, Cluster] = {}
    for idx, item in enumerate(items):
        groups.setdefault(find(idx), Cluster()).items.append(item)

    def newest(c: Cluster) -> datetime:
        stamps = [p for p in (_published(i) for i in c.items) if p is not None]
        return max(stamps) if stamps else datetime.min

    for c in groups.values():
        c.items.sort(key=lambda i: _published(i) or datetime.min, reverse=True)
    by_time = sorted(groups.values(), key=newest, reverse=True)
    return sorted(by_time, key=lambda c: len(c.items), reverse=True)
