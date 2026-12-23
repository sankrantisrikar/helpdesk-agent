"""The console in a real browser. Skipped when Playwright or a browser is missing."""
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

from helpdesk.store import Store  # noqa: E402
from scripts.live_console import ROOT, running_console  # noqa: E402

REPLAY = ROOT / "docs" / "demo"


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        for options in ({}, {"channel": "chrome"}):  # bundled Chromium, else installed Chrome
            try:
                b = p.chromium.launch(**options)
                break
            except sync_api.Error:
                continue
        else:
            pytest.skip("no browser available; run: playwright install chromium")
        yield b
        b.close()


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 1280, "height": 850})
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    yield page
    context.close()
    assert problems == []


def play_guide(page):
    """Click through all seven steps, checking what a viewer should see after each one."""
    after = [lambda: expect(page.locator(".gate-row.pending")).to_have_count(2),
             lambda: expect(page.get_by_text("Blocked. The ticket did not change.", exact=True).last).to_be_visible(),
             lambda: expect(page.locator(".gate-row.approved .left .value")).to_have_text("billing"),
             lambda: expect(page.locator(".gate-row.rejected .left")).to_contain_text("Nothing added"),
             lambda: expect(page.locator(".trail")).to_contain_text("Refused: approve_action"),
             lambda: expect(page.locator(".report")).to_contain_text("17 of 18")]
    for step, check in enumerate(after, start=1):
        expect(page.locator(".guide .count")).to_have_text(f"Step {step} of 7", timeout=15000)
        page.locator('[data-key="guide-next"]').click()
        expect(page.locator(".guide .count")).to_have_text(f"Step {step + 1} of 7", timeout=15000)
        check()


def test_guided_demo_against_the_real_server(page):
    with running_console("--demo") as link:
        page.goto(link)
        page.get_by_role("button", name="Guided demo").click()
        play_guide(page)
        assert "key=" not in page.url
        page.locator('[data-key="guide-next"]').click()  # start again
        expect(page.get_by_text("Step 1 of 7")).to_be_visible()
        expect(page.locator(".gate-row")).to_have_count(0)


def test_keyboard_reject_with_a_reason_and_phone_width(page):
    page.set_viewport_size({"width": 375, "height": 800})
    with running_console("--demo") as link:
        page.goto(link)
        page.get_by_role("button", name="Run the agent").press("Enter")
        reject = page.locator('[data-key="reject 1"]')
        expect(reject).to_be_enabled(timeout=15000)
        reject.press("Enter")
        page.keyboard.type("Wrong team")  # focus moved into the field
        page.keyboard.press("Enter")
        expect(page.locator(".gate-row.rejected")).to_contain_text("Reason: Wrong team")
        assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_ticket_text_is_never_treated_as_html(page, tmp_path):
    db = str(tmp_path / "x.db")
    store = Store(db)
    attack = '<img src=x onerror="document.title=\'owned\'"><script>document.title="owned"</script>'
    store.create_ticket("T-1", attack, attack, attack)
    store.create_pending_action("T-1", "add_note", {"body": attack}, "agent")
    store.close()
    with running_console("--db", db, "--reviewer", "dana") as link:
        page.goto(link)
        expect(page.locator("#ticket-title")).to_have_text(attack)
        assert page.locator("main img, main script").count() == 0
        assert page.title() == "Helpdesk review"


def test_without_a_key_only_the_sign_in_form_is_shown(page):
    with running_console("--demo") as link:
        page.goto(link.split("#")[0])
        expect(page.get_by_role("heading", name="Sign in to review")).to_be_visible()
        page.get_by_label("Reviewer key").fill(link.split("key=")[1])
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("heading", name="Queue")).to_be_visible()


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def test_recorded_demo_plays_without_a_server(page):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(REPLAY)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        expect(page.locator("#recording")).to_contain_text("recording of a real local run")
        play_guide(page)
    finally:
        server.shutdown()
        server.server_close()
