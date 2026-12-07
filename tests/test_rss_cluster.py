from datetime import datetime, timedelta, timezone

from keel_crawler.rss.cluster import cluster_items, headline_tokens

T0 = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def item(title, hours=0, source="a", weight=0):
    return {"title": title, "published_at": T0 + timedelta(hours=hours), "source_name": source, "weight": weight}


def test_tokens_keep_numbers_and_drop_filler():
    toks = headline_tokens("Bitcoin falls to $41,666 as liquidations hit $3.62B, report says")
    assert {"bitcoin", "falls", "41666", "liquidations", "3.62b"} <= toks
    assert "says" not in toks and "report" not in toks


def test_same_event_from_three_outlets_joins():
    items = [
        item("Bitcoin falls to $41,666 as liquidations hit $3.62B", 0, "a"),
        item("Liquidations hit $3.62B while bitcoin falls to 41,666", 2, "b"),
        item("Aave sees record $399M liquidations with no bad debt", 1, "c"),
        item("Bitcoin falls to $41,666: what traders should know about liquidations", 3, "d"),
    ]
    clusters = cluster_items(items)
    assert [len(c.items) for c in clusters] == [3, 1]
    assert clusters[0].source_count == 3


def test_items_outside_the_window_never_join():
    items = [item("Ethereum staking exit queue overtakes entry queue", 0),
             item("Ethereum staking exit queue overtakes entry queue", 100)]
    assert len(cluster_items(items, window_hours=48)) == 2


def test_one_shared_word_is_not_an_event():
    items = [item("Bitcoin ETF inflows reach a monthly high"), item("Bitcoin miners sell reserves")]
    assert len(cluster_items(items)) == 2


def test_lead_is_heaviest_source():
    items = [item("SEC approves spot Solana ETF filings from three issuers", 0, "small", 0),
             item("SEC approves spot Solana ETF filings, three issuers", 1, "big", 5)]
    (only,) = cluster_items(items)
    assert only.lead["source_name"] == "big"


def test_clean_link_drops_tracking_only():
    from keel_crawler.rss.monitor import clean_link

    url = "https://news.example/a?id=7&utm_source=rss_feed&utm_medium=rss&fbclid=x"
    assert clean_link(url) == "https://news.example/a?id=7"
    assert clean_link("https://news.example/b") == "https://news.example/b"
