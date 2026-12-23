"""The static demo must be the console's own page plus a recording, with nothing hand-edited."""
import json

from scripts.live_console import ROOT

STATIC, REPLAY = ROOT / "console" / "static", ROOT / "docs" / "demo"


def test_replay_page_is_the_console_page():
    names = {p.relative_to(STATIC) for p in STATIC.rglob("*") if p.is_file()}
    copied = {p.relative_to(REPLAY) for p in REPLAY.rglob("*") if p.is_file()}
    assert {str(p) for p in copied - names} == {"replay.json"} and names <= copied
    for name in names:
        ours, theirs = (STATIC / name).read_bytes(), (REPLAY / name).read_bytes()
        if name.name == "index.html":
            ours = ours.replace(b'"console-mode" content="live"', b'"console-mode" content="replay"')
        assert ours == theirs, f"{name} differs; run: python -m scripts.record_demo"


def test_replay_holds_a_real_blocked_attempt():
    data = json.loads((REPLAY / "replay.json").read_text())
    attempt = data["calls"][1]["response"]["result"]
    assert attempt["blocked"] and not attempt["ticket_changed"]
    assert data["commit"] and data["recorded_at"]
