import sys
import types
from PIL import Image
import numpy as np
from tools.worker import worker, analysis_engine
from tests.helpers import call, drain, png


def proposals(photo, engines, job):
    for_name = [("top", "Blue shirt"), ("bottom", "Blue jeans")]
    result = []
    for cat, name in for_name:
        cut = Image.new("RGBA", (90, 90))
        cut.paste("blue", (12, 12, 80, 80))
        result.append((dict(category=cat, name=name, color="Blue", season="summer", shot="worn",
                            focus=[.1, .2, .8, .9]), cut))
    return result


def queue(base, name):
    drain(base)
    pid = call(base, "POST", "/api/profiles", {"name": name})[1]["id"]
    root = f"/api/profiles/{pid}"
    code, row = call(base, "POST", root + "/imports", fields={}, photo=png())
    assert code == 201 and row["status"] == "pending"
    return root, root + "/imports/" + str(row["id"])


def test_batch_review_is_atomic_and_items_are_independent(base):
    root, path = queue(base, "Auto batch")
    client = worker.Client(base)
    assert client.claim(["cutout"]) is None
    assert worker.run_once(client, worker.Engines(analyze=proposals))
    assert call(base, "GET", root + "/items")[1] == []
    draft = call(base, "GET", root + "/imports")[1][0]
    assert draft["status"] == "ready" and len(draft["parts"]) == 2
    selected = [dict(part, index=i) for i, part in enumerate(draft["parts"])]
    selected[0]["name"] = "Edited name"
    assert call(base, "POST", path + "/approve", {"items": [selected[0]]*2})[0] == 400
    assert call(base, "GET", root + "/items")[1] == []
    assert call(base, "POST", path + "/approve", {"items": selected})[0] == 200
    assert call(base, "POST", path + "/approve", {"items": selected})[0] == 404
    assert call(base, "GET", draft["photo_url"])[0] == 404
    rows = call(base, "GET", root + "/items")[1]
    assert len(rows) == 2 and rows[1]["name"] == "Edited name"
    assert all(r["cutout_status"] == "done" for r in rows)
    call(base, "DELETE", "/api/items/" + str(rows[0]["id"]))
    for key in ["photo_url", "thumb_url", "cutout_url"]:
        assert call(base, "GET", rows[1][key])[0] == 200
    assert client.claim(["cutout", "analyze"]) is None


def test_import_retry_and_offline_estimate(base, monkeypatch):
    from app import main
    root, path = queue(base, "Retry batch")
    monkeypatch.setattr(main, "WORKER_SEEN", {"t": 0, "selection": 0, "render": 0})
    s = call(base, "GET", "/api/status")[1]
    assert not s["worker_online"] and s["eta_seconds"] is None
    client = worker.Client(base)
    job = client.claim(["analyze"])
    s = call(base, "GET", "/api/status")[1]
    assert s["analysis_online"] and s["running"] == 1 and s["eta_seconds"] is not None
    client.fail(job, "Download failed")
    assert call(base, "GET", root + "/imports")[1][0]["error"] == "Download failed"
    assert call(base, "POST", path + "/retry")[0] == 200
    current = client.claim(["analyze"])
    assert call(base, "POST", job["fail_url"], {"error": "late"})[0] == 409
    assert call(base, "POST", path + "/discard")[0] == 200
    assert call(base, "GET", current["photo_url"])[0] == 404
    assert call(base, "GET", root + "/imports")[1] == []


def test_auto_masks_exclude_person_and_pair_hidden_legs():
    photo = Image.new("RGB", (200, 300), "blue")
    logits = np.zeros((18, 300, 200), dtype=np.float32)
    logits[11, 5:60, 75:125] = 8
    logits[4, 60:156, 45:155] = 8
    logits[6, 158:280, 56:90] = 8
    logits[6, 158:280, 110:144] = 8
    def forbidden(img):
        raise AssertionError("A person must not be handled by the flat lay remover")
    rows = analysis_engine.extract(photo, logits, forbidden, worker.isolate,
                                   lambda img, allowed: {"category": allowed[0]})
    assert [meta["category"] for meta, _ in rows] == ["top", "bottom"]
    assert rows[0][1].getchannel("A").histogram()[255] == 110*96
    assert rows[1][1].getchannel("A").histogram()[255] == 2*34*122


def test_flat_objects_separate():
    image = Image.new("RGBA", (400, 200))
    image.paste("red", (15, 20, 150, 180))
    image.paste("blue", (190, 20, 380, 180))
    logits = np.zeros((18, 10, 10), dtype=np.float32)
    rows = analysis_engine.extract(image.convert("RGB"), logits, lambda img: image, worker.isolate,
                                   lambda img, allowed: {"color": analysis_engine.dominant_color(img)})
    assert len(rows) == 2 and all(r[0]["shot"] == "flat" for r in rows)
    assert rows[0][0]["color"] != rows[1][0]["color"]


