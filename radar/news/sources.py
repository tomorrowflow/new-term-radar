"""What the briefing reads, parsed at the boundary into Headlines and Stories.

A source in config `news.sources` has `name`, `format`, `url` and `region`. Its `format`
picks the parser in PARSERS. A parser reads the bytes `fetch` returns for the source and
nothing else, so a test hands it a fixture. Kite (Kagi News) gives Stories, clusters of
articles it already formed; every other format gives Headlines.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Literal
from urllib.parse import urlsplit

from .. import UA
from ..follow import _items as rss_items

Region = Literal["berlin", "deutschland", "europa", "welt"]
REGIONS: tuple[Region, ...] = ("berlin", "deutschland", "europa", "welt")
PUBLIC = ("tagesschau.de", "deutschlandfunk.de", "rbb24.de")     # first among a story's links, in this order
TIMEOUT = 30
WORKERS = 8
Fetch = Callable[..., bytes]     # (url) or (url, headers)


@dataclass(frozen=True)
class Headline:
    title: str
    url: str | None          # None for Google News, whose links are redirects
    outlet: str              # registrable domain, e.g. "rbb24.de"
    published: datetime      # UTC
    region_hint: Region
    source: str
    summary: str = ""
    also: tuple[str, ...] = ()   # the other outlets a Google News "Full Coverage" list names
    newsrooms: int = 0           # how many newsrooms NewsCatcher found carrying the story


@dataclass
class Story:
    key: str
    region_hint: Region
    title: str
    summary: str
    outlets: set[str]
    links: list[tuple[str, str]]     # (outlet, url)
    kite_category: str = ""
    counted: int = 0                 # a source's own count: Kite's outlets (its domain list can be one short), NewsCatcher's newsrooms
    built: datetime | None = None    # when Kite built the file this cluster is from
    region: Region | None = None
    hard: bool = True
    continues: str | None = None
    new_today: str = ""

    @property
    def n_outlets(self) -> int:
        return max(self.counted, len(self.outlets))

    def merge(self, other: Story) -> None:
        """Takes in a story the model found to report the same event."""
        self.outlets |= other.outlets
        self.counted = max(self.counted, other.counted)
        have = {o for o, _ in self.links}
        self.links += [(o, u) for o, u in other.links if o not in have]

    def add(self, h: Headline) -> None:
        self.outlets.update((h.outlet, *h.also))
        self.counted = max(self.counted, h.newsrooms)
        if h.url and h.outlet not in {o for o, _ in self.links}:
            self.links.append((h.outlet, h.url))


_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "or", "ne"}


def domain(url: str) -> str:
    """The registrable domain: www.rbb24.de -> rbb24.de, feeds.bbci.co.uk -> bbci.co.uk."""
    labels = (urlsplit(url if "//" in url else "//" + url).hostname or "").removeprefix("www.").split(".")
    keep = 3 if len(labels) > 2 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return ".".join(labels[-keep:])


def is_redirect(url: str) -> bool:
    return urlsplit(url).hostname == "news.google.com"


def _utc(d: datetime) -> datetime:
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


_CITATION = re.compile(r"\s*\[[^\[\]\s]+#\d+\]")


def kite(src: dict, fetch: Fetch) -> list[Story]:
    data = json.loads(fetch(src["url"]))
    built = datetime.fromtimestamp(data["timestamp"], timezone.utc)
    out = []
    for c in data["clusters"]:
        if c.get("twin_of"):          # the same story is the main cluster of another category
            continue
        articles = c.get("articles", [])
        links: dict[str, str] = {}
        for a in articles:
            if not is_redirect(a["link"]):      # about a quarter of Europe's articles link through Google News
                links.setdefault(domain(a["domain"]), a["link"])
        outlets = {domain(d["name"]) for d in c.get("domains", [])} | {domain(a["domain"]) for a in articles}
        out.append(Story(key=f"kite-{src['region']}-{c['cluster_number']}", region_hint=src["region"], title=c["title"].strip(),
                         summary=_CITATION.sub("", c.get("short_summary") or "").strip(), outlets=outlets,
                         links=list(links.items()), kite_category=c.get("category") or "",
                         counted=int(c.get("unique_domains") or 0), built=built))
    return out


RESSORT: dict[str, Region] = {"inland": "deutschland", "wirtschaft": "deutschland", "ausland": "welt"}


def tagesschau(src: dict, fetch: Fetch) -> list[Headline]:
    """api2u/news and api2u/homepage. A regional item's shareURL is the broadcaster's own page (rbb24.de)."""
    out = []
    for n in json.loads(fetch(src["url"]))["news"]:
        share, web = n.get("shareURL") or "", n.get("detailsweb") or ""
        url = share if share and domain(share) != "tagesschau.de" else web or share
        if not n.get("title") or not url or not n.get("date"):
            continue
        out.append(Headline(title=" ".join(n["title"].split()), url=url, outlet=domain(url),
                            published=_utc(datetime.fromisoformat(n["date"])),
                            region_hint=RESSORT.get(n.get("ressort") or "", src["region"]), source=src["name"],
                            summary=" ".join((n.get("firstSentence") or "").split())))
    return out


_FONT = re.compile(r"<font[^>]*>([^<]+)</font>")


def google_news(src: dict, fetch: Fetch) -> list[Headline]:
    """Google News RSS. A <source> names the outlet and its site; the "Full Coverage" list in
    <description> names the others only by their display name, mapped to a domain where this
    feed's own <source> tags pair the two."""
    items = ET.fromstring(fetch(src["url"])).findall("channel/item")
    sites = {}
    for it in items:
        s = it.find("source")
        if s is not None and s.text and s.get("url"):
            sites[s.text.strip()] = domain(s.get("url"))
    out = []
    for it in items:
        s = it.find("source")
        name = (s.text or "").strip() if s is not None else ""
        outlet = sites.get(name) or name.lower()
        title = " ".join((it.findtext("title") or "").split())
        if name and title.endswith(f" - {name}"):
            title = title[:-len(name) - 3]
        try:
            when = _utc(parsedate_to_datetime(it.findtext("pubDate") or ""))
        except (TypeError, ValueError):
            continue
        if not title or not outlet:
            continue
        also = dict.fromkeys(sites.get(n.strip(), n.strip().lower()) for n in _FONT.findall(unescape(it.findtext("description") or "")))
        out.append(Headline(title=title, url=None, outlet=outlet, published=when, region_hint=src["region"],
                            source=src["name"], also=tuple(o for o in also if o and o != outlet)))
    return out


