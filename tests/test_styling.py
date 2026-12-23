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


def test_add_select_and_refresh(base):
    from .helpers import drain
    import io
    from PIL import Image

    drain(base)
    with playwright.sync_playwright() as pw:
        executable = os.getenv("CHROMIUM_PATH", pw.chromium.executable_path)
        if not os.path.isfile(executable):
            pytest.skip("Chromium is not installed")
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5000)
        _, profile = call(base, "POST", "/api/profiles", body={"name": "Upload test"})
        pid = profile["id"]
        page.add_init_script(f"localStorage.setItem('profile', '{pid}')")
        page.goto(base)
        page.click("#upload")
        assert page.locator("#item-dlg").bounding_box()["width"] <= 390
        page.set_input_files("#pick input:not([capture])", {
            "name": "street.png", "mimeType": "image/png", "buffer": png(600, 800)})
        page.set_viewport_size({"width": 1280, "height": 850})
        page.click("#review .manual")
        page.wait_for_selector("#fields")
        assert page.locator("#item-dlg").bounding_box()["width"] >= 900
        assert page.locator("#fields").bounding_box()["x"] > page.locator("#item-media").bounding_box()["x"]
        page.set_viewport_size({"width": 390, "height": 844})
        page.select_option("#item-form [name=shot]", "worn")
        page.select_option("#item-form [name=category]", "shoes")
        page.locator("#preview").scroll_into_view_if_needed()
        box = page.locator("#preview").bounding_box()
        page.mouse.move(box["x"] + box["width"] * .2, box["y"] + box["height"] * .4)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * .9, box["y"] + box["height"] * .8, steps=4)
        page.mouse.up()
        page.click("#item-save")
        page.wait_for_selector('#rail button[title="Shoes"]')
        job = call(base, "POST", "/api/worker/claim?selection=1")[1]
        assert job["focus"] == pytest.approx([.2, .4, .9, .8], abs=.01)
        assert job["shot"] == "worn" and job["category"] == "shoes"
        page.click('[data-view="clothes"]')
        page.click("#grid button")
        page.fill("#item-form [name=name]", "In progress")
        out = io.BytesIO()
        img = Image.new("RGBA", (60, 60))
        img.paste("black", (10, 10, 50, 50))
        img.save(out, "PNG")
        assert call(base, "POST", job["complete_url"], photo=out.getvalue(), field="result")[0] == 200
        page.evaluate("pollStatus()")
        page.wait_for_selector('#cutout[src$="_cut.png"]')
        assert page.input_value("#item-form [name=name]") == "In progress"
        page.set_viewport_size({"width": 1100, "height": 800})
        assert page.locator("#item-dlg").bounding_box()["width"] >= 900
        assert page.evaluate("document.querySelector('#item-dlg').scrollWidth <= document.querySelector('#item-dlg').clientWidth")
        page.click("#item-cancel")
        page.wait_for_selector('#grid img[src$="_cut.png"]')
        browser.close()
        call(base, "DELETE", f"/api/profiles/{pid}")


def test_review_drafts_and_worker_status(base):
    from .test_imports import proposals
    from .test_reconstruction import fake_edit
    from .helpers import drain
    from tools.worker import worker

    drain(base)
    with playwright.sync_playwright() as pw:
        executable = os.getenv("CHROMIUM_PATH", pw.chromium.executable_path)
        if not os.path.isfile(executable):
            pytest.skip("Chromium is not installed")
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(6000)
        _, profile = call(base, "POST", "/api/profiles", body={"name": "Review test"})
        pid = profile["id"]
        page.add_init_script(f"localStorage.setItem('profile', '{pid}')")
        page.goto(base)
        page.click("#upload")
        page.set_input_files("#pick input:not([capture])", {
            "name": "street.png", "mimeType": "image/png", "buffer": png(600, 800)})
        page.wait_for_selector(".batch[data-status=pending]")
        page.click("#review-close")
        assert worker.run_once(worker.Client(base), worker.Engines(analyze=proposals, reconstruct=fake_edit, remove=worker.threshold_remover))
        page.reload()
        page.click("#review-open")
        page.wait_for_selector(".approve")
        assert "Worker online" in page.inner_text("#status")
        assert page.locator(".proposal").count() == 2
        assert page.evaluate("document.querySelector('#review').scrollWidth <= document.querySelector('#review').clientWidth")
        assert page.locator(".proposal [name=color]").first.input_value() == "Blue"
        assert page.locator(".proposal [name=finish]").first.input_value() == "flatlay"
        page.locator(".proposal .compare-button").first.click()
        page.click('#catalog-choice [value="original"]')
        assert page.get_attribute("#transparent-download", "href") != page.locator(".proposal img").first.get_attribute("src")
        page.click('#catalog-choice [value="flatlay"]')
        page.wait_for_function('document.querySelector("#after-photo").naturalWidth === 1200')
        assert page.get_attribute("#transparent-download", "href") == page.locator(".proposal img").first.get_attribute("src")
        assert page.get_attribute("#before-photo", "src") != page.get_attribute("#after-photo", "src")
        page.click("#apply-finish")
        page.locator(".proposal [name=name]").first.fill("My shirt")
        page.locator(".proposal [name=use]").last.uncheck()
        page.evaluate("refreshImports()")
        page.click(".approve")
        page.wait_for_selector("#review", state="hidden")
        saved = call(base, "GET", f"/api/profiles/{pid}/items")[1]
        assert len(saved) == 1 and saved[0]["name"] == "My shirt"
        assert saved[0]["finish"] == "flatlay" and saved[0]["flatlay_url"]
        assert saved[0]["cutout_url"] and saved[0]["season"] == "summer"
        browser.close()
        call(base, "DELETE", f"/api/profiles/{pid}")
