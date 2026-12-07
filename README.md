# keel-crawler

Reusable, **business-blind** web-crawling toolkit for Keel consumer projects —
extracted from the Revenika / Propopedia / Binarystyle crawlers.

The package is layered so a consumer pulls only what it needs — all six layers ship
today, plus parallel/paced fetching and automatic URL discovery.

| Layer | Concern | Status |
|---|---|---|
| **0 — Fetch** | Cheap-first `HttpFetcher`: `requests` + per-host throttle + DB response cache + dual-UA HTML. | ✅ |
| **1 — Resilience / anti-bot** | `BrowserFetcher` (crawl4ai) with the retry ladder (transient → egress swap → proxy rotation), Cloudflare/DataDome/429 classifiers, Mihomo proxy client + scoring (disable + reset), the **self-maintaining public-proxy pool** (`proxy.pool`: 55 published lists, target-verified, per-address budgets, refills itself as addresses die, self-pruning store — stdlib only, no extra needed), egress-IP probe, pluggable captcha-solver hook, `link_harvest` DOM link discovery. Browser pieces behind the `browser` extra. | ✅ |
| **2 — Normalization** | HTML/Markdown → LLM-ready text (`clean/markdown.py`) + `SnapshotStore` (`{domain}.md`, traversal-safe, prompt-wrap separated from storage). | ✅ |
| **3 — Orchestration** | Generic `CrawlJob` status machine, `CrawlSpec`, `run_batch`, transport adapters, progress protocol. | ✅ |
| **4 — Source monitoring (RSS)** | Per-category watchlist file, `feedparser` poll → dedup → stage → deterministic pre-filter → events per category (`rss/`). LLM triage/selection is a host hook → **keel-content**. Behind the `rss` extra. | ✅ |
| **6 — Company registers** | Official company registers read by number, no key: the UK's Companies House (its public page) and the Czech ARES (JSON), each with its current officers (name, role, appointment date; never a birth date or an address); a jurisdiction vocabulary, number normalisation and a search page per register a script cannot read (`registries/`). Pure `requests`. | ✅ |
| **8 — Archive dates** | The earliest Wayback Machine capture of a site whose page already contains given words, so a parked domain is never read as the business (`archive.py`, `earliest_capture`). A page the archive throttles stops the search rather than dating the site too late. Pure `requests`. | ✅ |
| **7 — Screenshots by version** | A page rendered full-height at 1280 px as WebP with a map of its text blocks and their rectangles, kept in a store that replaces the shot of an unchanged page and keeps both versions around a change the consumer marks as mattering (`shots.py`: `render_page`, `Renderer`, `shoot_page` for a page the consumer already has open in its own browser, `ShotInbox` for shots taken before the reading's verdict is known, `ShotStore`, `find_block`, `frame`). A render is given a deadline: a watchdog kills the browser and the next page gets a fresh one. The version stamp is the render time; the reading it belongs to sits beside it. Needs the `browser` extra to render; the store needs nothing. | ✅ |
| **5 — Platform research (YouTube)** | Quota-accounted Data API client, autocomplete snapshots, per-channel outlier and pace maths, a title-form miner, and an OAuth-gated Analytics + Reporting layer for a channel's own numbers (`youtube/`). Pure `requests`, no Django. | ✅ |

Cross-cutting: **parallel + paced fetching** (`BrowserFetcher.fetch_many` runs URLs
concurrently under a `concurrency` cap and an evenly-spaced `rate_per_minute` limiter,
so a big batch trickles out instead of spiking) and **URL discovery** (`discover.py` —
sitemap crawling + bounded deep crawl).

**Directing an assistant to use this?** See [docs/USING-KEEL-CRAWLER.md](docs/USING-KEEL-CRAWLER.md) — a request→wiring playbook with recipes.

## Install (consumer)

Pin by git tag in `requirements.txt`:

```
keel-crawler @ git+https://github.com/miladsafaei-me/keel-crawler@v0.4.0
# heavy backends are opt-in:
#   keel-crawler[browser] @ git+...   # crawl4ai + Playwright + lxml
#   keel-crawler[rss]     @ git+...   # feedparser
```

Add `keel_crawler` to `INSTALLED_APPS`, then `migrate`.

## Configure

Everything is optional; the defaults make the package run standalone. See
`keel_crawler/config.py`:

```python
KEEL_CRAWLER = {
    "user_agent_text": "MyAppCrawlBot/1.0 (+https://myapp.example; fetch)",
    "cache_ttl_seconds": 86_400,
    # Adopt a host's pre-existing cache table with no data migration:
    "http_cache_db_table": "core_crawl_http_cache",
    "adopt_existing": True,
}
```

## Use (Layer 0 + 2)

```python
from keel_crawler import HttpFetcher
from keel_crawler.clean import optimize_markdown_for_llm

fetcher = HttpFetcher(min_interval_per_host=1.0)
html = fetcher.get_html_document("https://example.com/")

# LLM-ready pruning; pass your own domain vocabulary to rescue short data lines:
md = optimize_markdown_for_llm(raw_markdown, vital_keywords={"cpa", "pips", "mt4"})
```

## Use (Layer 5 — YouTube research)

> Pin **v0.16.1** or newer. `v0.16.0` was cut against the commit before this layer
> landed — the tag was made in a checkout that had not yet synced — so an install of
> it resolves without `keel_crawler.youtube` and fails at import in the consumer.

Reading YouTube for research is rationed, not blocked: the Data API grants 10,000
units a day and prices its endpoints 100x apart, so the whole layer is built around
spending the cheap ones.

```python
from keel_crawler.youtube import QuotaLedger, YouTubeDataApi, channel_baseline, outlier_multiplier

api = YouTubeDataApi(api_key, ledger=QuotaLedger(limit=2_000))

channel = api.channels(handles=["@somechannel"])[0]          # 1 unit
uploads = api.uploads_playlist_id(channel)
rows = api.playlist_items(uploads, max_pages=1)              # 1 unit, 50 videos
ids = [row["contentDetails"]["videoId"] for row in rows]
videos = api.videos(ids)                                     # 1 unit per 50 ids

views = [int(v["statistics"].get("viewCount", 0)) for v in videos]
baseline = channel_baseline(views)
print(api.ledger.summary())                                  # "3/2000 units (...)"
```

Three things this layer refuses to do, each because the convenient version is the
expensive one:

- **`search.list` needs `allow_search=True`.** It costs 100 units — a hundred uploads
  pages — and it is the endpoint every first draft reaches for.
- **A channel's uploads come from its uploads playlist**, never from a channel-filtered
  search, which returns the same rows for a hundred times the price.
- **The ledger is charged before the request leaves**, so a batch stops on its own
  budget instead of on a `quotaExceeded` that reads like a broken key in the morning.

`youtube.suggest` reads YouTube's autocomplete, which is the only free reading of
YouTube demand that comes from YouTube itself. It rations by IP rather than by key,
so it is the one part of this layer that wants `proxy_url`. A single snapshot says
little; `diff_snapshots` between two of them is the signal.

`youtube.velocity` answers three different questions and keeps them apart:
`outlier_multiplier` compares lifetime views with the channel's own median (settled,
slow), `read_velocity` compares views per hour since publication with the channel's own
early pace (unsettled, fast), and `window_pace` measures views gained per hour **between
two observations** of the same video. The third is the only one that can see an old video
being recommended again: a lifetime rate cannot move once the denominator is seventeen
thousand hours, while a pace taken over the last six reads tenfold. `gain_in_window`
answers "what did it gain today" and counts only what was gained while we were watching,
so a video first read an hour ago does not report its whole view count as today's gain.