def rss(src: dict, fetch: Fetch) -> list[Headline]:
    return [Headline(title=it["title"], url=it["url"], outlet=domain(it["url"]), published=_utc(it["when"]),
                     region_hint=src["region"], source=src["name"], summary=it["text"])
            for it in rss_items(fetch(src["url"])) if it["url"] and not is_redirect(it["url"])]


def newscatcher(src: dict, fetch: Fetch) -> list[Headline]:
    """NewsCatcher's search, one article a story (collapse=story) with the number of newsrooms that carry it.
    Without NEWSCATCHER_API_KEY the source gives nothing rather than failing the footer every morning."""
    key = os.environ.get("NEWSCATCHER_API_KEY", "").strip()
    if not key:
        return []
    out = []
    for r in json.loads(fetch(src["url"], {"x-api-key": key})).get("results", []):
        url = r.get("url") or ""
        if not r.get("title") or not url or not r.get("published_at"):
            continue
        out.append(Headline(title=" ".join(r["title"].split()), url=url, outlet=domain((r.get("source") or {}).get("domain") or url),
                            published=_utc(datetime.fromisoformat(r["published_at"])), region_hint=src["region"],
                            source=src["name"], summary=" ".join((r.get("summary") or r.get("snippet") or "").split()),
                            newsrooms=int((r.get("story") or {}).get("newsrooms") or 0)))
    return out


PARSERS: dict[str, Callable[[dict, Fetch], list[Headline] | list[Story]]] = {
    "kite": kite, "tagesschau": tagesschau, "google-news": google_news, "rss": rss, "newscatcher": newscatcher}


def fetch(url: str, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
        return res.read()


@dataclass
class Collected:
    stories: list[Story] = field(default_factory=list)
    headlines: list[Headline] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    kite_down: bool = False


def collect(sources: list[dict], now: datetime, window_hours: float, get: Fetch = fetch,
            max_per_source: int | None = None) -> Collected:
    """Every source, in parallel. A source that cannot be fetched or parsed is named in `failed`.
    Each source gives at most its `max_per_source` newest headlines: the grouping call costs per
    headline, and the two busiest Berlin feeds alone gave 190 a day."""
    def one(src: dict):
        return PARSERS[src["format"]](src, get)

    got = Collected()
    since = now - timedelta(hours=window_hours)
    with ThreadPoolExecutor(WORKERS) as pool:
        for src, future in [(s, pool.submit(one, s)) for s in sources]:
            try:
                items = future.result()
            except Exception:  # noqa: BLE001  a feed down or changed must not stop the briefing
                got.failed.append(src["name"])
                continue
            got.stories += [x for x in items if isinstance(x, Story)]
            fresh = sorted((x for x in items if isinstance(x, Headline) and x.published >= since),
                           key=lambda h: h.published, reverse=True)
            got.headlines += fresh[:max_per_source]
    kite_sources = [s["name"] for s in sources if s["format"] == "kite"]
    got.kite_down = bool(kite_sources) and set(kite_sources) <= set(got.failed)
    return got
