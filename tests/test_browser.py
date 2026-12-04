import os
import socket
from pathlib import Path
from threading import Thread

import pytest
import uvicorn

from daentra.api import create_app
from daentra.coverage import Artifacts
from daentra.denver import demo_fixture, demo_program
from daentra.runtime import process_one
from daentra.storage import Database

playwright = pytest.importorskip("playwright.sync_api")
FIXTURE = Path(__file__).parents[1] / "mobile-treatment-demo/dist/denver/denver.json"


def test_planner_browser_flow(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'browser.db'}")
    database.initialize()
    artifacts = Artifacts(tmp_path / "coverage")
    coverage = demo_fixture(FIXTURE)
    database.put_program("denver", "denver", demo_program(coverage, artifacts.put(coverage)), 0)
    token = database.create_token("denver", "planner", subject="Denver planner")
    app = create_app(database, artifacts)
    config = uvicorn.Config(app, log_level="warning")
    server = uvicorn.Server(config)
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        port = connection.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [connection]}, daemon=True)
        thread.start()
        try:
            with playwright.sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get("DAENTRA_BROWSER_EXECUTABLE"))
                page = browser.new_page(viewport={"width": 1360, "height": 900})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{port}/planner/")
                page.get_by_label("Organization access token").fill(token)
                page.get_by_role("button", name="Sign in").click()
                playwright.expect(page.get_by_text("Week of Mon, Dec 7", exact=False)).to_be_visible()
                with page.expect_response(lambda response: response.url.endswith("/runs") and response.status == 202):
                    page.get_by_role("button", name="Optimize schedule").click()
                assert process_one(database, artifacts)
                playwright.expect(page.locator("#added")).to_have_text("17,289")
                playwright.expect(page.locator("#change")).to_have_text("+2,891 vs. published")
                page.locator("#day").select_option("2026-12-08")
                page.locator("#layer").select_option("published")
                playwright.expect(page.locator("#van-details")).to_have_text("Eastside · 08:00–13:15")
                page.locator("#areas").select_option("Baker")
                playwright.expect(page.locator("#area-details")).to_contain_text("Baker")
                page.get_by_role("button", name="Approve").click()
                playwright.expect(page.get_by_text("Approved by Denver planner.")).to_be_visible()
                with page.expect_download() as exported:
                    page.get_by_role("button", name="Download CSV").click()
                assert len(exported.value.path().read_text(encoding="utf-8").splitlines()) == 5
                page.set_viewport_size({"width": 390, "height": 840})
                playwright.expect(page.locator("#map")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                assert not errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            database.engine.dispose()