`youtube.patterns` reads the **form** a title is packaged in, with no vocabulary at all.
`mask_title` replaces brands, years, money and counts with placeholders, so `FTMO Payout
Proof 2026: $8,400 in 9 Days` and `Apex Payout Proof 2025 - $2,100 in 4 days` become one
form; `mine_templates` then ranks the recurring openings by how many videos carry them and
what those videos did, which is how a competitor's fixed series becomes visible as a
series. `feature_lift` measures one packaging feature at a time -- a question mark, a
percentage, a bracketed suffix -- against the titles that lack it. Every reading is a
regular expression and a median, so the whole module runs on a timer under a no-model rule.

### A channel's own numbers: OAuth, Analytics and Reporting

> Pin **v0.20.0** or newer for `oauth.py`, `analytics.py`, `reporting.py` and
> `consent.py`.

Everything above reads what anyone can see. Watch time, retention, subscriber deltas
and thumbnail-impression CTR are visible only to the channel owner, and Google gates
them behind OAuth rather than an API key -- a different credential, and a different
consent flow, from the Data API client above.

**One-time setup, run by whoever owns the channel, from a machine with a browser:**

```bash
python3 src/keel_crawler/youtube/consent.py \
    --client-id YOUR_CLIENT_ID.apps.googleusercontent.com \
    --client-secret YOUR_CLIENT_SECRET \
    --write-env .env
```

