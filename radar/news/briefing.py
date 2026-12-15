"""The morning briefing: collect, group, pre-rank, classify, select, remember, report.

Only collect and remember touch the outside world; every step between is a function of
its input and the model's answer. A model answer that is not the JSON asked for falls
back to a safe default with a warning on stderr: a headline stays a story of its own, a
story keeps its feed's region and wording.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .. import aisa
from . import memory, render, sources
from .sources import PUBLIC, REGIONS, Fetch, Headline, Story, collect

GROUP_CHUNK = 120
CLASSIFY_CHUNK = 25
# Haiku 5.5 reasons before it answers and the reasoning counts against max_tokens: a 120-headline
# group answer took 7,900 tokens, 3,200 characters of them the answer.
GROUP_MAX_TOKENS = 16000
CLASSIFY_MAX_TOKENS = 16000
DEDUPE_MAX_TOKENS = 8000
PRE_RANK_TOP = 60
PRE_RANK_PER_REGION = 12
MAX_LINKS = 3
SUMMARY_CHARS = 320
DEVELOPING_DAYS = 3
TIE_BREAK = ("tagesschau.de", "deutschlandfunk.de")

GROUP_SYSTEM = (
    "You group news headlines into stories for a German morning briefing. You get numbered `stories` "
    "(already formed, each a title and a summary) and numbered `headlines` (title and outlet). For each headline, "
    "say which story it reports on: the story's number when it is about the same event, or a short lowercase "
    "label for a new story when it matches none of them (give every headline about that new event the same "
    "label), or null when it is not news (a weather forecast, a horoscope, an advert, a live blog index, a "
    "podcast teaser). Same event means the same incident, decision or announcement, not the same topic.\n"
    "Answer with JSON only: an object from headline number to story number, label or null, "
    "e.g. {\"1\": 4, \"2\": \"bvg strike\", \"3\": null}."
)

CLASSIFY_SYSTEM = (
    "You edit a German morning news briefing with four regions, checked in this order: berlin (Berlin and its "
    "surroundings), deutschland (Germany), europa (Europe and the EU), welt (the rest of the world). Put each "
    "story in the first region where it happens or that it mainly affects; `hint` is where the feed filed it and "
    "is only a hint (a German minister speaking about Ukraine is europa; a vote in the Bundestag is deutschland).\n"
    "`hard` is true for politics, the economy, society and major incidents, false for sport, celebrities, TV and "
    "culture reviews, lifestyle and real-estate curiosities.\n"
    "Write `title_de`, a short German headline, and `summary_de`, two plain German sentences of at most 280 "
    "characters, from the given title and summary only (translate when they are English). Never write that "
    "details are missing, unknown or not given; when the source says little, write one sentence.\n"
    "`stored` lists stories of earlier briefings. `continues` is the id of the stored story this one continues "
    "(the same ongoing event), or null. When it continues one, `new_today` is one German line on what is new "
    "today, or \"\" when nothing is.\n"
    "Answer with JSON only, one object per story, in the same order: [{\"i\": 0, \"region\": \"berlin\", "
    "\"hard\": true, \"title_de\": \"...\", \"summary_de\": \"...\", \"continues\": null, \"new_today\": \"\"}, ...]"
)

DEDUPE_SYSTEM = (
    "You get numbered German news headlines. Find the ones that report the same event (the same incident, decision "
    "or announcement), however they are worded. Answer with JSON only: a list of groups, each the numbers of the "
    "headlines about one event, e.g. [[1, 7], [3, 4, 12]]. Leave out headlines that stand alone; answer [] when "
    "none repeat."
)


def _warn(msg: str) -> None:
    print(f"news: {msg}", file=sys.stderr)


def _json(answer: str, bracket: str):
    m = re.search(r"\{.*\}" if bracket == "{" else r"\[.*\]", answer, re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


def _story(key: str, members: list[Headline]) -> Story:
    hints = Counter(h.region_hint for h in members)
    lead = next((h for h in members if h.outlet in PUBLIC), members[0])
    s = Story(key=key, region_hint=min(hints, key=lambda r: (-hints[r], REGIONS.index(r))), title=lead.title,
              summary=lead.summary or next((h.summary for h in members if h.summary), ""), outlets=set(), links=[])
    for h in [lead, *members]:
        s.add(h)
    return s


def group(stories: list[Story], headlines: list[Headline], model: str, errors: list[str]) -> list[Story]:
    """Merges each headline into the story it reports on, or forms new stories from the ones that share a label."""
    stories = list(stories)
    new: dict[str, Story] = {}
    for start in range(0, len(headlines), GROUP_CHUNK):
        chunk = headlines[start:start + GROUP_CHUNK]
        user = json.dumps({"stories": [{"n": i + 1, "title": s.title, "summary": s.summary[:160]} for i, s in enumerate(stories)],
                           "headlines": [{"n": i + 1, "title": h.title, "outlet": h.outlet} for i, h in enumerate(chunk)]},
                          ensure_ascii=False)
        answer = _json(_ask(model, GROUP_SYSTEM, user, GROUP_MAX_TOKENS, errors), "{")
        if not isinstance(answer, dict):
            _warn(f"group: no usable answer for {len(chunk)} headlines; each stays a story of its own")
            answer = {}
        labels: dict[str, list[Headline]] = {}
        for i, h in enumerate(chunk):
            to = answer.get(str(i + 1), "")
            if to is None:
                continue
            if isinstance(to, int) and not isinstance(to, bool) and 1 <= to <= len(stories):
                stories[to - 1].add(h)
                continue
            label = " ".join(to.lower().split()) if isinstance(to, str) else ""
            label = label or f"\0{start + i}"          # unanswered: a story of its own
            if label in new:
                new[label].add(h)
            else:
                labels.setdefault(label, []).append(h)
        for label, members in labels.items():
            s = _story("group-" + hashlib.sha1(label.encode()).hexdigest()[:8], members)
            new[label] = s
            stories.append(s)
    return stories


def _ask(model: str, system: str, user: str, max_tokens: int, errors: list[str]) -> str:
    if not model:
        return ""
    try:
        return aisa.chat(model, system, user, max_tokens=max_tokens)
    except aisa.BillingError:
        return ""           # reported once, as render.WALLET_EMPTY
    except aisa.AisaError as exc:
        errors.append(str(exc)[:120])
        return ""


def rank(s: Story) -> tuple:
    return -s.n_outlets, not any(o in TIE_BREAK for o, _ in s.links)


def prerank(stories: list[Story], top: int = PRE_RANK_TOP, per_region: int = PRE_RANK_PER_REGION) -> list[Story]:
    ranked = sorted(stories, key=rank)
    keep = {id(s) for s in ranked[:top]}
    for r in REGIONS:
        keep |= {id(s) for s in [s for s in ranked if s.region_hint == r][:per_region]}
    return [s for s in ranked if id(s) in keep]


def parse_classify(answer, n: int, stored_ids: set[str]) -> dict[int, dict]:
    """The model's verdicts by story index, each checked; a bad field falls back with a warning."""
    out = {}
    for it in answer if isinstance(answer, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("i"), int) or not 0 <= it["i"] < n:
            continue
        v, bad = {}, []
        if it.get("region") in REGIONS:
            v["region"] = it["region"]
        else:
            bad.append("region")
        if isinstance(it.get("hard"), bool):
            v["hard"] = it["hard"]
        else:
            bad.append("hard")
        for k in ("title_de", "summary_de"):
            if isinstance(it.get(k), str) and it[k].strip():
                v[k] = " ".join(it[k].split())
            else:
                bad.append(k)
        c = it.get("continues")
        if c is None or c in stored_ids:
            v["continues"] = c
        else:
            bad.append("continues")
        v["new_today"] = " ".join(it["new_today"].split())[:200] if isinstance(it.get("new_today"), str) else ""
        if bad:
            _warn(f"classify: story {it['i']}: bad {', '.join(bad)}; kept the defaults")
        out[it["i"]] = v
    return out