def test_windows_missing_cuda_falls_back_before_loading_session(monkeypatch, capsys):
    import ctypes
    ort = types.SimpleNamespace(get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setattr(worker.sys, "platform", "win32")
    def missing(name):
        raise OSError("DLL missing")
    monkeypatch.setattr(ctypes, "WinDLL", missing, raising=False)
    assert worker.providers() == ["CPUExecutionProvider"]
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert worker.providers("cpu") == ["CPUExecutionProvider"]
    assert not capsys.readouterr().out


def test_windows_torch_is_loaded_before_onnx_session(monkeypatch):
    import ctypes
    calls = []
    monkeypatch.setattr(worker.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda path: types.SimpleNamespace(cuInit=lambda flag: 0), raising=False)
    monkeypatch.setattr(worker, "check_torch", lambda: calls.append("torch"))
    def providers():
        calls.append("ort")
        return [worker.CUDA]
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(get_available_providers=providers))
    assert worker.providers() == [worker.CUDA, *worker.CPU]
    assert calls == ["torch", "ort"]


def test_gpu_warmup_and_fallback(monkeypatch, capsys):
    import pytest
    monkeypatch.setattr(worker, "providers", lambda device: [worker.CUDA, *worker.CPU])
    calls = []
    def build(kind, execution):
        def run(image):
            calls.append((kind, execution[0]))
            if execution[0] == worker.CUDA and kind == "remove":
                raise RuntimeError("CUDNN_STATUS_SUBLIBRARY_LOADING_FAILED")
        return run
    monkeypatch.setattr(worker, "make_segmenter", lambda execution: build("segment", execution))
    monkeypatch.setattr(worker, "make_remover", lambda model, execution: build("remove", execution))
    remove, segment, gpu = worker.prepare_analysis("isnet-general-use", "auto")
    assert not gpu and "inference OK" not in capsys.readouterr().out
    remove(None)
    segment(None)
    assert calls == [("segment", worker.CUDA), ("remove", worker.CUDA),
                     ("remove", worker.CPU[0]), ("segment", worker.CPU[0])]
    with pytest.raises(RuntimeError, match="CUDNN_STATUS"):
        worker.prepare_analysis("isnet-general-use", "auto", strict=True)


def test_gpu_silent_fallback_is_not_reported_as_success():
    import pytest
    session = types.SimpleNamespace(get_providers=lambda: worker.CPU)
    with pytest.raises(RuntimeError, match="fell back"):
        worker.check_provider(session, [worker.CUDA, *worker.CPU])


def test_legacy_worker_two_waiting_jobs_and_upgrade(base, monkeypatch):
    from app import main
    root, path = queue(base, "Worker upgrade")
    monkeypatch.setattr(main, "WORKER_SEEN", {})
    for name in ("One", "Two"):
        assert call(base, "POST", root + "/items", fields={"name": name, "category": "top",
                                                           "shot": "worn"}, photo=png())[0] == 201
    legacy = "/api/worker/claim?kinds=cutout,render"
    assert call(base, "POST", legacy)[0] == 204
    status = lambda: call(base, "GET", "/api/status")[1]
    assert status()["waiting_for"] == {"analyze": 1, "selection": 2}
    assert call(base, "POST", path + "/discard")[0] == 200
    s = status()
    assert s["worker_online"] and s["pending"] == 2 and not s["running"]
    assert s["waiting_for"] == {"selection": 2} and not s["needs_analysis_worker"]
    assert s["eta_seconds"] is None
    client = worker.Client(base)
    def segment(image, category):
        mask = Image.new("L", image.size)
        mask.paste(255, (20, 20, 95, 95))
        return mask
    engines = worker.Engines(segment=segment, analyze=proposals)
    for remaining in (1, 0):
        assert worker.run_once(client, engines)
        s = status()
        assert s["pending"] == remaining and s["waiting_for"] == {}
        assert s["eta_seconds"] is not None
    assert all(r["cutout_status"] == "done" for r in call(base, "GET", root + "/items")[1])
    call(base, "DELETE", root)


def test_matching_worker_download(base):
    import io
    import zipfile
    from pathlib import Path
    code, data = call(base, "GET", "/worker.zip")
    assert code == 200
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert set(archive.namelist()) == {"setup.bat", "run.bat", "worker.py", "reconstruct.py",
                                         "analysis_engine.py", "README.md"}
        for name in archive.namelist():
            assert archive.read(name) == (Path(worker.__file__).parent / name).read_bytes()