It walks the installed-app OAuth flow (a loopback redirect on `http://127.0.0.1:8765/`,
not a registered web redirect), for the scopes `yt-analytics.readonly` and
`youtube.readonly`, confirms which channel was authorized, and prints (or, with
`--write-env`, writes) four `.env` lines: `YOUTUBE_OAUTH_CLIENT_ID`,
`YOUTUBE_OAUTH_CLIENT_SECRET`, `YOUTUBE_OAUTH_REFRESH_TOKEN`, `YOUTUBE_CHANNEL_ID`.

**The 7-day trap:** a Google Cloud OAuth consent screen left in "Testing" issues
refresh tokens that silently stop working after 7 days -- no warning at consent time,
just an `invalid_grant` the next time a host tries to refresh. Before running
`consent.py`, set the consent screen to **"In production"** (Google Cloud Console >
APIs & Services > OAuth consent screen); a token minted while still in "Testing" needs
a fresh consent run after the switch, the expiry is not lifted retroactively.
`OAuthError` names this trap explicitly whenever a refresh fails with `invalid_grant`.

**Reading the numbers, once consent has produced a refresh token:**

```python
from datetime import date
from keel_crawler.youtube import (
    OAuthCredentials, YouTubeAnalyticsApi, YouTubeReportingApi, REACH_BASIC_REPORT,
)

creds = OAuthCredentials(client_id, client_secret, refresh_token)
analytics = YouTubeAnalyticsApi(creds)

daily = analytics.video_daily("dQw4w9WgXcQ", date(2026, 9, 1), date(2026, 9, 23))
curve = analytics.retention_curve("dQw4w9WgXcQ", date(2026, 9, 1), date(2026, 9, 23))
sources = analytics.traffic_sources("dQw4w9WgXcQ", date(2026, 9, 1), date(2026, 9, 23))

reporting = YouTubeReportingApi(creds)
job_id = reporting.ensure_job(REACH_BASIC_REPORT, "channel reach")
for report in reporting.list_reports(job_id):
    rows = reporting.download_rows(report)  # thumbnail impressions + CTR, per day/video
```

`YouTubeAnalyticsApi.query` is the general form -- `video_daily`, `retention_curve` and
`traffic_sources` are named helpers over it, each pinned to the dimension and filter
shape that report actually needs (`retention_curve` in particular refuses a filter
naming more than one video; the report itself does). All three zip the response's own
`columnHeaders` onto each row, so a caller reads `row["views"]` rather than a
position in an array.

`YouTubeReportingApi` is the other half, for numbers the Analytics API has no query
dimension for (thumbnail impressions and CTR among them): a standing **job**
(`ensure_job`, idempotent -- it reuses an existing job rather than creating a second
one) that Google fills with one CSV report per day, starting roughly two days after
the job is created. `list_reports` follows pagination and returns each report's
metadata (including its `downloadUrl`); `download_rows` fetches and parses one into
plain dicts, transparently handling both a gzip-compressed body and a plain one.

## Use (Layer 1 — browser + anti-bot)

