"""Load the feed watchlist from a file, or write it back out.

    python manage.py crawler_rss_sources <file.yaml|json> [--prune] [--dry-run]
    python manage.py crawler_rss_sources --export <file.yaml|json>

The file maps a category to its feeds (see keel_crawler.rss.sources). Loading upserts by
URL and keeps poll state; ``--prune`` also deletes feeds the file no longer lists.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Sync the RSS watchlist from a per-category file, or export it to one."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", help="Watchlist file to load.")
        parser.add_argument("--export", metavar="PATH", help="Write the current watchlist to this file.")
        parser.add_argument("--prune", action="store_true", help="Delete feeds the file no longer lists.")
        parser.add_argument("--dry-run", action="store_true", help="Report what would change, write nothing.")

    def handle(self, *args, **opts):
        from keel_crawler.rss.sources import export_sources, flatten, load_file, sync_sources

        if opts["export"]:
            data = export_sources()
            out = Path(opts["export"])
            if out.suffix in (".yaml", ".yml"):
                import yaml

                out.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
            else:
                out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            total = sum(len(v) for v in data.values())
            self.stdout.write(self.style.SUCCESS(f"exported {total} feed(s) in {len(data)} categories to {out}"))
            return
        if not opts["path"]:
            raise CommandError("give a watchlist file to load, or --export PATH")
        try:
            rows = flatten(load_file(opts["path"]))
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        stats = sync_sources(rows, prune=opts["prune"], dry_run=opts["dry_run"])
        prefix = "dry run: " if opts["dry_run"] else ""
        self.stdout.write(self.style.SUCCESS(f"{prefix}{json.dumps(stats)}"))
