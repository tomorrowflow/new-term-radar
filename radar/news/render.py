"""The briefing as Markdown and as a Signal teaser, both from the report's JSON."""
from __future__ import annotations

from datetime import date

from ..aisa import BILLING_URL
from .sources import REGIONS

HEADING = {"berlin": "Berlin", "deutschland": "Deutschland", "europa": "Europa", "welt": "Welt"}
WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
KITE_DOWN = "Kite nicht erreichbar, eigene Gruppierung."
WALLET_EMPTY = f"⚠️ AIsa-Guthaben leer: Modellschritte fielen aus. Aufladen: {BILLING_URL}"


def german_date(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day.day}. {MONTHS[day.month - 1]} {day.year}"


def _sources(n: int) -> str:
    return "1 Quelle" if n == 1 else f"{n} Quellen"


def markdown(report: dict) -> str:
    lines = [f"# Nachrichten · {german_date(date.fromisoformat(report['date']))}", ""]
    if WALLET_EMPTY in report["notes"]:
        lines += [WALLET_EMPTY, ""]
    if KITE_DOWN in report["notes"]:
        lines += [f"_{KITE_DOWN}_", ""]
    for region in REGIONS:
        lines += [f"## {HEADING[region]}", ""]
        stories = report["regions"][region]
        if not stories:
            lines += ["_Keine Meldungen._", ""]
        for s in stories:
            lines += [f"**{s['title']}** · {_sources(s['outlets'])}", "", s["summary"], ""]
            if s["links"]:
                lines += [" · ".join(f"[{x['outlet']}]({x['url']})" for x in s["links"]), ""]
    if report["developing"]:
        lines += ["## Entwicklung", ""]
        for s in report["developing"]:
            link = f" ([{s['links'][0]['outlet']}]({s['links'][0]['url']}))" if s["links"] else ""
            lines.append(f"- **{s['title']}** · Tag {s['day']}" + (f": {s['new']}" if s["new"] else "") + link)
        lines.append("")
    footer = [n for n in report["notes"] if n not in (KITE_DOWN, WALLET_EMPTY)]
    if footer:
        lines += ["---", "", *(f"_{n}_  " for n in footer)]
    return "\n".join(lines).rstrip() + "\n"


def teaser(report: dict) -> str:
    """One line per region with its top headline, for a chat message; the caller adds the page link."""
    lines = [f"{HEADING[r]}: {report['regions'][r][0]['title']}" for r in REGIONS if report["regions"][r]]
    return "\n".join([WALLET_EMPTY, *lines] if WALLET_EMPTY in report["notes"] else lines)
