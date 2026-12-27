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
    page.locator("#run").click()
    page.locator("#phase.done").wait_for()
    assert page.locator("#rows .created").count() == 3
    assert page.locator("#rejected").inner_text() == "47"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#reset").click()
    assert page.input_value("#quantity") == "1" and page.input_value("#stock") == "100"
    assert page.locator("#rows tr").count() == 0
    assert page.locator("#trace").is_hidden()
    assert page.locator("#bars button").count() == 0


def test_trace_uses_committed_order_and_elapsed_time(page):
    run_test(page, "parallel")
    report = page.request.get(page.locator("#json").evaluate("link => link.href")).json()
    attempts = report["attempts"]
    bars = page.locator("#bars button")
    assert bars.count() == len(attempts) == 20
    peak = max(row["elapsed_us"] for row in attempts)
    heights = bars.evaluate_all(
        "buttons => buttons.map(b => parseFloat(b.firstChild.style.height))"
    )
    assert heights == pytest.approx([100 * row["elapsed_us"] / peak for row in attempts], rel=1e-5)
    page.select_option("#filter", "created")
    assert bars.count() == 20 and page.locator("#rows tr").count() == 1
    bars.first.focus()
    page.keyboard.press("End")
    assert "№20" in page.locator("#reading").inner_text()
    assert page.locator('#bars [tabindex="0"]').count() == 1
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Enter")
    assert page.locator("#drawer-title").inner_text() == "Запрос №19"
    page.locator("#detail .inline-link").click()
    assert page.locator("#drawer-title").inner_text() == "Запрос №1"
    page.locator("#detail .inline-link").click()
    assert page.locator("#drawer-title").inner_text() == "Запрос №19"
    page.keyboard.press("Escape")
    page.keyboard.press("Home")
    page.keyboard.press("ArrowRight")
    assert page.locator("#bars [aria-current]").inner_text() == "2"


def test_plot_and_journal_share_the_current_request(page):
    run_test(page, "parallel")
    page.locator("#bars button").first.focus()
    page.keyboard.press("End")
    assert page.locator("#rows [aria-current]").get_attribute("data-number") == "20"
    assert page.locator("#journal-wrap").evaluate("e => e.scrollTop") > 0
    page.locator("#rows .key").nth(3).focus()
    assert page.locator("#bars [aria-current]").inner_text() == "4"
    page.select_option("#filter", "created")
    assert page.locator("#rows [aria-current]").count() == 0
    page.select_option("#filter", "all")
    assert page.locator("#rows [aria-current]").get_attribute("data-number") == "4"


def test_replayed_receipt_and_current_balance_can_differ(page):
    page.locator('input[value="unique"]').check()
    page.locator('input[name="planned"][value="2"]').check()
    page.locator("#run").click()
    page.locator("#phase.done").wait_for()
    page.locator("#bars button").first.click()
    page.locator("#retry").click()
    page.locator("#drawer").wait_for(state="hidden")
    assert page.locator("#bars button").count() == 3
    page.locator("#bars button").last.click()
    assert "На складе осталось 98 шт." in page.locator("#detail").inner_text()
    assert '"remaining": 99' in page.locator("#detail pre").last.inner_text()
    assert "№1" in page.locator("#detail .inline-link").inner_text()


def test_trace_for_incomplete_run_and_repeated_refusal(page):
    base = page.url.rstrip("/") + "/api/runs"
    run_id = page.request.post(base, data={"planned": 5, "stock": 1}).json()["id"]
    url = f"{base}/{run_id}/reservations"
    for key, quantity in [("one", 1), ("two", 2), ("two", 2), ("two", 1)]:
        page.request.post(url, data={"quantity": quantity}, headers={"Idempotency-Key": key})
    page.reload()
    page.locator("#phase.partial").wait_for()
    assert page.locator("#bars button").count() == 4
    page.locator("#bars .replayed").click()
    assert "Повтор запроса №2" in page.locator("#reading").inner_text()
    assert "HTTP 409" in page.locator("#detail pre").last.inner_text()
    page.keyboard.press("Escape")
    page.locator("#bars .conflict").click()
    assert "key_mismatch" in page.locator("#detail pre").last.inner_text()
    page.locator("#detail .inline-link").click()
    assert "insufficient_stock" in page.locator("#detail pre").last.inner_text()
