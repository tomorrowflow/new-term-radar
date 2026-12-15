import copy
import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from radar import aisa, config
from radar.news import briefing, memory, render, sources

FIX = Path(__file__).parent / "fixtures" / "news"
NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)     # 4 December in every zone from UTC-9 to UTC+13
TODAY = date(2026, 12, 4)
SOURCES = [
    {"name": "Kite Berlin", "format": "kite", "url": "kite/berlin", "region": "berlin"},
    {"name": "Kite Deutschland", "format": "kite", "url": "kite/germany", "region": "deutschland"},
    {"name": "Kite Europa", "format": "kite", "url": "kite/europe", "region": "europa"},
    {"name": "Kite Welt", "format": "kite", "url": "kite/world", "region": "welt"},
    {"name": "tagesschau Berlin", "format": "tagesschau", "url": "ts/berlin", "region": "berlin"},
    {"name": "tagesschau", "format": "tagesschau", "url": "ts/home", "region": "deutschland"},
    {"name": "Google News", "format": "google-news", "url": "gn/de", "region": "deutschland"},
    {"name": "Google News Berlin", "format": "google-news", "url": "gn/berlin", "region": "berlin"},
    {"name": "rbb24", "format": "rss", "url": "rss/rbb24", "region": "berlin"},
]
FILES = {"kite/berlin": "kite_berlin.json", "kite/germany": "kite_germany.json", "kite/europe": "kite_europe.json",
         "kite/world": "kite_world.json", "ts/berlin": "ts_berlin.json", "ts/home": "ts_home.json",
         "gn/de": "gn_de.xml", "gn/berlin": "gn_berlin.xml", "rss/rbb24": "rss_rbb24.xml"}


def fixture(url: str) -> bytes:
    return (FIX / FILES[url]).read_bytes()


def src(url: str) -> dict:
    return next(s for s in SOURCES if s["url"] == url)


def test_kite_gives_stories_without_twins_or_citation_marks():
    stories = sources.kite(src("kite/germany"), fixture)
    assert len(stories) == 4                      # cluster 6 is the twin of World's cluster 3
    pokal = next(s for s in stories if "DFB-Pokal" in s.title)
    assert pokal.region_hint == "deutschland" and pokal.kite_category == "Dfb-Pokal" and pokal.n_outlets == 40
    assert all("#" not in s.summary for s in stories)
    assert stories[0].built == datetime(2026, 12, 3, 10, 2, 35, tzinfo=timezone.utc)
    spain = sources.kite(src("kite/europe"), fixture)[0]
    assert spain.links == [] and "theguardian.com" in spain.outlets     # its articles link through Google News


def test_tagesschau_takes_the_broadcasters_own_page_and_maps_ressorts():
    berlin = sources.tagesschau(src("ts/berlin"), fixture)
    assert berlin[1].title == "Innenministerkonferenz: Obdachlose EU-Bürger schneller abschieben"
    assert berlin[1].outlet == "rbb24.de" and berlin[1].url.startswith("https://www.rbb24.de/politik/")
    assert berlin[1].published == datetime(2026, 12, 4, 7, 11, 35, tzinfo=timezone.utc)
    assert berlin[1].region_hint == "berlin" and berlin[1].summary.startswith("Die Innenminister")
    home = {h.title: h for h in sources.tagesschau(src("ts/home"), fixture)}
    assert home["Internationale Truppe in Gaza kurz vor erstem Einsatz"].region_hint == "welt"
    assert home["Warum die Ölpreise 2027 sinken könnten"].region_hint == "deutschland"
    assert home["Warum die Ölpreise 2027 sinken könnten"].outlet == "tagesschau.de"


def test_google_news_counts_outlets_but_gives_no_link():
    items = sources.google_news(src("gn/de"), fixture)
    first = items[0]
    assert first.title == "Vorgehen gegen russische Schattenflotte: Ahmetović will Bundestagsmandat prüfen"
    assert first.url is None and first.outlet == "taz.de"
    assert len(first.also) == 4 and "taz.de" not in first.also
    assert any(h.outlet == "t-online.de" for h in items)
    assert all(not h.title.endswith(("- taz.de", "- T-Online")) for h in items)


def test_rss_names_the_outlet_by_its_domain():
    items = sources.rss(src("rss/rbb24"), fixture)
    assert [h.outlet for h in items] == ["rbb24.de"] * 3
    assert items[0].summary == "Die Innenminister wollen stärker gegen Obdachlose aus EU-Ländern vorgehen."
    assert sources.domain("https://feeds.bbci.co.uk/news/world/rss.xml") == "bbci.co.uk"