```python
from keel_crawler import BrowserFetcher

# Resolves proxy_url + Mihomo creds from KEEL_CRAWLER / .env:
fetcher = BrowserFetcher.from_config(run_profile="content")
page = fetcher.fetch_one("https://tradersunion.com/brokers/forex/view/...")
if page.ok():
    clean_text = page.text     # ready for your LLM extraction prompt (host-owned)
```

The ladder is automatic: cheap egress first, swap direct↔proxy on an anti-bot block,
rotate the Mihomo outbound if the proxy egress stays blocked, then (last resort) the
host captcha solver. Proxy scoring can be **disabled** and **reset**:

```bash
python manage.py crawler_proxy_scores --show
python manage.py crawler_proxy_scores --reset            # clear all scores + delays
python manage.py crawler_proxy_scores --reset-outbound "JP-01"
# disable persistence entirely: KEEL_CRAWLER["proxy_scoring_enabled"] = False
```

### The public-proxy pool (`keel_crawler.proxy.pool`)

The Mihomo client above rotates a **configured** egress. This is the other case:
no configured egress, an IP that is already blocked, and a need for many
disposable addresses. **Any Keel project needing proxy rotation should use this
rather than growing its own** — keel-seo's keyword crawler is the first consumer,
via `pip install 'keel-seo[proxies]'`.

**Use it before the block, not after it.** A crawl does not leave from the
machine running it — not a laptop, and least of all a production host — because
the punishment is never confined to the crawl that earns it. Google's
autocomplete refusal, measured 2026-09-04, is IP-wide and lasts over an hour: a
harvest asking directly at a throttled 6 q/s was refused after 3,909 requests,
and with it went every other request from a server carrying six live sites.
Throttling is not the defence; the per-address budgets below exist to keep
*rotated* addresses alive, not to make one address safe. keel-seo enforces this
in code since v0.28.0 — direct egress refused, no override — and anything else
built on this package should default the same way.

```python
from keel_crawler.proxy import ProxyPool, fetch_through

pool = ProxyPool.build("https://example.com/api", want=60, accept=my_accept_fn)
proxy = pool.acquire()          # blocks until an address is within its budget
try:
    status, body = fetch_through(proxy, url)
finally:
    pool.release(proxy)         # always, on every path
pool.report_blocked(proxy)      # the target refused this address
```

Stdlib only, no key. It shells out to `curl`, which speaks SOCKS5 without a
Python dependency and — critically — accepts `--noproxy ""`. That flag is not
optional: **with `NO_PROXY=*` in the environment, both urllib and curl silently
ignore an explicit proxy and connect directly**, so a rotating pool appears to
work while every request leaves from the one address it exists to avoid.

**Every address carries its country.** Only a handful of the lists label
geography, so the rest are resolved through ip-api.com (100 per call, no key) and
persisted in the store - an address does not move, so the lookup is paid once
ever. It matters because the endpoints these proxies are pointed at often answer
differently per country, which makes an unlabelled result uninterpretable.
Resolution happens *before* verification, not after: the pool fills in a
background thread and callers start as soon as a handful of addresses answer, so
labelling at the end would leave every early result unable to say where it came
from.

**Where addresses come from.** Sixteen published lists across ten publishers
(`keel_crawler.proxy.sources`), returning ~14,000 entries that de-duplicate to
~8,400 addresses. Diversity is availability, not tidiness: two evaluated
candidates (proxyscrape, geonode) are unroutable from some networks entirely, so
depending on any single list is a silent single point of failure.

**How the store stays healthy.** `ProxyStore` is one lock-guarded JSON file,
shared across projects, and **every write prunes** — there is no maintenance job
to forget:

| Rule | Why |
|---|---|
| Dead addresses kept 24h, then dropped | a negative cache; without it every refresh re-imports and re-tests the same corpses |
| Never-answered addresses dropped after 3 days | the lists publish far more than will ever be checked |
| Once-good addresses retired after 7 days idle | they stop working without ever failing consecutively |
| Per-target blocks forgotten after 24h | a site strict yesterday can be tried again |
| Hard ceiling of 20,000 records | dead before unverified before live, then fewest successes |