def classify(stories: list[Story], stored: dict[str, memory.Stored], model: str, today: date, errors: list[str]) -> list[Story]:
    """The stories with their region, hard or soft, German wording and the stored story each continues."""
    past = [{"id": s.id, "date": s.last_seen, "title": s.title} for s in stored.values()]

    def ask(chunk: list[Story]) -> dict[int, dict]:
        user = json.dumps({"today": today.isoformat(), "stored": past,
                           "stories": [{"i": i, "hint": s.region_hint, "title": s.title, "summary": s.summary[:400],
                                        "outlets": s.n_outlets} for i, s in enumerate(chunk)]}, ensure_ascii=False)
        verdicts = parse_classify(_json(_ask(model, CLASSIFY_SYSTEM, user, CLASSIFY_MAX_TOKENS, errors), "["), len(chunk), set(stored))
        if len(verdicts) < len(chunk):
            _warn(f"classify: {len(chunk) - len(verdicts)} of {len(chunk)} stories without a verdict; kept their feed's region")
        return verdicts

    chunks = [stories[i:i + CLASSIFY_CHUNK] for i in range(0, len(stories), CLASSIFY_CHUNK)]
    out = []
    with ThreadPoolExecutor(4) as pool:
        for chunk, verdicts in zip(chunks, pool.map(ask, chunks)):
            for i, s in enumerate(chunk):
                v = verdicts.get(i, {})
                out.append(replace(s, region=v.get("region", s.region_hint), hard=v.get("hard", True), title=v.get("title_de", s.title),
                                   summary=clip(v.get("summary_de", s.summary)),
                                   continues=v.get("continues"), new_today=v.get("new_today", "") if v.get("continues") else ""))
    return out


