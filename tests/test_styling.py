"""Optional browser regression test. Install playwright and its Chromium to run."""
import os

import pytest

from .helpers import call, png

playwright = pytest.importorskip("playwright.sync_api")


def assert_footer(page, parent):
    page.wait_for_function("""parent => {
        const bar = document.querySelector('#worker-bar');
        const rect = bar.getBoundingClientRect();
        return bar.parentElement.matches(parent) && Math.abs(rect.bottom-innerHeight) < 1 &&
            bar.contains(document.elementFromPoint(10, innerHeight-8));
    }""", arg=parent)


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
        assert_footer(page, "body")
        # Check both states in one browser task so the live polling timer cannot race the fixture.
        warning, offered, cleared = page.evaluate("""() => {
          const s = {worker_online:true, analysis_online:false, active:[],running:0,
                     pending:2, eta_seconds:null, waiting_for:{selection:2}};
          workerStatus(s);
          const warning = $("#status").innerText, offered = $("#worker-download").offsetWidth > 0;
          workerStatus({...s, pending:0, waiting_for:{}});
          return [warning, offered, $("#worker-download").hidden];
        }""")
        assert "Update worker for garment cutouts" in warning and "analysis" not in warning.lower()
        assert offered and cleared
        page.locator("#rail .magnify").first.focus()
        page.locator("#rail .magnify").first.click()
        page.click("#zoom-close")
        assert not page.locator("#composition img").count()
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


def test_add_zoom_and_refresh(base):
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
        page.click("#review .single")
        page.wait_for_selector("#fields")
        assert page.locator("#item-dlg").bounding_box()["width"] >= 900
        assert page.locator("#fields").bounding_box()["x"] > page.locator("#item-media").bounding_box()["x"]
        page.set_viewport_size({"width": 390, "height": 844})
        assert not page.locator("#selection, #whole, [name=shot]").count()
        page.select_option("#item-form [name=category]", "shoes")
        page.click("#preview")
        page.click("#larger")
        assert page.inner_text("#actual") == "150%"
        assert_footer(page, "#zoom")
        page.keyboard.press("Escape")
        page.wait_for_selector("#zoom", state="hidden")
        assert_footer(page, "#item-dlg")
        page.click("#item-save")
        page.wait_for_selector('#rail button[title="Shoes"]')
        job = call(base, "POST", "/api/worker/claim?selection=1")[1]
        assert job["focus"] is None and job["category"] == "shoes"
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
        assert_footer(page, "#catalog")
        page.click("#before-photo")
        assert_footer(page, "#zoom")
        page.click("#zoom-close")
        assert_footer(page, "#catalog")
        page.click('#catalog-choice [value="original"]')
        assert page.get_attribute("#transparent-download", "href") != page.locator(".proposal img").first.get_attribute("src")
        page.click('#catalog-choice [value="flatlay"]')
        page.wait_for_function('document.querySelector("#after-photo").naturalWidth === 1200')
        assert page.get_attribute("#transparent-download", "href") == page.locator(".proposal img").first.get_attribute("src")
        assert page.get_attribute("#before-photo", "src") != page.get_attribute("#after-photo", "src")
        page.click("#apply-finish")
        assert_footer(page, "#review")
        page.locator(".proposal [name=name]").first.fill("My shirt")
        page.locator(".proposal [name=use]").last.uncheck()
        page.evaluate("refreshImports()")
        page.click(".approve")
        page.wait_for_selector("#review", state="hidden")
        saved = call(base, "GET", f"/api/profiles/{pid}/items")[1]
        assert len(saved) == 1 and saved[0]["name"] == "My shirt"
        assert saved[0]["finish"] == "flatlay" and saved[0]["flatlay_url"]
        assert saved[0]["cutout_url"] and saved[0]["season"] == "summer"
        page.click('[data-view="clothes"]')
        page.click("#grid button")
        page.select_option("#fields [name=garment_type]", "skirt")
        assert page.input_value("#fields [name=category]") == "bottom"
        page.select_option("#fields [name=garment_length]", "midi")
        page.fill("#fields [name=length_cm]", "78")
        page.click("#cut-retry")
        page.wait_for_selector("#item-dlg", state="hidden")
        job = worker.Client(base).claim(["cutout"])
        assert job["garment_type"] == "skirt" and job["garment_length"] == "midi"
        assert job["length_cm"] == 78 and job["reference_url"] == saved[0]["cutout_url"]
        browser.close()
        call(base, "DELETE", f"/api/profiles/{pid}")


