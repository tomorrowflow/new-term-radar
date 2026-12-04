import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from radar import __main__ as cli
from radar import aisa, store, techradar
from test_http_api import api, call  # noqa: F401  (the fixture)
from test_radar import _lead

MON = date(2026, 11, 23)          # 2026-W48


def _answer(*items):
    return json.dumps([{"i": i, **it} for i, it in enumerate(items)])


@pytest.fixture
def lensed(tmp_path, monkeypatch):
    """A state with three leads and the model's answer for them."""
    conn = store.connect(tmp_path)
    store.record(conn, [_lead("qwen9", ["hf"], named=0.9)], MON - timedelta(days=10))
    store.record(conn, [_lead("qwen9", ["reddit"], named=0.9), _lead("hermes agent", ["feeds"], named=0.8),
                        _lead("d2r mobile", ["reddit"], named=0.9)], MON)
    says = {"hermes agent": {"relevant": True, "quadrant": "Tools & Apps", "self_hosted": True, "description": "An agent."},
            "qwen9": {"relevant": True, "quadrant": "Models", "self_hosted": True, "description": "Open weights."},
            "d2r mobile": {"relevant": False}}
    asked = []

    def chat(model, system, user, max_tokens=0):
        asked.append(user)
        return _answer(*(says[t["term"]] for t in json.loads(user)))
    monkeypatch.setattr(aisa, "chat", chat)
    return tmp_path, asked


def test_the_dockerfile_builds_byor_with_the_names_the_radars_use():
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text()
    for radar, spec in techradar.RADARS.items():
        block = re.search(rf"ASSET_PATH=/radar/app/{radar}/ .*?QUADRANTS='(.*?)'.*?RINGS='(.*?)'", dockerfile, re.S)
        assert block, radar
        assert json.loads(block[1]) == spec["quadrants"] and json.loads(block[2]) == spec["rings"]


def test_rings_follow_the_evidence():
    ring = techradar.evidence_ring
    assert ring(["hf"], "2026-11-20", "2026-11-20", None, False, MON) == "Assess"
    assert ring(["hf", "reddit"], "2026-11-20", "2026-11-20", None, False, MON) == "Trial"
    assert ring(["feed", "feeds"], "2026-11-20", "2026-11-20", None, False, MON) == "Assess"   # one family
    assert ring(["hf"], "2026-11-01", "2026-11-20", None, False, MON) == "Trial"             # seen weeks apart
    assert ring(["hf"], "2026-11-01", "2026-11-01", "hit", False, MON) == "Trial"
    assert ring(["hf", "x"], "2026-11-01", "2026-11-01", "miss", False, MON) == "Hold"
    assert ring(["hf"], "2026-10-01", "2026-10-01", None, False, MON) is None                # faded from Assess: off
    assert ring(["hf", "x"], "2026-10-01", "2026-10-15", None, True, MON) == "Hold"          # faded from Trial
    assert ring(["hf", "x"], "2026-08-01", "2026-08-15", None, True, MON) is None            # gone long enough


def test_the_lens_asks_once_and_the_radar_keeps_only_relevant_terms(lensed):
    state, asked = lensed
    result = techradar.run({"judge": {"min_score": 0.5}, "techradar": {"model": "m"}}, state, MON)
    assert result["lens"]["judged"] == 3 and len(asked) == 1
    assert result["self-hosted-ai"]["by_ring"] == {"Adopt": 0, "Trial": 1, "Assess": 1, "Hold": 0}
    techradar.run({"judge": {"min_score": 0.5}, "techradar": {"model": "m"}}, state, MON)
    assert len(asked) == 1                          # cached

    data = json.loads((state / "radar" / "self-hosted-ai-latest.json").read_text())
    names = {b["name"]: b for b in data}
    assert "d2r mobile" not in names
    assert names["qwen9"]["ring"] == "Trial" and names["qwen9"]["quadrant"] == "Models" and names["qwen9"]["status"] == "New"
    assert {b["quadrant"] for b in data} == set(techradar.RADARS["self-hosted-ai"]["quadrants"])   # BYOR needs all four


def test_a_person_adopts_and_the_next_edition_shows_the_move(lensed):
    state, _ = lensed
    cfg = {"judge": {"min_score": 0.5}, "techradar": {"model": "m"}}
    techradar.run(cfg, state, MON)
    done = techradar.mark(state, "Hermes  Agent", "adopt", note="runs our support bot", today=MON + timedelta(days=7))
    assert done["now"] == {"ring": "Adopt", "quadrant": "Tools & Apps", "status": "Moved In"} and done["edition"] == "2026-W49"
    with pytest.raises(ValueError, match="quadrant"):
        techradar.mark(state, "ollama", "adopt", today=MON + timedelta(days=7))
    assert techradar.mark(state, "ollama", "adopt", "Platforms & Runtimes", today=MON + timedelta(days=7))["now"]["status"] == "New"
    techradar.mark(state, "qwen9", "drop", today=MON + timedelta(days=7))
    assert techradar.on_radar(state, ["qwen9", "ollama"]) == {
        "qwen9": None, "ollama": {"radar": "self-hosted-ai", "edition": "2026-W49", "ring": "Adopt",
                                  "quadrant": "Platforms & Runtimes", "status": "New"}}
    techradar.mark(state, "qwen9", "auto", today=MON + timedelta(days=7))
    assert techradar.on_radar(state, ["qwen9"])["qwen9"]["status"] == "No Change"
    assert techradar.editions(state)["self-hosted-ai"] == ["2026-W49", "2026-W48"]


