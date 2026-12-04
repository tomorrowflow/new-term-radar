"""Two Thoughtworks-style technology radars drawn from what the radar kept, for the
build-your-own-radar page (docs/tech-radar.md).

  self-hosted-ai  open-weight models, self-hostable software and the techniques around them.
                  A small model sorts each lead once (relevant? which quadrant?); the ring comes
                  from the evidence in radar.db. Adopt is set only by a person, through mark().
  ai-keywords     the keyword table's rows by what the thing makes, ringed by its decision.

An edition is an ISO week. Building again in the same week replaces that week's edition, and
a blip's movement is its ring against the latest earlier edition. Each edition is written as
BYOR's JSON (name, ring, quadrant, isNew, status, description) to state/radar/.
"""
from __future__ import annotations

import html
import json
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from . import aisa, store

RADARS = {
    "self-hosted-ai": {
        "title": "Self-hosted AI",
        "quadrants": ["Models", "Platforms & Runtimes", "Tools & Apps", "Techniques & Standards"],
        "rings": ["Adopt", "Trial", "Assess", "Hold"],
    },
    "ai-keywords": {
        "title": "AI keywords",
        "quadrants": ["Video", "Voice & Audio", "Image & 3D", "Text & Code"],
        "rings": ["Prioritize", "Watch", "Early", "Skip"],
    },
}
SELF_HOSTED, KEYWORDS = "self-hosted-ai", "ai-keywords"
MARKS = {"adopt": "Adopt", "hold": "Hold", "drop": None}   # what a person can say about a term; "auto" clears it