def test_collect_keeps_the_last_day_and_names_a_failed_source():
    def get(url):
        if url == "gn/berlin":
            raise OSError("timed out")
        return fixture(url)
    got = sources.collect(SOURCES, NOW, 24, get)
    assert got.failed == ["Google News Berlin"] and not got.kite_down
    assert "Ein Artikel von vorgestern" not in {h.title for h in got.headlines}
    assert len(got.stories) == 5 + 4 + 2 + 3


# ---- the run, with the model stubbed ----------------------------------------------------

SOFT = ("Pokal", "Villa")


def fake_model(groups: dict[str, str] | None = None, continues: dict[str, tuple[str, str]] | None = None,
               same: tuple[tuple[str, ...], ...] = ()):
    """A stand-in for the model. `groups`: a word in a headline -> its new group's label. `continues`: a word in a
    story's title -> (stored id, what is new). `same`: sets of words, each naming stories that report one event."""
    calls = []

    def chat(model, system, user, max_tokens=1500):
        calls.append(system)
        data = json.loads(user)
        if system is briefing.DEDUPE_SYSTEM:
            return json.dumps([[h["n"] for h in data if any(w in h["title"] for w in words)] for words in same])
        if system is briefing.GROUP_SYSTEM:
            out = {}
            for h in data["headlines"]:
                out[str(h["n"])] = next((label for word, label in (groups or {}).items() if word in h["title"]), None)
            return json.dumps(out)
        out = []
        for s in data["stories"]:
            hit = next((v for word, v in (continues or {}).items() if word in s["title"]), (None, ""))
            out.append({"i": s["i"], "region": s["hint"], "hard": not any(w in s["title"] for w in SOFT),
                        "title_de": s["title"], "summary_de": "Zwei Sätze. Auf Deutsch.", "continues": hit[0], "new_today": hit[1]})
        return "Here you go:\n" + json.dumps(out)
    chat.calls = calls
    return chat


@pytest.fixture
def news_cfg():
    c = copy.deepcopy(config.DEFAULTS)
    c["news"]["sources"] = SOURCES
    return c


def run(cfg, state, get=fixture, now=NOW):
    report = briefing.run(cfg, state, now=now, get=get)
    return report, render.markdown(report)


def test_a_briefing_ranks_by_outlets_and_keeps_hard_news(news_cfg, tmp_path, monkeypatch):
    chat = fake_model(groups={"Obdachlos": "obdachlose eu-bürger", "obdachlos": "obdachlose eu-bürger"})
    monkeypatch.setattr(aisa, "chat", chat)
    report, md = run(news_cfg, tmp_path)

    assert md.startswith("# Nachrichten · Freitag, 4. Dezember 2026\n")
    assert [line for line in md.splitlines() if line.startswith("## ")] == ["## Berlin", "## Deutschland", "## Europa", "## Welt"]
    for region, stories in report["regions"].items():
        assert len(stories) <= 5
        assert [s["outlets"] for s in stories] == sorted((s["outlets"] for s in stories), reverse=True)
    titles = [s["title"] for r in report["regions"].values() for s in r]
    assert not any("Villa" in t for t in titles)                    # soft, 3 outlets
    assert not any("DFB-Pokal" in t for t in titles)                # soft, though 40 outlets carry it
    assert "news.google.com" not in md and "news.google.com" not in json.dumps(report)
    for s in (s for r in report["regions"].values() for s in r):
        public = [x["outlet"] in sources.PUBLIC for x in s["links"]]
        assert public == sorted(public, reverse=True) and len(s["links"]) <= 3
    obdach = next(s for s in report["regions"]["berlin"] if "Obdachlose" in s["title"])
    assert obdach["outlets"] >= 3 and obdach["links"][0]["outlet"] == "rbb24.de"
    assert "Kite-Stand: 03.12. 09:55 UTC, 24 Std. alt." in md
    assert "Kite nicht erreichbar" not in md
    assert sum(1 for s in chat.calls if s is briefing.CLASSIFY_SYSTEM) <= 2
    assert render.teaser(report).splitlines()[0] == "Berlin: " + report["regions"]["berlin"][0]["title"]


