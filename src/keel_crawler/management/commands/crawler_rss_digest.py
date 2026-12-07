"""Write the waiting feed items as events, per category, for an editor to choose from.

    python manage.py crawler_rss_digest [--hours 72] [--category bitcoin ...] [--json OUT] [--md OUT]

Without ``--json`` or ``--md`` the Markdown goes to stdout.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Group waiting RSS items into events per category and write them out."

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=float, default=72, help="Only items published in this window (0: all).")
        parser.add_argument("--category", action="append", help="Limit to a category; repeat for several.")
        parser.add_argument("--json", metavar="PATH", help="Write the digest as JSON.")
        parser.add_argument("--md", metavar="PATH", help="Write the digest as Markdown.")

    def handle(self, *args, **opts):
        from keel_crawler.rss.digest import build_digest, digest_markdown

        cats = opts["category"]
        if cats:
            cats = ["" if c in ("general", "all") else c for c in cats]
        digest = build_digest(hours=opts["hours"] or None, categories=cats)
        if opts["json"]:
            Path(opts["json"]).write_text(json.dumps(digest, ensure_ascii=False, indent=1), encoding="utf-8")
        if opts["md"]:
            Path(opts["md"]).write_text(digest_markdown(digest), encoding="utf-8")
        if not opts["json"] and not opts["md"]:
            self.stdout.write(digest_markdown(digest))
        events = sum(len(v) for v in digest.values())
        items = sum(len(e["items"]) for v in digest.values() for e in v)
        self.stderr.write(f"{events} event(s) from {items} item(s) in {len(digest)} categories")
