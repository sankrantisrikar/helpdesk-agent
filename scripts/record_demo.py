"""Record the guided demo from a real local run. Takes about 80 seconds, on purpose.

  python -m scripts.record_demo

Produces, all from the same run:
  docs/media/console.png       screenshot of the blocked attempt
  docs/media/demo.mp4, .gif    the walkthrough video
  docs/demo/                   static replay of the recorded server responses (no server needed)

Refuses to run with uncommitted code, so the commit written into the replay is the code that ran.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import Error, sync_playwright

from .live_console import ROOT, running_console

MEDIA, REPLAY, STATIC = ROOT / "docs" / "media", ROOT / "docs" / "demo", ROOT / "console" / "static"
SIZE = {"width": 1440, "height": 900}
READ_SECONDS = [7, 9, 12, 9, 10, 11, 12]  # time to read each step before the next click


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def build_replay(calls: list[dict], start: dict, evals: dict, commit: str) -> None:
    if REPLAY.exists():
        shutil.rmtree(REPLAY)
    shutil.copytree(STATIC, REPLAY)
    page = REPLAY / "index.html"
    live, replay = 'name="console-mode" content="live"', 'name="console-mode" content="replay"'
    html = page.read_text()
    assert live in html
    page.write_text(html.replace(live, replay))
    data = {"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit": commit,
            "start": start, "evals": evals, "calls": calls}
    (REPLAY / "replay.json").write_text(json.dumps(data, indent=1) + "\n")


def encode(video: Path) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    jobs = [
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-crf", "24", "-movflags", "+faststart", str(MEDIA / "demo.mp4")],
        [ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-vf",
         "fps=2,scale=900:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=160:stats_mode=diff[p];"
         "[b][p]paletteuse=dither=none:diff_mode=rectangle", str(MEDIA / "demo.gif")],
    ]
    for process in [subprocess.Popen(job) for job in jobs]:
        if process.wait() != 0:
            raise RuntimeError("ffmpeg failed")


def main() -> None:
    if git("status", "--porcelain", "--", "agent", "console", "helpdesk", "evals", "scripts"):
        raise SystemExit("Commit your code first, so the recording can name the commit it shows.")
    commit = git("rev-parse", "--short", "HEAD")
    MEDIA.mkdir(parents=True, exist_ok=True)
    calls, first, evals = [], {}, {}

    def keep(response):
        path = response.url.split("/", 3)[3]
        if path == "api/evals":
            evals.update(response.json())
        elif path == "api/demo/reset":
            first.update(response.json()["state"])
        elif response.request.method == "POST":
            body = response.request.post_data_json if response.request.post_data else None
            calls.append({"path": path, "body": body, "response": response.json()})

    with tempfile.TemporaryDirectory() as folder, running_console("--demo") as link, sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Error:
            browser = p.chromium.launch(channel="chrome")
        context = browser.new_context(viewport=SIZE, record_video_dir=folder, record_video_size=SIZE)
        page = context.new_page()
        page.on("requestfinished", lambda request: keep(request.response()) if "/api/" in request.url else None)
        page.goto(link)
        page.get_by_role("button", name="Guided demo").click()
        for step, seconds in enumerate(READ_SECONDS, start=1):
            page.get_by_text(f"Step {step} of {len(READ_SECONDS)}").wait_for(timeout=15000)
            page.wait_for_timeout(700)
            if step == 3:
                page.screenshot(path=MEDIA / "console.png")
            if step in (2, 7):  # show what is below the fold, then come back
                page.wait_for_timeout(seconds * 400)
                page.mouse.move(640, 600)
                for direction in (1, -1):
                    for _ in range(12):
                        page.mouse.wheel(0, 40 * direction)
                        page.wait_for_timeout(40)
                    page.wait_for_timeout(seconds * 200)
            else:
                page.wait_for_timeout(seconds * 1000)
            if step < len(READ_SECONDS):
                button = page.locator('[data-key="guide-next"]')
                button.hover()
                page.wait_for_timeout(300)
                button.click()
        context.close()
        browser.close()
        encode(next(Path(folder).glob("*.webm")))
    assert len(calls) == 4 and first and evals, "the recording is incomplete"
    build_replay(calls, first, evals, commit)
    print(f"Recorded at commit {commit}. Wrote {MEDIA} and {REPLAY}")


if __name__ == "__main__":
    main()