def test_kite_down_still_gives_a_briefing_from_our_own_groups(news_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(aisa, "chat", fake_model(groups={"Obdachlos": "obdachlose", "obdachlos": "obdachlose"}))

    def get(url):
        if url.startswith("kite/"):
            raise OSError("502 Bad Gateway")
        return fixture(url)
    report, md = run(news_cfg, tmp_path, get)
    assert md.splitlines()[2] == "_Kite nicht erreichbar, eigene Gruppierung._"
    assert any("Obdachlose" in s["title"] for s in report["regions"]["berlin"])
    assert "Nicht erreichbar: Kite Berlin, Kite Deutschland, Kite Europa, Kite Welt." in md


def test_garbage_from_the_model_still_writes_a_report(news_cfg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(aisa, "chat", lambda *a, **k: "I cannot help with that {not json")
    report, md = run(news_cfg, tmp_path)
    assert sum(len(r) for r in report["regions"].values()) > 0
    assert "## Welt" in md and "news: " in capsys.readouterr().err


def test_a_bad_field_falls_back_without_a_crash(capsys):
    answer = [{"i": 0, "region": "mars", "hard": "yes", "title_de": "T", "summary_de": "S", "continues": "nope", "new_today": 3},
              {"i": 7}, "junk"]
    v = briefing.parse_classify(answer, 2, {"abc"})
    assert v == {0: {"title_de": "T", "summary_de": "S", "new_today": ""}}
    assert "bad region, hard, continues" in capsys.readouterr().err


def seed(state: Path, rows: list[tuple]) -> None:
    conn = memory.connect(state)
    conn.executemany("INSERT INTO stories (id, region, title, summary, first_seen, last_seen, days, outlets, links, top_on) "
                     "VALUES (?, 'welt', ?, '', ?, ?, ?, 10, '[]', ?)", rows)
    conn.commit()


def days_of(state: Path, story_id: str) -> int:
    return sqlite3.connect(state / "news.db").execute("SELECT days FROM stories WHERE id = ?", (story_id,)).fetchone()[0]


def test_a_story_on_its_fourth_day_is_developing_and_a_rerun_changes_nothing(news_cfg, tmp_path, monkeypatch):
    seed(tmp_path, [("ukr1", "Russische Angriffe auf die Ukraine", "2026-12-01", "2026-12-03", 3, "2026-12-03")])
    monkeypatch.setattr(aisa, "chat", fake_model(continues={"Russian strikes kill 24": ("ukr1", "Deutsche Botschaft getroffen.")}))
    report, md = run(news_cfg, tmp_path)
    dev = report["developing"]
    assert [(d["id"], d["day"], d["new"]) for d in dev] == [("ukr1", 4, "Deutsche Botschaft getroffen.")]
    assert "## Entwicklung" in md and "· Tag 4: Deutsche Botschaft getroffen." in md
    assert not any(s["id"] == "ukr1" for r in report["regions"].values() for s in r)
    assert days_of(tmp_path, "ukr1") == 4

    again, md_again = run(news_cfg, tmp_path)
    assert days_of(tmp_path, "ukr1") == 4 and again == report and md_again == md
    count = sqlite3.connect(tmp_path / "news.db").execute("SELECT COUNT(*) FROM stories").fetchone()[0]
    run(news_cfg, tmp_path)
    assert sqlite3.connect(tmp_path / "news.db").execute("SELECT COUNT(*) FROM stories").fetchone()[0] == count


def test_yesterdays_top_story_with_nothing_new_moves_to_developing(news_cfg, tmp_path, monkeypatch):
    seed(tmp_path, [("nv1", "Nvidia-Anhörung im US-Senat", "2026-12-03", "2026-12-03", 1, "2026-12-03"),
                    ("old", "Längst vergessen", "2026-11-01", "2026-11-10", 2, None)])
    monkeypatch.setattr(aisa, "chat", fake_model(continues={"Nvidia lawyer": ("nv1", "")}))
    report, md = run(news_cfg, tmp_path)
    assert [(d["id"], d["day"]) for d in report["developing"]] == [("nv1", 2)]
    assert "· Tag 2" in md
    assert not any("Nvidia" in s["title"] for s in report["regions"]["welt"])
    assert "old" not in memory.recent(memory.connect(tmp_path), TODAY, 30)          # older than keep_days: gone


def test_the_command_line_writes_the_markdown_and_the_json_beside_it(tmp_path, monkeypatch):
    from radar import __main__ as cli
    (tmp_path / "config.json").write_text(json.dumps({"news": {"sources": SOURCES}}))
    monkeypatch.setattr(sources, "fetch", fixture)
    monkeypatch.setattr(aisa, "chat", fake_model())
    out = tmp_path / "reports" / "news-abc.md"
    out.parent.mkdir()
    assert cli.main(["news", "--config", str(tmp_path / "config.json"), "--state", str(tmp_path / "state"), "--out", str(out)]) == 0
    assert out.read_text().startswith("# Nachrichten · ")
    assert set(json.loads(out.with_suffix(".json").read_text())) >= {"date", "regions", "developing", "notes"}
    assert (tmp_path / "state" / "news.db").exists()


def test_a_model_that_spends_its_tokens_before_answering_is_named_in_the_report(news_cfg, tmp_path, monkeypatch):
    cut_off = {"choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": ""}}],
               "usage": {"prompt_tokens": 12000, "completion_tokens": 4000}}
    monkeypatch.setattr(aisa, "_post", lambda url, body, timeout: cut_off)
    report, _ = run(news_cfg, tmp_path)
    assert any("max_tokens" in n for n in report["notes"])
    assert report["cost_micros"] > 0