def dedupe(stories: list[Story], model: str, per_region: int, errors: list[str]) -> list[Story]:
    """Merges the stories that report one event into the one with the most outlets. Kite files one event in
    several regions (IRIS-T for Ukraine under Germany and under Europe), and `twin_of` names only some."""
    ranked = sorted(stories, key=rank)
    shown = [s for r in REGIONS for s in [x for x in ranked if (x.region or x.region_hint) == r][:3 * per_region]]
    if len(shown) < 2:
        return stories
    user = json.dumps([{"n": i + 1, "title": s.title} for i, s in enumerate(shown)], ensure_ascii=False)
    answer = _json(_ask(model, DEDUPE_SYSTEM, user, DEDUPE_MAX_TOKENS, errors), "[")
    gone: set[int] = set()
    for g in answer if isinstance(answer, list) else []:
        numbers = {n for n in g if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(shown)} if isinstance(g, list) else set()
        members = sorted((shown[n - 1] for n in numbers if id(shown[n - 1]) not in gone), key=rank)
        if len(members) < 2:
            continue
        keep, *rest = members
        for s in rest:
            keep.merge(s)
            if not keep.continues and s.continues:
                keep.continues, keep.new_today = s.continues, s.new_today
            gone.add(id(s))
    return [s for s in stories if id(s) not in gone]


def clip(text: str, n: int = SUMMARY_CHARS) -> str:
    """At most n characters, ending at a sentence when one ends in the second half."""
    if len(text) <= n:
        return text
    cut = text[:n]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > n // 2 else cut.rsplit(" ", 1)[0] + " …"


def select(stories: list[Story], stored: dict[str, memory.Stored], today: date,
           per_region: int) -> tuple[dict[str, list[Story]], list[tuple[Story, int]]]:
    """Up to `per_region` hard-news stories a region, most outlets first, and the developing ones with their day number."""
    yesterday = (today - timedelta(days=1)).isoformat()
    regions: dict[str, list[Story]] = {r: [] for r in REGIONS}
    developing, taken = [], set()
    for s in sorted(stories, key=rank):
        if not s.hard:
            continue
        prior = stored.get(s.continues) if s.continues else None
        if prior:
            if prior.id in taken:
                continue
            taken.add(prior.id)
            earlier = prior.earlier_days(today)
            if earlier >= DEVELOPING_DAYS or (prior.top_on == yesterday and not s.new_today):
                developing.append((s, earlier + 1))
                continue
        bucket = regions[s.region or s.region_hint]
        if len(bucket) < per_region:
            bucket.append(s)
    return regions, developing