def test_hangers_and_look_ignore_transparent_padding(base):
    import io
    from PIL import Image
    from .helpers import drain
    from tools.worker.worker import Client

    drain(base)
    client = Client(base)
    pid = call(base, "POST", "/api/profiles", {"name": "Proportions"})[1]["id"]
    root = f"/api/profiles/{pid}"
    for category, bounds in [("top", (45, 80, 175, 200)), ("bottom", (10, 4, 90, 184)),
                              ("shoes", (40, 100, 160, 140))]:
        call(base, "POST", root + "/items", fields={"name": category, "category": category}, photo=png())
        image = Image.new("RGBA", (240, 240))
        image.paste("navy", bounds)
        out = io.BytesIO()
        image.save(out, "PNG")
        client.complete(client.claim(["cutout"]), out.getvalue())
    with playwright.sync_playwright() as pw:
        executable = os.getenv("CHROMIUM_PATH", pw.chromium.executable_path)
        if not os.path.isfile(executable):
            pytest.skip("Chromium is not installed")
        browser = pw.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": 1360, "height": 860})
        page.set_default_timeout(5000)
        page.add_init_script(f"localStorage.setItem('profile', '{pid}')")
        page.goto(base)
        for category, anchor, offset in [("top", "shoulders", 15), ("bottom", "clips", 25)]:
            card = page.locator(f'#rail button[title="{category}"]')
            scene = card.locator(".hanger").bounding_box()
            piece = card.locator("." + anchor).bounding_box()
            assert piece["y"] - scene["y"] == pytest.approx(offset, abs=1)
            assert card.locator("img").bounding_box()["y"] < piece["y"]
            card.click()
        page.click('#sections button:text("Shoes")')
        page.click("#rail button[data-id]")
        for width in (1360, 390):
            page.set_viewport_size({"width": width, "height": 850})
            boxes = [page.locator(f'#composition [data-category="{c}"]:visible').bounding_box()
                     for c in ("top", "bottom", "shoes")]
            top, bottom, shoes = boxes
            assert 2 < bottom["y"] - top["y"] - top["height"] < 6
            assert 0 < shoes["y"] - bottom["y"] - bottom["height"] < 6
            assert shoes["width"] < 1.3 * bottom["width"]
            assert abs(top["x"] + top["width"]/2 - bottom["x"] - bottom["width"]/2) < 1
        def dimensions(length, cm=None):
            page.evaluate("""([hem,cm]) => {
                const b = selection().find(i => i.category === 'bottom');
                Object.assign(b, {garment_type:'skirt',garment_length:hem,length_cm:cm});
                showLook();
            }""", [length, cm])
            return [page.locator(f'#composition [data-category="{c}"]:visible').bounding_box()
                    for c in ("bottom", "shoes")]
        mini, shoe1 = dimensions("mini")
        maxi, shoe2 = dimensions("maxi")
        measured, _ = dimensions("mini", 84)
        assert maxi["height"] > 2 * mini["height"]
        assert measured["height"] == pytest.approx(2*mini["height"], abs=1)
        assert shoe1["y"] == pytest.approx(shoe2["y"], abs=2)
        page.click("#composition [data-category=top] img")
        assert_footer(page, "#zoom")
        browser.close()
    call(base, "DELETE", root)