def test_one_event_filed_in_two_regions_is_reported_once_with_both_outlets(news_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(aisa, "chat", fake_model(same=(("Siegmund", "Nvidia"),)))
    report, _ = run(news_cfg, tmp_path)
    titles = [s["title"] for r in report["regions"].values() for s in r]
    assert any("Nvidia" in t for t in titles) and not any("Siegmund" in t for t in titles)
    merged = next(s for r in report["regions"].values() for s in r if "Nvidia" in s["title"])
    assert merged["outlets"] >= 55 and merged["links"][0]["outlet"] == "deutschlandfunk.de"


def test_a_long_summary_ends_at_a_sentence():
    text = "Erster Satz über das Ereignis, der eine ganze Weile weitergeht und Einzelheiten nennt. " * 3 + "Rest"
    clipped = briefing.clip(text, 200)
    assert len(clipped) <= 200 and clipped.endswith("nennt.")
    assert briefing.clip("kurz.", 200) == "kurz."


def test_a_busy_feed_gives_only_its_newest_headlines():
    got = sources.collect([src("gn/berlin")], NOW, 24 * 30, fixture, max_per_source=3)
    assert len(got.headlines) == 3
    everything = sources.collect([src("gn/berlin")], NOW, 24 * 30, fixture)
    assert {h.title for h in got.headlines} == {h.title for h in sorted(everything.headlines, key=lambda h: h.published)[-3:]}


NEWSCATCHER = {"name": "NewsCatcher Berlin", "format": "newscatcher", "url": "nc/berlin", "region": "berlin"}


def test_newscatcher_gives_each_story_its_newsroom_count_and_sends_the_key(monkeypatch):
    monkeypatch.setenv("NEWSCATCHER_API_KEY", "k" * 40)
    sent = []

    def get(url, headers=None):
        sent.append(headers)
        return (FIX / "newscatcher_berlin.json").read_bytes()
    got = sources.collect([NEWSCATCHER], NOW, 24 * 30, get)
    audit = next(h for h in got.headlines if "Rechnungshof" in h.title)
    assert audit.newsrooms == 20 and audit.outlet == "hna.de" and audit.url.startswith("https://www.hna.de/")
    assert sent == [{"x-api-key": "k" * 40}]
    story = briefing._story("x", [audit])
    assert story.n_outlets == 20


def test_without_a_newscatcher_key_the_source_is_quiet(monkeypatch):
    monkeypatch.delenv("NEWSCATCHER_API_KEY", raising=False)
    got = sources.collect([NEWSCATCHER], NOW, 24, lambda url, headers=None: b"must not be fetched")
    assert got.headlines == [] and got.failed == []


def _wallet_empty(*a, **k):
    raise aisa.BillingError("AIsa wallet empty")


def test_an_empty_wallet_leads_the_notes_the_page_and_the_teaser(news_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(aisa, "chat", _wallet_empty)
    monkeypatch.setattr(aisa, "_BILLING_ERROR", True)
    report, md = run(news_cfg, tmp_path)
    assert report["notes"][0] == render.WALLET_EMPTY
    assert not any("Modell nicht erreichbar" in n for n in report["notes"])
    assert md.splitlines()[2] == render.WALLET_EMPTY and md.count(render.WALLET_EMPTY) == 1
    assert render.teaser(report).splitlines()[0] == render.WALLET_EMPTY


def test_without_an_empty_wallet_nothing_is_flagged(news_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(aisa, "chat", fake_model())
    report, md = run(news_cfg, tmp_path)
    assert render.WALLET_EMPTY not in report["notes"] + [md, render.teaser(report)]