def links(s: Story) -> list[dict]:
    """At most MAX_LINKS, one per outlet, the public broadcasters first."""
    ordered = sorted(s.links, key=lambda x: PUBLIC.index(x[0]) if x[0] in PUBLIC else len(PUBLIC))
    return [{"outlet": o, "url": u} for o, u in ordered[:MAX_LINKS]]


def run(cfg: dict, state: Path, now: datetime | None = None, get: Fetch | None = None) -> dict:
    """One briefing: the report's JSON, with today's stories remembered in state/news.db."""
    nc = cfg["news"]
    now = now or datetime.now(timezone.utc)
    today = now.astimezone().date() if now.tzinfo else now.date()
    errors: list[str] = []
    got = collect(nc["sources"], now, nc["window_hours"], get or sources.fetch, nc.get("max_per_source"))
    conn = memory.connect(state)
    stored = memory.recent(conn, today, nc["keep_days"])
    grouped = group(got.stories, got.headlines, nc["model"], errors)
    candidates = prerank(grouped)
    ids = {s.key: memory.new_id(today, s.title) for s in candidates}
    chosen = dedupe(classify(candidates, stored, nc["model"], today, errors), nc["model"], nc["per_region"], errors)
    regions, developing = select(chosen, stored, today, nc["per_region"])

    def entry(s: Story) -> dict:
        return {"id": s.continues or ids[s.key], "title": s.title, "summary": s.summary, "outlets": s.n_outlets, "links": links(s)}

    report = {"date": today.isoformat(),
              "regions": {r: [entry(s) for s in regions[r]] for r in REGIONS},
              "developing": [{**entry(s), "day": day, "new": s.new_today} for s, day in developing],
              "notes": notes(got, now, errors, aisa.take_billing_error())}
    rows = [memory.Row(e["id"], r, e["title"], e["summary"], e["outlets"], [(x["outlet"], x["url"]) for x in e["links"]], True)
            for r in REGIONS for e in report["regions"][r]]
    rows += [memory.Row(e["id"], (s.region or s.region_hint), e["title"], e["summary"], e["outlets"],
                        [(x["outlet"], x["url"]) for x in e["links"]], False) for e, (s, _) in zip(report["developing"], developing)]
    memory.remember(conn, today, rows, nc["keep_days"])
    spent = aisa.take_chat_cost()
    if spent:
        report["cost_micros"] = spent
    return report


def notes(got, now: datetime, errors: list[str], wallet_empty: bool = False) -> list[str]:
    out = [render.WALLET_EMPTY] if wallet_empty else []
    if got.kite_down:
        out.append(render.KITE_DOWN)
    if got.failed:
        out.append("Nicht erreichbar: " + ", ".join(got.failed) + ".")
    if errors:
        out.append(f"Modell nicht erreichbar ({len(errors)}×): {errors[0]}")
    built = [s.built for s in got.stories if s.built]
    if built:
        oldest = min(built)
        out.append(f"Kite-Stand: {oldest:%d.%m. %H:%M} UTC, {round((now - oldest).total_seconds() / 3600)} Std. alt.")
    return out


def latest(reports: Path) -> tuple[dict, str] | None:
    """The newest briefing in a reports folder: (its JSON, its Markdown)."""
    files = sorted(reports.glob("news-*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files:
        md = f.with_suffix(".md")
        if md.exists():
            return json.loads(f.read_text()), md.read_text()
    return None


def cli(args, cfg: dict, state: Path) -> int:
    """`python -m radar news`: writes the .md and, beside it, the .json."""
    report = run(cfg, state)
    md = render.markdown(report)
    if args.out:
        Path(args.out).write_text(md)
        Path(args.out).with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps(report, ensure_ascii=False, indent=1) if args.json else md)
    return 0