**Liveness is per target, not global.** A refusal is recorded against the target
that issued it. Treating one site's block as global would discard most of a good
pool the first time one site got strict — and since the store is shared, it would
discard *other projects'* working addresses too.

**Verification asks the real target**, never a liveness URL: a proxy that
cheerfully fetches `httpbin.org` may still be refused by the endpoint that
matters. Pass `accept=` to say what a real answer looks like, because a captive
portal also returns 200.

**Pacing is per address, on three timescales at once** — 1.5/s, 90/minute,
1,500/hour by default, and those are measured rather than guessed. A burn test
put 30 addresses through five rate cohorts (0.2/s up to unthrottled) and pushed
15,553 requests: **not one was blocked**, which retired an earlier guess that was
18x too conservative. It also showed free proxies self-limit before the endpoint
does — the unthrottled cohort achieved 0.18-1.45 req/s, the same as the 2/s
cohort, because proxy latency sets the pace. The hourly figure is the largest
volume actually tested per address, not an extrapolation: nothing blocked, so
this is a floor, and the true ceiling is still unknown. A single global rate does not achieve this: as addresses are
evicted the survivors absorb the whole rate and inherit exactly the traffic that
got the first ones blocked. Work spreads rather than queues — an address
mid-request is never handed out again, selection is least-recently-used rather
than round-robin, and nothing is issued before its own budget allows. Ceiling ≈
pool size × per-address rate.

**One spender at a time per machine.** The budgets above are enforced in memory,
per process. Two runs rotating over the same store therefore each believe they
are the only spender, charge every address twice its limit, and earn precisely
the block the budgets exist to prevent — a real hazard now that several projects
share one host and one store. So anything that spends the pool takes the
host-wide mutex first:

```python
from keel_crawler.proxy import harvest_lock

with harvest_lock() as got:      # blocks until the other run finishes
    ...                          # harvest_lock(wait=False) reports instead
```

It is keyed on the shared store's directory, not on the caller, so two different
consumers serialise instead of colliding.

**There is no cap on the pool.** `want` defaults to 0, meaning *keep every
address that answers*. Discarding a verified address makes no sense: throughput
is `live addresses x per-address budget`, so a cap on the pool is a cap on the
crawl. The real spend is `candidates` — how many are *tested* — not how many
pass. Set `want` to a number only when a small pool is genuinely wanted.

**It starts before the pool is full.** Verification used to be a blocking phase —
check every candidate, *then* begin — which left the caller idle for minutes and
got worse the more addresses were asked for, because the store hands out its
best-evidence addresses first and each extra one comes from a thinner part of the
queue. `build()` now returns as soon as `start_at` (default 10) addresses answer
and keeps filling to `want` in a background thread, adding each to rotation the
moment it passes. Throughput ramps instead of being paid up front, and an empty
pool that is still filling makes `acquire()` wait rather than declaring a dead
end.

Maintenance and inspection:

```bash
python -m keel_crawler.proxy sources          # which lists are reachable today
python -m keel_crawler.proxy refresh          # pull every list into the store
python -m keel_crawler.proxy check <url>      # verify against a real target
python -m keel_crawler.proxy stats            # counts by status
python -m keel_crawler.proxy prune            # force the ageing policy now
```

Measured 2026-09-02: of 600 sampled addresses 37 answered the target (6%), but
among those actually *alive* two thirds got through — the lists are stale, not
poisoned. A 37-address pool harvested 652 phrases while the host machine's own IP
was still refused.

## Use (Layer 3 — orchestration)

```python
from keel_crawler import HttpFetcher
from keel_crawler.orchestrate import CrawlSpec, run_batch, http_fetch_fn

def parse_broker(text, spec):
    return {"name": spec.metadata["name"], "chars": len(text)}   # host-owned schema

specs = [CrawlSpec(url=u, label="broker_review", metadata={"name": n}, parse=parse_broker)
         for u, n in targets]
jobs = run_batch(specs, fetch_fn=http_fetch_fn(HttpFetcher()))   # -> CrawlJob rows
```

