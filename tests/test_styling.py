"""Optional browser regression test. Install playwright and its Chromium to run."""
import os

import pytest

from .helpers import call, png

playwright = pytest.importorskip("playwright.sync_api")


def test_styling(base):
    with playwright.sync_playwright() as pw:
        executable = os.getenv("CHROMIUM_PATH", pw.chromium.executable_path)
        if not os.path.isfile(executable):
            pytest.skip("Chromium is not installed")
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page()
        page.set_default_timeout(4000)
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        _, profile = call(base, "POST", "/api/profiles", body={"name": "Styling test"})
        pid = profile["id"]
        for category in ("top", "bottom", "one-piece", "shoes", "outerwear"):
            status, _ = call(base, "POST", f"/api/profiles/{pid}/items",
                             fields={"name": category, "category": category}, photo=png())
            assert status == 201
        page.route("https://geocoding-api.open-meteo.com/**", lambda route: route.fulfill(
            json={"results": [{"name": "Warsaw", "latitude": 52, "longitude": 21}]}))
        page.route("https://api.open-meteo.com/**", lambda route: route.fulfill(
            json={"current": {"temperature_2m": 5}, "daily": {"precipitation_probability_max": [60]}}))
        page.add_init_script(f"localStorage.setItem('profile', '{pid}')")
        page.goto(base)
        page.click('#rail button[title="top"]')
        page.click('#rail button[title="bottom"]')
        assert page.locator("#composition img").count() == 2
        page.click('#rail button[title="one-piece"]')
        assert page.locator("#composition img").count() == 1
        page.click('#sections button:text("Shoes")')
        page.click("#rail button")
        page.fill("#look-name", "Weekend")
        page.click("#save-look")
        page.click('#favorites button:has-text("Weekend")')
        assert page.input_value("#outfit-name") == "Weekend"
        page.click("#outfit-cancel")
        page.click("#weather")
        page.fill("#city", "Warsaw")
        page.click('#city-form button:text("Search")')
        page.click("#matches button")
        page.wait_for_selector('#weather:text("Warsaw")')
        page.click("#suggest")
        assert page.locator('#composition img[alt="outerwear"]').count() == 1
        for width in (1200, 1024, 768, 390, 320):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.body.scrollWidth") <= width
        assert not errors
        browser.close()
        call(base, "DELETE", f"/api/profiles/{pid}")
