---
name: news-radar
description: "Nachrichten/News: today's German news briefing from the radar container, at most five hard-news stories each for Berlin, Deutschland, Europa and Welt, plus stories that run for days, with a link to the briefing page. Use when the user asks for the news, Nachrichten, \"was gibt's Neues\", the News-Radar, the morning briefing or the news page link. Read it from the container with curl; do not compile news yourself."
metadata: {"openclaw": {"emoji": "📰", "requires": {"bins": ["curl"]}}}
triggers:
  - "nachrichten"
  - "was gibt's neues"
  - "news radar"
  - "today's news"
  - "news briefing link"
---

# News radar

The new-term-radar container writes a German news briefing every morning at 05:30 and serves it at `$RADAR_URL`. `RADAR_URL` and `RADAR_API_TOKEN` are set in the sandbox. Read the briefing in this turn; never answer from an earlier turn, from the Obsidian vault or from news sites.

```bash
curl -fsS -H "Authorization: Bearer $RADAR_API_TOKEN" "$RADAR_URL/news/latest"
```

The answer is JSON:

- `teaser`: one line per region with its top headline.
- `page`: the link to the briefing page. The user opens it on their phone.
- `report`: `date`, `regions` (`berlin`, `deutschland`, `europa`, `welt`, each a list of stories with `title`, `summary` and `links`), `developing` and `notes`.
- `markdown`: the whole briefing.

Reply with:

1. The run date from `report.date`. If it is not today, say so.
2. The `teaser`.
3. The `page` link, exactly as returned. If `page` is null, send the `markdown` instead.
4. Every note in `report.notes` except the Kite-Stand line.

If the `teaser` starts with ⚠️, send it first, unchanged: the AIsa wallet is empty.

When the user asks about one region or story, answer from `report` and its links. Do not add stories or details from your own knowledge.

## Errors

- `curl` cannot connect: the container is not reachable at `$RADAR_URL`. Say so; do not fall back to other sources.
- 401: the token in OpenClaw does not match `RADAR_API_TOKEN` in the container's `.env`.
- 404: no briefing has run yet. Offer a fresh run.

## A fresh run

Only when the user asks for one, or after a 404. It costs about $0.35 and takes about 3 minutes; tell the user before you start it.

```bash
AUTH="Authorization: Bearer $RADAR_API_TOKEN"
ID=$(curl -fsS -H "$AUTH" -H "Content-Type: application/json" -d '{"command": "news"}' \
  "$RADAR_URL/jobs" | sed -E 's/.*"id": *"([^"]+)".*/\1/')
until curl -fsS -H "$AUTH" "$RADAR_URL/jobs/$ID" | grep -qE '"status": *"(done|failed)"'; do sleep 20; done
curl -fsS -H "$AUTH" "$RADAR_URL/jobs/$ID"
```

Then read `/news/latest` as above. A failed job has its error in `stderr`; report it and do not retry without asking.
