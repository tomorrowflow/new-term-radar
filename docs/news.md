# News briefing

A German briefing each morning: the day's hard news in four regions, Berlin, Deutschland, Europa and Welt, at most five stories each. A story goes to exactly one region, the first of the four where it happens or that it mainly affects. Each story has a German headline, two German sentences and up to three links, tagesschau.de, deutschlandfunk.de and rbb24.de first. Stories that have run for days are listed under **Entwicklung** with their day number and what is new.

Code: `radar/news/`. Tests: `tests/test_news.py`, on trimmed copies of real feeds in `tests/fixtures/news/`.

```
python -m radar news --out reports/news-today.md        # writes news-today.md and news-today.json
python -m radar news --json                             # prints the JSON
```

## What it reads

| Source | Format | Regions | What it adds |
|---|---|---|---|
| Kite (Kagi News) | `kite` | one file per region | The backbone: stories already clustered, with the number of outlets. Built about 10:00 UTC, so at 05:30 it is about 19 hours old |
| tagesschau API | `tagesschau` | Berlin (`news/?regions=3`, rbb24 pages); the homepage by `ressort` | The public broadcasters' own pages and links |
| Google News | `google-news` | Deutschland, Berlin, Welt | Outlet counts, from each item's source and its "Full Coverage" list. No links: they are Google redirects |
| NewsCatcher | `newscatcher` | Berlin (`search?q=Berlin`, one article a story) | The number of newsrooms carrying each Berlin story (20 for the Rechnungshof report where our own count found 11), and Berlin stories the feeds miss. Needs `NEWSCATCHER_API_KEY`; without it the source is skipped. One call a run. Without a search term it returns large general stories, not the day's top ones, so the other regions stay with Kite and Google News |
| RSS | `rss` | rbb24, Tagesspiegel, Berliner Zeitung, Morgenpost; DLF, Spiegel, Zeit; Euronews, Politico Europe, EUobserver; BBC, Al Jazeera | The night since Kite was built, Berlin above all (Kite has about 5 Berlin stories) |

On 4 December 2026 the 21 default sources (before NewsCatcher) gave 38 Kite stories and 604 headlines from the last 24 hours.

A source that cannot be reached, or whose format changed, is left out and named in the footer. When no Kite file can be read, the model groups the other headlines by itself, and the report starts with "_Kite nicht erreichbar, eigene Gruppierung._".

## Pipeline

1. **Collect** every source in `news.sources` in parallel (30 s timeout). Headlines older than `window_hours` are dropped.
2. **Group**. The model reads the stories and the headlines, 120 headlines a call, and puts each headline into a story, into a new story, or aside as noise (weather, adverts). A story's outlets are Kite's, plus every headline's outlet, plus the outlets in Google News' coverage lists.
3. **Pre-rank** by the number of outlets: the top 60, and at least the top 12 of each region the feeds filed them under.
4. **Classify**, 25 stories a call. The model gives each story its region, hard or soft, a German headline and two German sentences, and the id of the earlier story it continues, with one line on what is new. The feed's region is only a hint. A field the model gets wrong falls back to the feed's own (region, wording) with a warning on stderr.
5. **Select**. Soft stories (sport, celebrities, TV and culture reviews, lifestyle, real-estate curiosities) stay out, however many outlets carry them: Kite counts 20 to 110 outlets for a big story, so a cup match or a TV show would otherwise take a slot most days. The rest are ranked by outlets; on a tie, a story with a tagesschau or DLF link wins. A story with one outlet comes in only when its region has fewer than five others.
6. **Remember** the reported stories in `state/news.db`, apart from `radar.db`. A story on its fourth day or later, and one that was in yesterday's top five with nothing new, goes to **Entwicklung**. `days` grows once a day, so running twice on one day changes nothing. Rows not seen for `keep_days` are deleted.
7. **Report** in Markdown and JSON: `{"date", "regions": {"berlin": [...], ...}, "developing": [...], "notes": [...]}`. The footer names the failed sources and how old Kite is. When the AIsa wallet is empty (HTTP 402), the first note is `render.WALLET_EMPTY`: the Markdown shows it under the heading, the teaser starts with it, and the footer does not repeat it.

## config.json

```json
"news": {"model": "claude-haiku-5-5", "window_hours": 24, "max_per_source": 30, "per_region": 5, "keep_days": 14,
         "sources": [{"name": "rbb24", "format": "rss", "url": "https://www.rbb24.de/aktuell/index.xml/feed=rss.xml", "region": "berlin"}]}
```

`sources` replaces the default list in `radar/config.py`; leave it out to keep the defaults. `region` is one of `berlin`, `deutschland`, `europa`, `welt`. With `model` empty, nothing is grouped or translated: each headline is a story of its own.

## Routes and schedule

| Route | Auth | What |
|---|---|---|
| `POST /jobs` `{"command": "news"}` | bearer | Runs the briefing now |
| `GET /news/latest` | bearer | The newest briefing: `report` (the JSON), `teaser` (one line per region with its top headline), `markdown` and `page` |
| `GET /news/<view-token>/` | `RADAR_VIEW_TOKEN` | The newest briefing as a plain page for a phone |

`RADAR_NEWS_AT=05:30` runs it each day at that time in the container's `TZ`, whether or not `RADAR_SCHEDULE` or `RADAR_DAILY_AT` is set.

## Cost

About eight model calls a run: one group call per 120 headlines (each source gives at most its 30 newest, about 400 a day, so 4 calls), one classify call per 25 pre-ranked stories (3), and one call that merges stories filed under two regions. The run on 2026-12-04 cost $0.31 and took 3 minutes, about $9 a month. Most of it is Haiku's reasoning, which counts as output: a group call reasons for about 6,000 tokens before its answer of about 1,000. gpt-4.1-mini costs a tenth but called 95 of 120 headlines noise in the same test, so Haiku stays. The feeds are free. tagesschau allows 60 calls an hour; a run makes 2.

## Licences

Kite's data is CC BY-NC 4.0, and the tagesschau API is for private use only. Both fit a briefing that one person reads on their own deployment. Do not publish the briefing or run it as a service for others.
