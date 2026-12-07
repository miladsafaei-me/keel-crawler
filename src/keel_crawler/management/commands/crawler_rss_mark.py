"""Apply an editor's verdicts to staged feed items.

    python manage.py crawler_rss_mark <verdicts.json>

The file is a list of ``{"id": <item id>, "status": "selected|discarded|processed",
"reason": "...", "score": 0.8}`` (reason and score optional).
"""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Mark staged RSS items selected, discarded or processed from a verdict file."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **opts):
        from keel_crawler.rss.digest import apply_verdicts

        try:
            verdicts = json.loads(Path(opts["path"]).read_text(encoding="utf-8"))
            stats = apply_verdicts(verdicts)
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(json.dumps(stats)))
