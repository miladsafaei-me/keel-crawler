"""The feed watchlist as a file: load it into ``FeedSource`` rows, or write the rows back out.

A host keeps its feed list per category (``FeedSource.category``) in a reviewed file and
in the database at once: the file is the record in git, the rows are what editors change
in the admin between releases. ``sync_sources`` upserts the file into the rows and only
deletes when asked; ``export_sources`` writes the rows back in the same shape, so an
admin edit can be committed.

The file shape (YAML or JSON), one key per category, ``""`` or ``general`` for feeds
that serve every category::

    bitcoin:
      - url: https://example.com/feed/bitcoin
        name: Example, Bitcoin
        weight: 2          # optional, default 0
        active: true       # optional, default true
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.db import transaction

from keel_crawler.models import FeedSource

GENERAL_KEYS = {"", "general", "_general", "all"}


def load_file(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Read a watchlist file (``.yaml``, ``.yml`` or ``.json``) into {category: [entries]}."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".yaml", ".yml"):
        import yaml

        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text or "{}")
    if not isinstance(data, dict):
        raise ValueError(f"{path}: the top level must map a category to a list of feeds")
    return data


def flatten(data: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Turn {category: [entries]} into row dicts, checking each entry. Raises ValueError."""
    rows, seen, problems = [], {}, []
    for category, entries in data.items():
        cat = "" if str(category).strip().lower() in GENERAL_KEYS else str(category).strip()
        for n, entry in enumerate(entries or []):
            where = f"{category or 'general'}[{n}]"
            if isinstance(entry, str):
                entry = {"url": entry}
            url = str(entry.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                problems.append(f"{where}: url must start with http:// or https://")
                continue
            if url in seen:
                problems.append(f"{where}: {url} is already listed under {seen[url] or 'general'}")
                continue
            seen[url] = cat
            rows.append({
                "url": url,
                "name": str(entry.get("name") or "").strip()[:200],
                "category": cat[:100],
                "weight": int(entry.get("weight") or 0),
                "is_active": bool(entry.get("active", True)),
            })
    if problems:
        raise ValueError("the watchlist file is not valid:\n  - " + "\n  - ".join(problems))
    return rows


def sync_sources(rows: list[dict[str, Any]], *, prune: bool = False, dry_run: bool = False) -> dict:
    """Upsert rows into ``FeedSource`` by URL. ``prune`` deletes feeds the file no longer lists.

    Poll state (``last_polled_at``, ``last_status``) and staged items are never touched.
    """
    stats = {"created": 0, "updated": 0, "unchanged": 0, "pruned": 0}
    fields = ("name", "category", "weight", "is_active")
    with transaction.atomic():
        existing = {s.url: s for s in FeedSource.objects.all()}
        for row in rows:
            src = existing.get(row["url"])
            if src is None:
                stats["created"] += 1
                if not dry_run:
                    FeedSource.objects.create(**row)
                continue
            changed = [f for f in fields if getattr(src, f) != row[f]]
            if not changed:
                stats["unchanged"] += 1
                continue
            stats["updated"] += 1
            if not dry_run:
                for f in changed:
                    setattr(src, f, row[f])
                src.save(update_fields=[*changed, "updated_at"])
        if prune:
            gone = set(existing) - {r["url"] for r in rows}
            stats["pruned"] = len(gone)
            if gone and not dry_run:
                FeedSource.objects.filter(url__in=gone).delete()
    return stats


def export_sources() -> dict[str, list[dict[str, Any]]]:
    """Every ``FeedSource`` row in the file shape, categories sorted, general first."""
    out: dict[str, list[dict[str, Any]]] = {}
    for src in FeedSource.objects.order_by("category", "-weight", "name", "url"):
        entry: dict[str, Any] = {"url": src.url}
        if src.name:
            entry["name"] = src.name
        if src.weight:
            entry["weight"] = src.weight
        if not src.is_active:
            entry["active"] = False
        out.setdefault(src.category or "general", []).append(entry)
    return out