## Use (Layer 4 — RSS)

```bash
python manage.py crawler_rss_sources sources.yaml [--prune]   # per-category watchlist file -> FeedSource rows
python manage.py crawler_rss_sources --export sources.yaml    # rows -> file, after an admin edit
python manage.py crawler_rss_poll [--category C]              # poll -> stage -> deterministic filter -> triage hook
python manage.py crawler_rss_digest --json d.json --md d.md   # waiting items as events, per category
python manage.py crawler_rss_mark verdicts.json               # an editor's selected/discarded/processed verdicts
```

- **Per-category watchlist.** `FeedSource.category` is the host's section (a topic slug); empty means a feed that
  serves every section. The file maps a category to its feeds (`url`, `name`, `weight`, `active`); `general` is the
  empty category. Categorised feeds are polled first, and an item an uncategorised feed staged first moves to the
  categorised feed that also carries it, so the specific category wins.
- **Events.** `rss.cluster.cluster_items` groups items whose headlines share enough tokens (numbers included) within
  a time window; `rss.digest.build_digest` clusters across all feeds and files each event under the category most of
  its categorised items carry.
- **Links** are stored without `utm_*` and click-id parameters, so they can be cited as they are.
- **Admin.** `rss.admin.FeedSourceAdmin` and `FeedItemCandidateAdmin` ship unregistered; a host registers them (and
  can set `category_choices` to turn the category into a select).

The LLM "is this newsworthy?" step is the host `triage_hook`
(`KEEL_CRAWLER["rss"]["triage_hook"]`, a dotted path) — that logic lives in
keel-content, not here. A host that selects in a writing session instead reads the
digest and applies its verdicts with `crawler_rss_mark`.

## Use (Layer 4b: TradingView ideas and price bars, no model)

Since v0.27.0. Three small stdlib modules for market commentary built from public
trading ideas, first used by forexsignally.com's daily market view:

```python
from keel_crawler.proxy.batch import fetch_many
from keel_crawler import tradingview as tv, quotes

feeds = fetch_many([tv.feed_url("FX:EURUSD")], accept=tv.looks_like_feed)
bars = fetch_many([quotes.chart_url("EURUSD=X")], accept=quotes.looks_like_chart)
ideas = tv.parse_feed(feeds[tv.feed_url("FX:EURUSD")] or "")
price = quotes.parse_chart(bars[quotes.chart_url("EURUSD=X")] or "")[-1][1]
reading = tv.read_idea(ideas[0].title, ideas[0].text, ref_price=price)
# reading.direction "long"/"short"/"", reading.timeframe "4h", reading.levels [...], reading.promo
```

- `proxy.batch.fetch_many`: a short URL list through the pool, under `harvest_lock()`, each
  URL retried on other addresses; `None` for a URL that never passed `accept`. Small pool
  defaults (8 wanted, 400 candidates, 24 workers) because each check is one `curl` process.
- `tradingview`: the symbol's RSS feed (about 30 newest ideas: id, title, link, author,
  time, text, the chart snapshot to hotlink with credit) and `read_idea`, which reads direction (title weighs three times the body, a
  side wins with twice the other's weight), timeframe, price levels within 3% of a reference
  price, which of those are targets, stops and entries (by the label before each number, a
  range's second number sharing the first one's role, "would invalidate" after it), the
  methods it names from a fixed vocabulary (`METHODS`), and whether the idea advertises a paid
  group.
- `quotes`: Yahoo Finance's keyless chart JSON as `[(utc time, close)]`.

The idea text is for reading, never for republishing: TradingView's House Rules ask for
permission and credit before reuse, and its Terms limit automated access. Publish your own
aggregates and link to the idea; fetch only through the pool, a few requests every few hours.

## Versioning

git-tag based, no PyPI. Tag `vX.Y.Z` must equal `pyproject` version; any `src/`
change must bump. Enforced by `.github/workflows/version-guard.yml`. Release with
`~/www/Keel/keel-kit/scripts/keel-release.sh <ver>`.