LENS_DAYS = 60          # leads seen this recently get sorted by the model
ASSESS_DAYS = 21        # a one-source lead stays in Assess this long after it was last seen
TRIAL_SPAN_DAYS = 7     # seen on days this far apart counts as a second confirmation
FADED_DAYS = 30         # a Trial blip not seen for this long moves out to Hold
HOLD_DAYS = 60          # and leaves the radar this long after it was last seen
KEYWORD_DAYS = 30       # report files this recent feed the keyword radar
PER_QUADRANT = 25
CHUNK = 25
WORKERS = 4
NOT_BLIPS = {"usecase", "cosearch"}   # generic search terms behind a name, not things
FORMAT_QUADRANT = {"video": "Video", "voice": "Voice & Audio", "image": "Image & 3D", "text": "Text & Code"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS blips (
  term        TEXT PRIMARY KEY,
  relevant    INTEGER NOT NULL,
  quadrant    TEXT,
  self_hosted INTEGER,
  description TEXT,
  judged_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS radar_marks (
  term     TEXT PRIMARY KEY,
  ring     TEXT,
  quadrant TEXT,
  note     TEXT,
  at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS radar_editions (
  edition     TEXT NOT NULL,
  radar       TEXT NOT NULL,
  term        TEXT NOT NULL,
  quadrant    TEXT NOT NULL,
  ring        TEXT NOT NULL,
  status      TEXT NOT NULL,
  description TEXT NOT NULL,
  PRIMARY KEY (edition, radar, term)
);
"""

LENS_SYSTEM = (
    "You sort terms for a technology radar for a team that runs its own AI stack: open-weight models on its own "
    "GPUs, self-hosted AI software, local agents and AI developer tools. Each term is a name a news radar picked "
    "up; `examples` are where it appeared. For each term answer:\n"
    "- `relevant`: true only when the term is ABOUT AI (machine learning, LLMs, generative models, agents) AND the "
    "team could run it on its own machines or apply it: an open-weight model or a quantised build of one, "
    "open-source AI software, an AI developer tool or agent framework that runs locally, an MCP server, inference "
    "or GPU tooling, AI hardware, an AI protocol, technique or method. false for: software that is not about AI, "
    "even when it is open source (databases, clipboard managers, emulators, game ports, media players, scrapers, "
    "office tools); models available only through a vendor's API or app (GPT, Gemini, Claude and other closed "
    "models); closed apps and SaaS; games, media, people, companies, deals, benchmarks and leaderboards; generic "
    "words; and any term you cannot place from the examples.\n"
    "- `quadrant`, when relevant: one of \"Models\" (models and their weights or quantised builds), "
    "\"Platforms & Runtimes\" (inference servers, runtimes, vector stores, serving and hosting, GPUs and AI "
    "hardware), \"Tools & Apps\" (AI applications, agents, coding agents, MCP servers, AI libraries), "
    "\"Techniques & Standards\" (AI protocols, methods, patterns, architectures, training and quantisation "
    "techniques).\n"
    "- `self_hosted`: true when it runs on the team's own machines (open weights, open source, local).\n"
    "- `description`: one plain sentence, at most 20 words, saying what it is, from the examples only.\n"
    "Answer with JSON only, one object per term, in the same order: "
    "[{\"i\": 0, \"relevant\": true, \"quadrant\": \"Models\", \"self_hosted\": true, \"description\": \"...\"}, ...]"
)


def connect(state: Path) -> sqlite3.Connection:
    conn = store.connect(state)
    conn.executescript(SCHEMA)
    return conn


def edition_of(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def _norm(term: str) -> str:
    return " ".join(term.lower().split())


def _days(a: str, b: date) -> int:
    return (b - date.fromisoformat(a)).days


# ---- the lens ------------------------------------------------------------------------------

def parse_lens(answer: str, n: int) -> dict[int, dict]:
    m = re.search(r"\[.*\]", answer, re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except ValueError:
        return {}
    quadrants = RADARS[SELF_HOSTED]["quadrants"]
    out = {}
    for it in items if isinstance(items, list) else []:
        try:
            i = int(it["i"])
        except (KeyError, TypeError, ValueError):
            continue
        quadrant, local = it.get("quadrant"), it.get("self_hosted") is True
        relevant = it.get("relevant") is True and quadrant in quadrants and (local or quadrant == "Techniques & Standards")
        if 0 <= i < n:
            out[i] = {"relevant": relevant, "quadrant": quadrant if relevant else None, "self_hosted": local, "description": str(it.get("description") or "")[:200]}
    return out


def unjudged(conn: sqlite3.Connection, today: date, min_named: float) -> list[dict]:
    since = (today - timedelta(days=LENS_DAYS)).isoformat()
    rows = conn.execute("SELECT term, signals, notes, named, links FROM leads WHERE last_seen >= ? "
                        "AND term NOT IN (SELECT term FROM blips) ORDER BY last_seen DESC, term", (since,)).fetchall()
    out = []
    for term, signals, notes, named, links in rows:
        if not set(json.loads(signals)) - NOT_BLIPS or (named is not None and named < min_named):
            continue
        examples = json.loads(notes)[-2:] + [x["text"] for x in json.loads(links)[:2]]
        out.append({"term": term, "examples": [e[:160] for e in examples]})
    return out


def lens(conn: sqlite3.Connection, model: str, today: date, min_named: float = 0.5) -> dict:
    """Sorts the leads the model has not seen yet. Returns {"judged": n} or {"error": ...}."""
    todo = unjudged(conn, today, min_named)
    if not model:
        return {"judged": 0, "pending": len(todo), "skipped": True}
    def ask(chunk: list[dict]) -> dict[int, dict]:
        user = json.dumps([{"i": i, "term": r["term"], "examples": r["examples"]} for i, r in enumerate(chunk)], ensure_ascii=False)
        return parse_lens(aisa.chat(model, LENS_SYSTEM, user, max_tokens=4000), len(chunk))

    judged, error = 0, None
    chunks = [todo[i:i + CHUNK] for i in range(0, len(todo), CHUNK)]
    with ThreadPoolExecutor(WORKERS) as pool:       # a first run sorts weeks of leads; one call takes 20-60 s
        for chunk, future in [(c, pool.submit(ask, c)) for c in chunks]:
            try:
                answers = future.result()
            except aisa.AisaError as exc:
                error = str(exc)[:160]
                continue
            for i, a in answers.items():
                conn.execute("INSERT OR REPLACE INTO blips (term, relevant, quadrant, self_hosted, description, judged_at) VALUES (?,?,?,?,?,?)",
                             (chunk[i]["term"], int(a["relevant"]), a["quadrant"], int(a["self_hosted"]), a["description"], today.isoformat()))
            conn.commit()
            judged += len(answers)
    spent = aisa.take_chat_cost()
    return {"judged": judged, **({"error": error} if error else {}), **({"cost_micros": spent} if spent else {})}


# ---- rings -------------------------------------------------------------------------------

def family(signal: str) -> str:
    return "feed" if signal in ("feed", "feeds") else signal


def evidence_ring(signals: list[str], first_seen: str, last_seen: str, verdict: str | None,
                  was_trial: bool, today: date) -> str | None:
    """The ring a lead's evidence puts it in, or None when it is off the radar."""
    idle = _days(last_seen, today)
    if idle > HOLD_DAYS:
        return None
    if verdict == "miss" or (was_trial and idle > FADED_DAYS):
        return "Hold"
    families = {family(s) for s in signals} - NOT_BLIPS
    if len(families) >= 2 or _days(first_seen, date.fromisoformat(last_seen)) >= TRIAL_SPAN_DAYS or verdict == "hit":
        return "Trial"
    return "Assess" if idle <= ASSESS_DAYS else None


def _a(url: str, text: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">{html.escape(text)}</a>'


def _links(term: str, lead: dict | None, urls: list[str] = ()) -> str:
    """Where to read about a term: its own site and repo, the posts it was seen in, then a web search."""
    out, seen = [], set()

    def add(url: str, text: str) -> None:
        if url and url.startswith("http") and url not in seen and len(out) < 5:
            seen.add(url)
            out.append(_a(url, text))
    for url in urls:
        add(url, urlparse(url).netloc.removeprefix("www."))
    if lead and lead.get("repo"):
        add(f"https://github.com/{lead['repo']}", f"GitHub: {lead['repo']}")
    for x in (lead or {}).get("links", [])[:3]:
        add(x["url"], f"{x['by']}: {x['text'][:80]}")
    q = quote_plus(term)
    out.append(_a(f"https://www.google.com/search?q={q}", "Google"))
    out.append(_a(f"https://trends.google.com/trends/explore?date=today%203-m&q={q}", "Trends"))
    return " · ".join(out)


def _description(lead: dict | None, what: str, note: str = "", term: str = "") -> str:
    parts = [html.escape(what)] if what else []
    if note:
        parts.append(f"<em>{html.escape(note)}</em>")
    if lead:
        seen = f"Seen {lead['first_seen']}" + (f" to {lead['last_seen']}" if lead["last_seen"] != lead["first_seen"] else "")
        parts.append(f"{seen} on {', '.join(sorted({family(s) for s in lead['signals']} - NOT_BLIPS))}.")
        if lead.get("verdict"):
            parts.append(f"Search trend 14 days later: {lead['verdict']}.")
        if lead["notes"] and not what:
            parts.append(html.escape(lead["notes"][-1]))
    parts.append(_links(term or (lead or {}).get("term", ""), lead))
    return "<br>".join(parts)


def _ever_trial(conn: sqlite3.Connection, before: str) -> set[str]:
    return {t for (t,) in conn.execute("SELECT DISTINCT term FROM radar_editions WHERE radar = ? AND edition < ? "
                                       "AND ring IN ('Trial', 'Adopt')", (SELF_HOSTED, before))}


def self_hosted_blips(conn: sqlite3.Connection, today: date) -> list[dict]:
    edition = edition_of(today)
    was_trial = _ever_trial(conn, edition)
    marks = {t: (ring, q, note) for t, ring, q, note in conn.execute("SELECT term, ring, quadrant, note FROM radar_marks")}
    lens_rows = {t: (q, d) for t, q, d in conn.execute("SELECT term, quadrant, description FROM blips WHERE relevant = 1")}
    dropped = {_squash(t) for t, (ring, _, _) in marks.items() if ring is None}
    out = []
    for term in sorted(set(lens_rows) | set(marks)):
        if _squash(term) in dropped:
            continue
        lead = store.find(conn, term)
        quadrant, what = lens_rows.get(term, (None, ""))
        mark = marks.get(term)
        if mark:
            ring, mark_quadrant, note = mark
            if ring is None:
                continue
            quadrant = mark_quadrant or quadrant
        else:
            ring, note = (evidence_ring(lead["signals"], lead["first_seen"], lead["last_seen"], lead["verdict"],
                                        term in was_trial, today) if lead else None), ""
        if ring and quadrant:
            score = (len({family(s) for s in lead["signals"]} - NOT_BLIPS), lead["last_seen"]) if lead else (99, "9999")
            out.append({"term": term, "quadrant": quadrant, "ring": ring, "score": score, "marked": bool(mark),
                        "description": _description(lead, what, note, term)})
    return _one_per_spelling(out, RADARS[SELF_HOSTED]["rings"])


def _squash(term: str) -> str:
    return re.sub(r"[\s\-_.]", "", term.lower())


def _one_per_spelling(blips: list[dict], rings: list[str]) -> list[dict]:
    """Leads that differ only in spaces, dashes, dots or underscores ("magi 2", "magi-2") are one blip:
    the one a person marked, else the one in the innermost ring, else the best confirmed."""
    best: dict[str, dict] = {}
    for b in blips:
        key, old = _squash(b["term"]), best.get(_squash(b["term"]))
        rank = (b["marked"], -rings.index(b["ring"]), b["score"])
        if old is None or rank > (old["marked"], -rings.index(old["ring"]), old["score"]):
            best[key] = b
    return list(best.values())


def _report_rows(reports: Path, today: date) -> list[tuple[dict, dict]]:
    """(keyword row, the report's lead the row belongs to) from the daily reports of the last KEYWORD_DAYS days,
    oldest first. A generic row belongs to the first name it was searched with."""
    since = datetime.combine(today - timedelta(days=KEYWORD_DAYS), datetime.min.time(), timezone.utc).timestamp()
    files = sorted((f for f in reports.glob("daily-*.json") if f.stat().st_mtime >= since), key=lambda f: f.stat().st_mtime)
    out = []
    for f in files:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        leads = {_norm(x["term"]): x for x in data.get("leads", []) if x.get("term")}
        for row in (data.get("keywords") or {}).get("rows", []):
            if row.get("phrase") and row.get("decision"):
                owner = _norm(row.get("term") if row.get("kind") == "name" else (row.get("names") or [row.get("term") or ""])[0])
                out.append((row, leads.get(owner) or {"term": owner}))
    return out


def keyword_ring(row: dict) -> str:
    decision = row["decision"].split()[0]
    if decision == "prioritize":
        return "Prioritize"
    if decision == "skip":
        return "Skip"
    return "Early" if row.get("no_data") or row.get("per_day") is None else "Watch"


def _what(conn: sqlite3.Connection | None, lead: dict) -> str:
    """One line on what the name is: the lens's answer, else the report's first example."""
    if conn:
        hit = conn.execute("SELECT description FROM blips WHERE term = ? AND description != ''", (lead["term"],)).fetchone()
        if hit:
            return hit[0]
    about = [a for a in lead.get("about") or [] if not a.startswith("http")]
    return (about or lead.get("examples") or [""])[0][:160]


def _searches(row: dict) -> str:
    bits = []
    if row.get("per_day") is not None:
        bits.append(f"about {round(row['per_day']):,} searches a day")
    if row.get("volume"):
        bits.append(f"{round(row['volume']):,} a month ({row.get('month', '')})")
    if row.get("now"):
        bits.append(str(row["now"]) + (f" since {row['started']}" if row.get("started") else ""))
    if row.get("peak_day"):
        bits.append(f"peak {row['peak_day']}")
    first = (row.get("age") or {}).get("first_seen")
    if first:
        bits.append(f"first searched {first}" + (" (new)" if row.get("is_new") else ""))
    region = ((row.get("markets") or {}).get("top_region") or {}).get("name")
    if region:
        bits.append(f"most interest in {region}")
    if row.get("no_data"):
        bits.append("no Trends data yet")
    return " · ".join(bits)


def _page_one(row: dict) -> tuple[str, list[str]]:
    comp = row.get("competition") or {}
    if not comp.get("verdict"):
        return "", []
    text = f"Page one: {comp['verdict']}" + (f", keyword difficulty {comp['kd']}" if comp.get("kd") is not None else "")
    urls = [r["url"] for r in comp.get("results") or [] if "google.com/goto" not in r.get("url", "")]
    return text + ".", urls[:2]


def keyword_blips(reports: Path, today: date, conn: sqlite3.Connection | None = None) -> list[dict]:
    latest: dict[str, dict] = {}
    for row, lead in _report_rows(reports, today):
        phrase = _norm(row["phrase"])
        generic = row.get("kind") == "generic"
        what = html.escape(row.get("evidence") or f"Searched with {lead['term']}") if generic else html.escape(_what(conn, lead))
        page_one, top = _page_one(row)
        decision = f"Decision: <strong>{html.escape(row['decision'])}</strong>" + (" · carries a brand" if row.get("brand") else "")
        stored = store.find(conn, lead["term"]) if conn else None
        own = [a for a in lead.get("about") or [] if a.startswith("http")] + [p["url"] for p in lead.get("posts") or [] if p.get("url")]
        parts = [what, html.escape(_searches(row)), html.escape(page_one), decision,
                 _links(row["phrase"], None if generic else stored, ([] if generic else own) + top)]
        latest[phrase] = {"term": phrase, "quadrant": FORMAT_QUADRANT.get(lead.get("format") or "text", "Text & Code"),
                          "ring": keyword_ring(row), "score": (row.get("per_day") or 0, ""),
                          "description": "<br>".join(p for p in parts if p)}
    return list(latest.values())


# ---- editions ------------------------------------------------------------------------------

def _cap(blips: list[dict], rings: list[str]) -> list[dict]:
    """At most PER_QUADRANT blips a quadrant: inner rings first, then the strongest evidence."""
    out = []
    for q in {b["quadrant"] for b in blips}:
        mine = [b for b in blips if b["quadrant"] == q]
        adopted = [b for b in mine if b["ring"] == rings[0]]
        rest = sorted((b for b in mine if b["ring"] != rings[0]), key=lambda b: b["score"], reverse=True)
        rest.sort(key=lambda b: rings.index(b["ring"]))     # stable: strongest first within each ring
        out += adopted + rest[:max(0, PER_QUADRANT - len(adopted))]
    return out


def movement(ring: str, before: str | None, rings: list[str]) -> str:
    if before is None:
        return "New"
    if before not in rings or rings.index(ring) == rings.index(before):
        return "No Change"
    return "Moved In" if rings.index(ring) < rings.index(before) else "Moved Out"


def build(conn: sqlite3.Connection, state: Path, radar: str, blips: list[dict], today: date) -> dict:
    """Writes this week's edition of one radar to radar.db and to state/radar/. Idempotent within a week."""
    spec, edition = RADARS[radar], edition_of(today)
    prev = conn.execute("SELECT max(edition) FROM radar_editions WHERE radar = ? AND edition < ?", (radar, edition)).fetchone()[0]
    before = dict(conn.execute("SELECT term, ring FROM radar_editions WHERE radar = ? AND edition = ?", (radar, prev))) if prev else {}
    kept = _cap(blips, spec["rings"])
    for b in kept:
        b["status"] = movement(b["ring"], before.get(b["term"]), spec["rings"])
    conn.execute("DELETE FROM radar_editions WHERE radar = ? AND edition = ?", (radar, edition))
    conn.executemany("INSERT INTO radar_editions (edition, radar, term, quadrant, ring, status, description) VALUES (?,?,?,?,?,?,?)",
                     [(edition, radar, b["term"], b["quadrant"], b["ring"], b["status"], b["description"]) for b in kept])
    conn.commit()
    write_json(state, radar, edition)
    gone = sorted(set(before) - {b["term"] for b in kept})
    return {"radar": radar, "edition": edition, "previous": prev, "blips": len(kept), "left": gone,
            "by_ring": {r: sum(1 for b in kept if b["ring"] == r) for r in spec["rings"]}}


def edition_rows(conn: sqlite3.Connection, radar: str, edition: str | None = None) -> tuple[str | None, list[dict]]:
    edition = edition or conn.execute("SELECT max(edition) FROM radar_editions WHERE radar = ?", (radar,)).fetchone()[0]
    rows = conn.execute("SELECT term, quadrant, ring, status, description FROM radar_editions WHERE radar = ? AND edition = ? "
                        "ORDER BY quadrant, ring, term", (radar, edition)).fetchall()
    return edition, [{"term": t, "quadrant": q, "ring": r, "status": s, "description": d} for t, q, r, s, d in rows]


def byor(rows: list[dict], radar: str, edition: str) -> list[dict]:
    """BYOR's JSON. BYOR wants all four quadrants, so an empty one gets a placeholder in the outer ring."""
    spec = RADARS[radar]
    out = [{"name": r["term"], "ring": r["ring"], "quadrant": r["quadrant"], "isNew": str(r["status"] == "New").upper(),
            "status": r["status"], "description": r["description"]} for r in rows]
    for q in spec["quadrants"]:
        if not any(r["quadrant"] == q for r in rows):
            out.append({"name": f"(no {q.lower()} yet)", "ring": spec["rings"][-1], "quadrant": q, "isNew": "FALSE",
                        "status": "No Change", "description": f"Nothing in {q} made the {edition} edition."})
    return out


def write_json(state: Path, radar: str, edition: str) -> Path:
    conn = connect(state)
    edition, rows = edition_rows(conn, radar, edition)
    folder = state / "radar"
    folder.mkdir(parents=True, exist_ok=True)
    data = json.dumps(byor(rows, radar, edition), ensure_ascii=False, indent=1)
    for name in (f"{radar}-{edition}.json", f"{radar}-latest.json"):
        tmp = folder / f".{name}.tmp"
        tmp.write_text(data)
        os.replace(tmp, folder / name)
    return folder / f"{radar}-{edition}.json"


def editions(state: Path) -> dict[str, list[str]]:
    conn = connect(state)
    return {r: [e for (e,) in conn.execute("SELECT DISTINCT edition FROM radar_editions WHERE radar = ? ORDER BY edition DESC", (r,))]
            for r in RADARS}


def run(cfg: dict, state: Path, today: date | None = None) -> dict:
    """The weekly job: sort new leads through the lens, then build both radars' current edition."""
    today = today or date.today()
    conn = connect(state)
    sorted_ = lens(conn, cfg["techradar"]["model"], today, cfg["judge"].get("min_score", 0.5))
    return {"lens": sorted_,
            SELF_HOSTED: build(conn, state, SELF_HOSTED, self_hosted_blips(conn, today), today),
            KEYWORDS: build(conn, state, KEYWORDS, keyword_blips(state / "reports", today, conn), today)}


# ---- what a person says --------------------------------------------------------------------

def mark(state: Path, term: str, ring: str, quadrant: str | None = None, note: str = "", today: date | None = None) -> dict:
    """A person's call on a term of the self-hosted radar: adopt, hold, drop, or auto (back to the evidence).
    Rebuilds this week's edition at once, so the page shows it. Raises ValueError on a bad call."""
    today = today or date.today()
    ring = ring.strip().lower()
    if ring not in (*MARKS, "auto"):
        raise ValueError("ring: adopt, hold, drop or auto")
    quadrants = RADARS[SELF_HOSTED]["quadrants"]
    if quadrant is not None and quadrant not in quadrants:
        raise ValueError(f"quadrant: one of {quadrants}")
    conn = connect(state)
    lead = store.find(conn, term)
    key = lead["term"] if lead else _norm(term)
    if not key:
        raise ValueError("term: the name of the technology")
    if ring == "auto":
        conn.execute("DELETE FROM radar_marks WHERE term = ?", (key,))
    else:
        known = conn.execute("SELECT quadrant FROM blips WHERE term = ? AND relevant = 1", (key,)).fetchone()
        old = conn.execute("SELECT quadrant FROM radar_marks WHERE term = ?", (key,)).fetchone()
        if MARKS[ring] and not (quadrant or (known and known[0]) or (old and old[0])):
            raise ValueError(f"{key!r} is not on the radar yet, so give its quadrant: one of {quadrants}")
        conn.execute("INSERT OR REPLACE INTO radar_marks (term, ring, quadrant, note, at) VALUES (?,?,?,?,?)",
                     (key, MARKS[ring], quadrant or (old and old[0]), note[:300], today.isoformat()))
    conn.commit()
    result = build(conn, state, SELF_HOSTED, self_hosted_blips(conn, today), today)
    return {"term": key, "mark": ring, "was_a_lead": lead is not None, "edition": result["edition"],
            "now": next(({k: r[k] for k in ("ring", "quadrant", "status")} for r in edition_rows(conn, SELF_HOSTED)[1] if r["term"] == key), None)}


def on_radar(state: Path, names: list[str]) -> dict[str, dict | None]:
    """Each name's place in the current self-hosted edition, or None."""
    conn = connect(state)
    edition, rows = edition_rows(conn, SELF_HOSTED)
    by_term = {r["term"]: r for r in rows}
    out = {}
    for name in names:
        lead = store.find(conn, name)
        r = by_term.get(lead["term"] if lead else _norm(name))
        out[name] = {"radar": SELF_HOSTED, "edition": edition, **{k: r[k] for k in ("ring", "quadrant", "status")}} if r else None
    return out
