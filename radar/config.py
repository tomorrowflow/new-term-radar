"""config.json: what to watch. Copy config.example.json and edit it.

Everything has a default except the X accounts and the sitemaps, which only you can
choose. Secrets are never read from this file; they come from the environment. With no
config.json at all, the radar runs on the example it ships with (EXAMPLE) and says so.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import i18n, terms

# The repository's config.example.json, copied into the package so an installed radar
# (uvx, pip) runs without a clone. A test keeps the two files identical.
EXAMPLE = Path(__file__).with_name("config.example.json")
DEFAULT = Path("config.json")

DEFAULTS = {
    "lang": "en",
    "x_accounts": {"labs": [], "bloggers": []},
    "sitemaps": {},
    "topics": {},
    "known_terms": [],
    "stop_words": [],
    "judge": {"model": "gpt-4.1-mini", "min_score": 0.5},
    # docs/tech-radar.md: the model that sorts leads onto the self-hosted AI radar; gpt-4.1-mini missed MCP servers and protocols
    "techradar": {"model": "claude-haiku-5-5"},
    "breakout": {"window_days": 14, "min_stars": 300, "velocity_min": 200, "delta_min": 400, "categories": {
        "ai": {"topics": ["ai", "llm", "agents", "ai-agents", "ai-agent", "machine-learning", "deep-learning",
                          "generative-ai", "mcp", "rag"], "min_stars": 100, "velocity_min": 50, "delta_min": 100, "gain_min": 20},
        "self-hosted": {"topics": ["self-hosted", "selfhosted", "homelab", "self-hosting"],
                        "min_stars": 30, "velocity_min": 15, "delta_min": 40, "gain_min": 5}}},
    "new_sites": {"queries": {"ai": "%ai%"}, "weekday": 0, "window_days": 90, "min_etv": 1000, "min_keywords": 20,
                  "words": 10},
    "hn": {"min_points": 50, "show_min_points": 15, "window_hours": 48, "vocab_days": 60},
    "reddit": {"subreddits": ["LocalLLaMA", "singularity", "ClaudeAI", "OpenAI", "ChatGPT", "StableDiffusion", "comfyui",
                            "MachineLearning", "artificial", "selfhosted"],
               "vocab_days": 60},
    "follow": {"window_hours": 48, "vocab_days": 60, "sources": [
        {"name": "Simon Willison", "url": "https://simonwillison.net/atom/everything/", "role": "lead"},
        {"name": "Hugging Face blog", "url": "https://huggingface.co/blog/feed.xml", "role": "lead"},
        {"name": "Every Vibe Check", "url": "https://every.to/vibe-check/feed", "role": "lead"},
        {"name": "Latent Space / AINews", "url": "https://www.latent.space/feeds/all.xml", "role": "confirm"},
        {"name": "AI News Radar", "url": "https://raw.githubusercontent.com/LearnPrompt/ai-news-radar/master/data/feed-en.xml", "role": "confirm"},
        {"name": "follow-builders", "url": "https://raw.githubusercontent.com/zarazhangrui/follow-builders/main/feed-x.json",
         "format": "follow-builders", "role": "lead"},
        {"name": "Matthew Berman", "format": "youtube", "id": "UCawZsQWqfGSbCI5yjkdVkTA", "role": "lead"},
        {"name": "Theo", "format": "youtube", "id": "UCbRP3c757lWg9M-U7TyEkXA", "role": "lead"},
        {"name": "Cole Medin", "format": "youtube", "id": "UCMwVTLZIRRUyyVrkjDpn4pA", "role": "lead"},
        {"name": "Sam Witteveen", "format": "youtube", "id": "UC55ODQSvARtgSyc8ThfiepQ", "role": "lead"},
        {"name": "Matt Pocock", "format": "youtube", "id": "UCswG6FSbgZjbWtdf_hMLaow", "role": "confirm"}]},
    "youtube": {"window_days": 14, "ipv6": False, "channels": [{"name": "GitHub Awesome", "id": "UC9Rrud-8CaHokDtK9FszvRg"}]},
    "review": {"after_days": 14, "per_day": 5},
    "usecases": {"per_day": 5, "model": "claude-sonnet-4-6", "min_volume": 50, "trends_max": 10, "recheck_days": 3,
                 "location_code": 2840, "benchmark": "gpts", "min_daily": 300, "related": True, "related_geo": "US",
                 "country_trends": True, "country_min_volume": 1000, "country_max": 8},
    "competition": {"max_rows": 8, "weak_dr": 30, "location_code": 2840, "page_age": True},
    # for the keyword table's prioritize and watch rows (radar/wordage.py, markets.py, serpshape.py)
    "word_age": {"enabled": True, "time_range": "past_5_years", "new_days": 180},
    "markets": {"enabled": True, "codes": ["US", "DE", "FR", "JP"], "difficulty": True, "top_region": True, "locations": {}},
    "serp_shape": {"enabled": True, "location_code": 2840, "language_code": "en", "device": "desktop",
                   "platforms": ["github.com", "medium.com", "sites.google.com", "*.github.io", "reddit.com", "youtube.com", "wikipedia.org"]},
    # 0.7: your own rank and the twelve months (acted-on rows), the exact-match .com (prioritized rows),
    # and what AI answers recommend for ⑦'s asks (radar/yours.py, curve.py, dotcom.py, ai_answers.py)
    "yours": {"enabled": True, "domains": [], "days": 28},
    "year_curve": {"enabled": True},
    "dot_com": {"enabled": True, "max_rows": 8},
    "ai_answers": {"enabled": False, "engines": ["chatgpt"], "max_rows": 6, "prompt": "What is the best tool to {job}?",
                   "location_code": 2840, "language_code": "en"},
    "revenue": {"weekday": 0, "pages_growth": 3, "pages_new": 3, "min_revenue_usd": 500, "category": "", "max_leads": 10},
    "asks": {"extra_sources": ["x", "stackexchange", "freelancer"],
             "x_query": '("is there a tool" OR "is there an app" OR "any tool that" OR "looking for a tool" OR "wish there was an app")',
             "x_min_likes": 10, "stack_all": ["softwarerecs"], "max_age_days": 14, "stack_sites": ["stackoverflow", "superuser", "webapps"], "stack_titles": ["automate"],
             "freelancer_queries": ["automate", "automation", "scrape", "bulk", "data entry"],
             "weekday": 0, "time": "week", "min_score": 2, "model": "gpt-4.1-mini", "min_volume": 50, "max_leads": 12,
             "location_code": 2840, "patterns": [
                 '"is there an ai tool"', '"is there an ai that"', '"is there a tool that"', '"any ai tool for"',
                 '"looking for an ai tool"', '"i wish there was a tool"', '"is there a way to automatically"',
                 '"how do i automate"', '"tool that can automatically"', '"recommend an ai"', '"best ai tool for"',
                 '"ai tool that can"']},
    "pains": {"model": "gpt-4.1-mini", "extensions": 5, "review_pages": 2, "max_stars": 3, "reddit_time": "year", "videos": 3, "apps": 3,
              "reddit_queries": ["{k} alternative", "{k} frustrating", '"{k}" "doesn\'t work"', "{k} wish there was"]},
    "tutorials": {"max_leads": 3, "videos": 3, "model": "gpt-4.1-mini"},
    "sellers": {"weekday": 0, "platforms": ["stripe", "polar", "lemonsqueezy", "gumroad", "creem", "paddle", "dodo", "waffo"],
                "per_platform": 100,
                "max_leads": 12, "visits": True, "rank_max": 350, "max_visits": 300000, "pool": 60, "model": "gpt-4.1-mini"},
    "builders": {"weekday": 0, "platforms": ["lovable", "v0", "beehiiv"], "per_platform": 100, "rank_max": 350, "pool": 40,
                 "max_leads": 12},
    "feeds": {"enabled": ["producthunt", "hn", "openrouter", "appstore", "awesome", "taaft", "google_new", "trending", "rising"],   # civitai: anime checkpoints, mostly
              "weekly": ["google_new", "rising"], "weekday": 0, "max_per_feed": 10, "hn_points": 30,
              "app_genres": [6007, 6008, 6027, 6002],      # Productivity, Photo & Video, Graphics & Design, Utilities
              "awesome": ["https://raw.githubusercontent.com/punkpeye/awesome-mcp-servers/main/README.md"],
              "google_new": ["figma.com/community/plugin", "theresanaiforthat.com/ai/", "chromewebstore.google.com/detail"],
              "trending": ["douyin", "tiktok", "tiktok_tags", "reddit"],
              "seeds": ["ai generator", "ai detector", "ai converter", "ai maker", "ai checker", "ai editor", "ai translator", "ai agent"]},
    "money": {"weekday": 0, "portfolio_sites": 12, "max_dr": 60, "max_sisters": 30,
              "ad_terms": ["ai ppt", "claude skills", "mcp server", "claude powerpoint"]},
    "sidelights": {"names": 5, "whois_names": 2, "whois_days": 30, "products": 8, "min_volume": 50, "location_code": 2840},
    # docs/news.md: the morning briefing. Kite (Kagi News) is the backbone; the other feeds add outlets and the night.
    "news": {"model": "claude-haiku-5-5", "window_hours": 24, "max_per_source": 30, "per_region": 5, "keep_days": 14, "sources": [
        {"name": "Kite Berlin", "format": "kite", "url": "https://news.kagi.com/germany_%7C_berlin.json", "region": "berlin"},
        {"name": "Kite Deutschland", "format": "kite", "url": "https://news.kagi.com/germany.json", "region": "deutschland"},
        {"name": "Kite Europa", "format": "kite", "url": "https://news.kagi.com/europe.json", "region": "europa"},
        {"name": "Kite Welt", "format": "kite", "url": "https://news.kagi.com/world.json", "region": "welt"},
        {"name": "tagesschau Berlin", "format": "tagesschau", "url": "https://www.tagesschau.de/api2u/news/?regions=3", "region": "berlin"},
        # Kite has about five Berlin stories a day; one search a run, about 30 a month, needs NEWSCATCHER_API_KEY
        {"name": "NewsCatcher Berlin", "format": "newscatcher", "region": "berlin",
         "url": "https://api.newscatcherapi.com/news-api/search?q=Berlin&languages=de&countries=DE&search_window=1d&limit=30&collapse=story&min_newsrooms=3"},
        {"name": "tagesschau", "format": "tagesschau", "url": "https://www.tagesschau.de/api2u/homepage", "region": "deutschland"},
        {"name": "Google News", "format": "google-news", "url": "https://news.google.com/rss?hl=de&gl=DE&ceid=DE:de", "region": "deutschland"},
        {"name": "Google News Berlin", "format": "google-news",
         "url": "https://news.google.com/rss/headlines/section/geo/Berlin?hl=de&gl=DE&ceid=DE:de", "region": "berlin"},
        {"name": "Google News Welt", "format": "google-news",
         "url": "https://news.google.com/rss/headlines/section/topic/WORLD?hl=de&gl=DE&ceid=DE:de", "region": "welt"},
        {"name": "rbb24", "format": "rss", "url": "https://www.rbb24.de/aktuell/index.xml/feed=rss.xml", "region": "berlin"},
        {"name": "Tagesspiegel", "format": "rss", "url": "https://www.tagesspiegel.de/contentexport/feed/home", "region": "berlin"},
        {"name": "Berliner Zeitung", "format": "rss", "url": "https://www.berliner-zeitung.de/feed.xml", "region": "berlin"},
        {"name": "Morgenpost", "format": "rss", "url": "https://www.morgenpost.de/berlin/rss", "region": "berlin"},
        {"name": "DLF", "format": "rss", "url": "https://www.deutschlandfunk.de/nachrichten-100.rss", "region": "deutschland"},
        {"name": "Spiegel", "format": "rss", "url": "https://www.spiegel.de/schlagzeilen/index.rss", "region": "deutschland"},
        {"name": "Zeit", "format": "rss", "url": "https://newsfeed.zeit.de/index", "region": "deutschland"},
        {"name": "Euronews", "format": "rss", "url": "https://www.euronews.com/rss?level=theme&name=news", "region": "europa"},
        {"name": "Politico Europe", "format": "rss", "url": "https://www.politico.eu/feed/", "region": "europa"},
        {"name": "EUobserver", "format": "rss", "url": "https://euobserver.com/feed", "region": "europa"},
        {"name": "BBC", "format": "rss", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "region": "welt"},
        {"name": "Al Jazeera", "format": "rss", "url": "https://www.aljazeera.com/xml/rss/all.xml", "region": "welt"}]},
    "gsc": {},
}


def load(path: Path | None = None) -> dict:
    """`path`, or with None ./config.json, or the shipped example when there is none."""
    raw, base = _read(path)
    cfg = {}
    for k, default in DEFAULTS.items():
        v = raw.get(k, default)
        cfg[k] = {**default, **v} if isinstance(default, dict) and default and isinstance(v, dict) else v
    cfg["_dir"] = base
    i18n.set_lang(cfg["lang"])
    terms.add_stop(cfg["stop_words"])
    return cfg


def _read(path: Path | None) -> tuple[dict, Path]:
    """The raw settings and the directory files named in them are relative to. A path given
    must exist; only the default falls back to the example, with a note on stderr."""
    if path is None and not DEFAULT.exists():
        print(f"No config.json here: using the example list of X accounts and sitemaps that ships with "
              f"the radar. Write a config.json in {Path.cwd()} to use your own.", file=sys.stderr)
        return json.loads(EXAMPLE.read_text()), Path.cwd()
    path = path or DEFAULT
    if not path.exists():
        raise SystemExit(f"{path} not found: copy config.example.json to {path.name} and edit it")
    return json.loads(path.read_text()), path.resolve().parent


def known(cfg: dict, term: str) -> str:
    """The entry of known_terms that already covers this term, if any: what you have a
    page for, or never want reported."""
    for k in cfg["known_terms"]:
        k = k.lower()
        if k and (k in term or term in k):
            return k
    return ""