def test_keyword_rows_are_ringed_by_decision_and_placed_by_format(tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "daily-a.json").write_text(json.dumps({
        "leads": [{"term": "photocraft", "format": "image", "about": ["https://photocraft.ai/", "Edit photos by asking"]}],
        "keywords": {"rows": [
            {"term": "photocraft", "phrase": "photocraft", "kind": "name", "decision": "prioritize", "per_day": 900},
            {"term": "photocraft", "phrase": "ai photo editor", "kind": "generic", "names": ["photocraft"],
             "decision": "watch", "no_data": True},
            {"term": "codely", "phrase": "codely", "kind": "name", "decision": "watch ↓", "per_day": 40},
            {"term": "codely", "phrase": "old thing", "kind": "generic", "decision": "skip", "per_day": 3}]}}))
    blips = {b["term"]: (b["quadrant"], b["ring"]) for b in techradar.keyword_blips(reports, date.today())}
    assert blips == {"photocraft": ("Image & 3D", "Prioritize"), "ai photo editor": ("Image & 3D", "Early"),
                     "codely": ("Text & Code", "Watch"), "old thing": ("Text & Code", "Skip")}
    said = {b["term"]: b["description"] for b in techradar.keyword_blips(reports, date.today())}
    assert "Edit photos by asking" in said["photocraft"] and "about 900 searches a day" in said["photocraft"]
    assert 'href="https://photocraft.ai/"' in said["photocraft"] and "google.com/search?q=photocraft" in said["photocraft"]
    assert "photocraft.ai" not in said["ai photo editor"] and "google.com/search?q=ai+photo+editor" in said["ai photo editor"]


def test_context_says_where_a_name_sits_on_the_radar(lensed):
    state, _ = lensed
    techradar.run({"judge": {"min_score": 0.5}, "techradar": {"model": "m"}}, state, date.today())
    names = {n["name"]: n["radar"] for n in cli.context(state, ["qwen9", "nothing"])["names"]}
    assert names["qwen9"]["ring"] == "Trial" and names["nothing"] is None


def test_radar_api_marks_lists_and_serves_pages_behind_the_view_token(api, monkeypatch, tmp_path):  # noqa: F811
    from http.server import ThreadingHTTPServer
    import threading
    import urllib.request
    from radar import http_api
    url, root, _ = api
    code, body = call(url, "/radar/mark", {"term": "ollama", "ring": "adopt", "quadrant": "Platforms & Runtimes"})
    assert code == 200 and body["now"]["ring"] == "Adopt"
    assert call(url, "/radar/mark", {"term": "ollama", "ring": "love"})[0] == 400
    assert call(url, "/radar/mark", {"term": "ollama", "ring": "adopt"}, token=None)[0] == 401
    code, body = call(url, "/radar/blips")
    assert code == 200 and body["blips"] == [{"term": "ollama", "quadrant": "Platforms & Runtimes", "ring": "Adopt", "status": "New"}]
    assert body["page"] is None                     # no view token on this server

    view = "v" * 20
    byor = tmp_path / "byor" / "self-hosted-ai"
    byor.mkdir(parents=True)
    (byor / "index.html").write_text("<html>byor</html>")
    monkeypatch.setenv("RADAR_PUBLIC_URL", "http://192.168.2.13:8787")
    server = ThreadingHTTPServer(("127.0.0.1", 0), http_api.handler(http_api.Jobs(root / "state" / "reports"), "t" * 24, view, byor.parent))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert call(base, "/radar/blips")[1]["page"] == f"http://192.168.2.13:8787/radar/{view}/self-hosted-ai"
        with urllib.request.urlopen(f"{base}/radar/{view}/") as r:
            assert "ollama" in r.read().decode()
        with urllib.request.urlopen(f"{base}/radar/{view}/self-hosted-ai") as r:      # follows the redirect
            assert r.url.endswith(f"/radar/app/self-hosted-ai/?documentId=/radar/{view}/data/self-hosted-ai-{techradar.edition_of(date.today())}.json")
            assert r.read() == b"<html>byor</html>"
        with urllib.request.urlopen(f"{base}/radar/{view}/data/self-hosted-ai-latest.json") as r:
            assert any(b["name"] == "ollama" for b in json.loads(r.read()))
        for bad in (f"/radar/{'x' * 20}/", f"/radar/{view}/data/..%2F..%2Fconfig.json", "/radar/app/self-hosted-ai/../../x"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + bad)
    finally:
        server.shutdown()


def test_spellings_of_one_name_are_one_blip(lensed):
    state, _ = lensed
    conn = techradar.connect(state)
    store.record(conn, [_lead("hermes-agent", ["hf", "x"], named=0.9)], MON)
    conn.execute("INSERT INTO blips VALUES ('hermes-agent', 1, 'Tools & Apps', 1, 'An agent.', '2026-11-23')")
    conn.commit()
    techradar.run({"judge": {"min_score": 0.5}, "techradar": {"model": "m"}}, state, MON)
    names = [b["name"] for b in json.loads((state / "radar" / "self-hosted-ai-latest.json").read_text())]
    assert "hermes-agent" in names and "hermes agent" not in names          # the one in Trial wins
    techradar.mark(state, "hermes agent", "drop", today=MON)
    names = [b["name"] for b in json.loads((state / "radar" / "self-hosted-ai-latest.json").read_text())]
    assert not {"hermes agent", "hermes-agent"} & set(names)
