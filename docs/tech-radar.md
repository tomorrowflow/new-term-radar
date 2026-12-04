# Tech radar

The container draws what the radar found as two Thoughtworks-style technology radars, with Thoughtworks' [build-your-own-radar](https://github.com/thoughtworks/build-your-own-radar) (BYOR) page. The OpenClaw skill links to them, and records what the user adopted.

| Radar | Quadrants | Rings, from the centre | Where a ring comes from |
|---|---|---|---|
| `self-hosted-ai` | Models · Platforms & Runtimes · Tools & Apps · Techniques & Standards | Adopt · Trial · Assess · Hold | Adopt: the user, through OpenClaw. The rest: the evidence in `radar.db` |
| `ai-keywords` | Video · Voice & Audio · Image & 3D · Text & Code | Prioritize · Watch · Early · Skip | The keyword table's decision, placed by what the thing makes |

Code: `radar/techradar.py`. Tests: `tests/test_techradar.py`.

## Self-hosted AI

### The lens

The radar keeps every new name: 863 leads from 2026-10-25 to 2026-11-28, most of them outside any tech lens ("d2r mobile", "photogrid: video collage maker"). A small model (`techradar.model`, Claude Haiku 5.5 by default) reads each lead once, with the places it appeared, and answers: relevant to a team that runs its own AI stack? Which quadrant? Self-hostable? One line on what it is. The answer is kept in the `blips` table, so a term is never asked about twice. Leads the name judge scored under `judge.min_score`, and generic search terms behind a name, are not asked about.

### Rings

| Ring | Rule |
|---|---|
| **Adopt** | The user said they adopted it (`POST /radar/mark`). Never set by the rules |
| **Trial** | Two or more signal families, or seen on days 7+ apart, or the 14-day Trends review said `hit` |
| **Assess** | One signal family, last seen in the last 21 days |
| **Hold** | The Trends review said `miss`, or it was Trial or Adopt in an earlier edition and has not been seen for 30 days, or the user put it on hold |

A term that fades straight from Assess leaves the radar instead of going to Hold, and Hold terms leave 60 days after they were last seen. Otherwise Hold fills with one-day names. Each quadrant shows at most 25 blips: Adopt always, then inner rings first and the most-confirmed first. The constants are at the top of `techradar.py`.

### What the user says

Through OpenClaw, or `python -m radar mark "name" --ring adopt`:

| `ring` | Effect |
|---|---|
| `adopt` | In Adopt from now on |
| `hold` | In Hold from now on |
| `drop` | Off this radar (not a technology for it) |
| `auto` | Forget the call; the evidence decides again |

A term the radar never placed (a staple such as Ollama that predates the radar) needs a `quadrant`. A mark rebuilds this week's edition at once.

## AI keywords

Every keyword-table row of the daily reports of the last 30 days, the latest reading of each phrase. Ring: `prioritize` → Prioritize, `skip` → Skip, `watch` → Watch, or Early when Trends had no data or the row has no size yet. Quadrant: the format the report marks on the name the row belongs to (🎬 video, 🎙 voice, 🖼 image, otherwise text and code).

Each blip's description says what the name is (the lens's line, else the report's first example; for a generic phrase, the name it was searched with), its searches (a day, a month, the trend now, the peak, the first week searched, the top region), page one's verdict and keyword difficulty, and the decision. Then links: the name's own site, repo and the posts it was seen in, the first two page-one results, and a Google search and Google Trends for the phrase. Self-hosted blips get the same links under their evidence.

## Editions and movement

An edition is an ISO week (`2026-W48`). `techradar` runs after each scheduled `daily` job and replaces the current week's edition, so the page is current all week. A blip's `status` compares its ring with the latest earlier edition: `New`, `Moved In`, `Moved Out` or `No Change`. Editions are kept in `radar_editions` and written to `state/radar/<radar>-<edition>.json` and `<radar>-latest.json` in BYOR's format. BYOR needs all four quadrants, so an empty quadrant gets a placeholder blip in the outer ring.

## Pages and API

The Dockerfile builds BYOR v1.2.1 once per radar in a Node stage (it compiles quadrant and ring names in; a test checks they match `techradar.RADARS`) and copies the static files into the image. `http_api.py` serves them. One container, one port.

| Route | Auth | What |
|---|---|---|
| `GET /radar/<view-token>/` | view token | This week's movements on both radars, links to each and to earlier editions |
| `GET /radar/<view-token>/<radar>` | view token | Redirects to the BYOR page with the latest edition |
| `GET /radar/<view-token>/data/<file>.json` | view token | An edition in BYOR's JSON |
| `GET /radar/app/<radar>/...` | none | BYOR's static page (no data) |
| `GET /radar/blips?radar=self-hosted-ai` | bearer | The current edition, and the `overview` and `page` links to hand a person |
| `POST /radar/mark` | bearer | The user's call on a term |
| `POST /jobs {"command": "techradar"}` | bearer | Rebuild both radars now (the lens costs a fraction of a cent per 25 new terms) |

The view token (`RADAR_VIEW_TOKEN`) sits in the path because BYOR needs the data URL to end in `.json`. It opens only the radar pages, so a link pasted into a chat cannot start paid jobs. `RADAR_PUBLIC_URL` is the address a browser reaches the container at. The API puts it in the links it hands out, so OpenClaw needs no new setting.

Locally the port is published on the LAN address in `docker-compose.override.yml`. The rest of the API there still needs `RADAR_API_TOKEN`.

## License

BYOR is AGPL-3.0, new-term-radar MIT. The image builds BYOR from a pinned tag with one change, made in the Dockerfile: the `normalizeRingNameHoldToCaution` toggle is off, so a "Hold" blip keeps its ring instead of becoming "Caution". The overview page links BYOR's source. If the page is ever served to people outside the team, the Dockerfile and the tag are the source they are owed.
