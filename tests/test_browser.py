"""Opt in with ONCEONLY_BROWSER=chromium or the name of an installed Chrome channel."""

import json
import os
import socket
import threading

import pytest
import uvicorn

from onceonly.api import create_app

CHANNEL = os.environ.get("ONCEONLY_BROWSER")
pytestmark = pytest.mark.skipif(not CHANNEL, reason="Set ONCEONLY_BROWSER for browser tests")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw, pw.chromium.launch(channel=CHANNEL) as instance:
        yield instance


@pytest.fixture
def page(browser, tmp_path):
    started = threading.Event()
    errors = []
    app = create_app(tmp_path / "test.sqlite3")

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            started.set()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = Server(uvicorn.Config(app, log_level="error", ws="none", proxy_headers=False))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        tab = browser.new_page(reduced_motion="reduce")
        tab.set_default_timeout(8000)
        tab.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            assert started.wait(8)
            tab.goto(f"http://127.0.0.1:{port}/")
            tab.locator("#connection.online").wait_for()
            yield tab
            assert not errors
        finally:
            tab.close()
            server.should_exit = True
            worker.join(8)
            assert not worker.is_alive()


def run_test(page, scenario):
    page.locator(f'input[value="{scenario}"]').check()
    page.locator("#run").click()
    page.locator("#phase.done").wait_for()
    assert not page.locator("#error").is_visible()


def test_parallel_replay_filter_and_export(page):
    run_test(page, "parallel")
    assert page.locator("#rows tr").count() == 20
    assert page.locator("#replays").inner_text() == "19"
    page.select_option("#filter", "created")
    assert page.locator("#rows tr").count() == 1
    page.locator("#rows button").click()
    assert '"remaining": 99' in page.locator("#detail pre").last.inner_text()
    page.locator("#retry").click()
    page.locator("#drawer").wait_for(state="hidden")
    assert page.locator("#rows tr").count() == 21
    with page.expect_download() as download:
        page.locator("#export").click()
        page.locator("#json").click()
    report = json.loads(download.value.path().read_bytes())
    assert report["replayed"] == 20 and report["remaining"] == 99
    assert report["attempts"][0]["response"] == report["attempts"][-1]["response"]
    page.reload()
    page.locator("#phase.done").wait_for()
    assert page.locator("#replays").inner_text() == "20"


def test_timeout_conflict_and_history(page):
    aborted = []
    page.on("requestfailed", lambda request: aborted.append(request.url))
    run_test(page, "timeout")
    assert any(url.endswith("/reservations") for url in aborted)
    assert page.locator("#replays").inner_text() == "1"
    run_test(page, "conflict")
    assert page.locator("#conflicts").inner_text() == "1"
    page.locator('nav a[href="#history"]').click()
    boxes = page.locator("#history-rows input")
    boxes.first.check()
    boxes.last.check()
    page.locator("#compare").click()
    assert page.locator("#compared table").is_visible()
    page.keyboard.press("Escape")
    page.locator("#history-rows button").last.click()
    page.locator("#lab").wait_for()
    assert page.locator('input[value="timeout"]').is_checked()


def test_mobile_unique_requests_and_shortage(page):
    page.set_viewport_size({"width": 375, "height": 810})
    page.locator('input[value="unique"]').check()
    page.locator('input[value="50"]').check()
    page.fill("#stock", "7")
    page.fill("#quantity", "2")
    page.locator(".mobile-run").click()
    page.locator("#phase.done").wait_for()
    assert page.locator("#rows .created").count() == 3
    assert page.locator("#rejected").inner_text() == "47"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#reset").click()
    assert page.input_value("#quantity") == "1" and page.input_value("#stock") == "100"
    assert page.locator("#rows tr").count() == 0
