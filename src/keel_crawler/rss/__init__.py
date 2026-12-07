"""Layer 4 — RSS/Atom source monitoring (transport + deterministic pre-filter).

keel-crawler owns the *transport*: poll the feed watchlist, dedup on guid, stage
candidates, and apply a deterministic (LLM-free) pre-filter. The editorial "is this
worth publishing?" LLM judgement is a host hook (:func:`run_triage`) — that logic
lives in keel-content (its generalized twitter monitor->triage pipeline), not here.

Around the poll: ``sources`` keeps the watchlist in a per-category file, ``cluster``
groups items that report one event, and ``digest`` hands the waiting items to an
editor as events and writes the editor's verdicts back.

``feedparser`` is behind the ``[rss]`` extra and imported lazily.
"""
# Lazy, so the Django-free parts (``cluster``) import without configured settings.
_EXPORTS = {
    "poll_feeds": "keel_crawler.rss.monitor",
    "apply_deterministic_filter": "keel_crawler.rss.filters",
    "run_triage": "keel_crawler.rss.triage",
    "cluster_items": "keel_crawler.rss.cluster",
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    if name in _EXPORTS:
        from importlib import import_module

        return getattr(import_module(_EXPORTS[name]), name)
    raise AttributeError(name)
