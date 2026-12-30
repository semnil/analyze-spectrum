"""Integration tests: real HTTPServer + analysis pipeline (no pywebview)."""

import json
import shutil
import sys
import threading
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure webview mock is in place before gui module is first imported
if "webview" not in sys.modules:
    sys.modules["webview"] = MagicMock()

import analyze_spectrum.gui as _gui_mod  # noqa: E402
from analyze_common.server import MAX_TRACKS  # noqa: E402

# Integration suite drives the real analysis pipeline, which shells out to
# ffprobe/ffmpeg.  Skip the whole module when either binary is missing so CI
# machines without the bundled build_assets/bin on PATH do not fail.
pytestmark = pytest.mark.skipif(
    shutil.which("ffprobe") is None or shutil.which("ffmpeg") is None,
    reason="ffprobe/ffmpeg not available",
)


@pytest.fixture(scope="module")
def _server():
    """Start the HTTP server once per module on a random port."""
    server = HTTPServer(("127.0.0.1", 0), _gui_mod.AnalyzeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}", _gui_mod
    server.shutdown()


@pytest.fixture(autouse=True)
def _clear_cache():
    """Clear result cache between tests."""
    _gui_mod._result_cache.clear()
    _gui_mod._result_cache_data.clear()
    yield
    _gui_mod._result_cache.clear()
    _gui_mod._result_cache_data.clear()


def _post(base_url, path, body=None):
    """Send a POST request and return (status, body).

    Uses http.client directly to avoid a urllib-vs-HTTPServer keep-alive race
    where the server closes the connection before urllib finishes reading the
    response body, producing a sporadic ConnectionResetError.
    """
    from http.client import HTTPConnection
    from urllib.parse import urlsplit

    parsed = urlsplit(base_url)
    data = json.dumps(body or {}).encode()
    # /compare is silent while it fits the EQ filters, which passes 30 seconds on a busy machine.
    conn = HTTPConnection(parsed.hostname, parsed.port, timeout=300)
    try:
        conn.request(
            "POST",
            path,
            body=data,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(data)),
                "Connection": "close",
            },
        )
        resp = conn.getresponse()
        raw = resp.read().decode()
        return resp.status, raw
    finally:
        conn.close()


def _parse_ndjson(raw: str) -> list[dict]:
    """Parse NDJSON response into list of events."""
    events = []
    for line in raw.strip().split("\n"):
        line = line.strip()
        if line:
            events.append(json.loads(line))
    return events


class TestAnalyzeEndpoint:
    def test_missing_url_returns_400(self, _server):
        base, _ = _server
        status, raw = _post(base, "/analyze", {})
        assert status == 400
        assert "url" in json.loads(raw).get("error", "").lower()

    def test_analyze_local_wav(self, _server, wav_file):
        base, _ = _server
        status, raw = _post(base, "/analyze", {"url": wav_file})
        assert status == 200
        events = _parse_ndjson(raw)
        result_events = [e for e in events if e["type"] == "result"]
        assert len(result_events) == 1
        data = result_events[0]["data"]
        assert "spectrum" in data
        assert "bands" in data
        assert "summary" in data
        assert data["sample_rate"] == 48000
        assert data["meta"]["source"] == wav_file
        assert data["meta"]["schema_version"] >= 1

    def test_analyze_returns_progress_events(self, _server, wav_file):
        base, _ = _server
        _, raw = _post(base, "/analyze", {"url": wav_file})
        events = _parse_ndjson(raw)
        stages = [e.get("stage") for e in events if e["type"] == "progress"]
        assert "pcm" in stages
        assert "analyze" in stages

    def test_analyze_with_duration(self, _server, tmp_path):
        """Duration limit extracts middle portion of a longer file."""
        from tests.conftest import _make_wav_bytes
        # 5-second file, request 0.05 minutes (3 seconds)
        long_wav = str(tmp_path / "long.wav")
        with open(long_wav, "wb") as f:
            f.write(_make_wav_bytes(440.0, 5.0))
        base, _ = _server
        status, raw = _post(base, "/analyze", {"url": long_wav, "duration": 0.05})
        assert status == 200
        events = _parse_ndjson(raw)
        result = [e for e in events if e["type"] == "result"][0]["data"]
        assert result["duration_sec"] <= 3.5

    def test_analyze_invalid_duration(self, _server, wav_file):
        base, _ = _server
        status, raw = _post(base, "/analyze", {"url": wav_file, "duration": -1})
        assert status == 400

    def test_analyze_nonexistent_file(self, _server):
        base, _ = _server
        status, raw = _post(base, "/analyze", {"url": "/nonexistent/file.wav"})
        assert status == 200  # NDJSON stream starts, error sent as event
        events = _parse_ndjson(raw)
        error_events = [e for e in events if e["type"] == "error"]
        assert len(error_events) >= 1

    def test_analyze_cache_hit(self, _server, wav_file):
        base, gui_mod = _server
        # First request — cache miss
        _, raw1 = _post(base, "/analyze", {"url": wav_file})
        events1 = _parse_ndjson(raw1)
        stages1 = [e.get("stage") for e in events1 if e["type"] == "progress"]
        assert "analyze" in stages1

        # Second request — cache hit
        _, raw2 = _post(base, "/analyze", {"url": wav_file})
        events2 = _parse_ndjson(raw2)
        stages2 = [e.get("stage") for e in events2 if e["type"] == "progress"]
        assert "cache" in stages2
        assert "analyze" not in stages2

        # Results should be identical
        r1 = [e for e in events1 if e["type"] == "result"][0]["data"]
        r2 = [e for e in events2 if e["type"] == "result"][0]["data"]
        assert r1["spectrum"] == r2["spectrum"]


class TestDurationRecord:
    def test_analysis_with_a_duration_records_it(self, _server, tmp_path):
        from tests.conftest import _make_wav_bytes

        longer = tmp_path / "longer.wav"
        longer.write_bytes(_make_wav_bytes(440.0, 2.0))
        base, _ = _server
        _, raw = _post(base, "/analyze", {"url": str(longer), "duration": 0.02})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]
        assert data["duration_sec"] == pytest.approx(1.2, abs=0.001)
        assert data["meta"]["duration_min"] == 0.02

    def test_analysis_of_a_source_shorter_than_the_duration_records_none(self, _server, wav_file):
        base, _ = _server
        _, raw = _post(base, "/analyze", {"url": wav_file, "duration": 1})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]
        assert data["duration_sec"] == pytest.approx(0.5, abs=0.001)
        assert "duration_min" not in data["meta"]

    def test_full_length_analysis_records_none(self, _server, wav_file):
        base, _ = _server
        _, raw = _post(base, "/analyze", {"url": wav_file})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]
        assert "duration_min" not in data["meta"]

    def test_comparison_with_a_duration_records_it_on_each_track(self, _server, tmp_path):
        from tests.conftest import _make_wav_bytes

        first, second = tmp_path / "first.wav", tmp_path / "second.wav"
        first.write_bytes(_make_wav_bytes(440.0, 2.0))
        second.write_bytes(_make_wav_bytes(1000.0, 2.0))
        base, _ = _server
        _, raw = _post(base, "/compare", {"sources": [str(first), str(second)], "duration": 0.02})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "compare_result"][0]["data"]
        assert [track["meta"]["duration_min"] for track in data["tracks"]] == [0.02, 0.02]
        assert data["meta"]["duration_min"] == 0.02

    def test_comparison_of_sources_shorter_than_the_duration_records_none(self, _server, wav_file, wav_file_b):
        base, _ = _server
        _, raw = _post(base, "/compare", {"sources": [wav_file, wav_file_b], "duration": 1})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "compare_result"][0]["data"]
        assert ["duration_min" in track["meta"] for track in data["tracks"]] == [False, False]
        assert "duration_min" not in data["meta"]

    @pytest.mark.parametrize("path, body, kind", [
        ("/analyze", lambda wav, other: {"url": wav}, "result"),
        ("/compare", lambda wav, other: {"sources": [wav, other]}, "compare_result"),
    ], ids=["analyze", "compare"])
    def test_source_estimated_too_short_is_analyzed_to_its_end(self, _server, wav_file, wav_file_b, monkeypatch, path, body, kind):
        base, gui_mod = _server
        monkeypatch.setattr(gui_mod, "probe_info", lambda source: (1, 0.2))
        _, raw = _post(base, path, {**body(wav_file, wav_file_b), "duration": 0.01})
        data = [e for e in _parse_ndjson(raw) if e["type"] == kind][0]["data"]
        track = data["tracks"][0] if kind == "compare_result" else data
        assert track["duration_sec"] == pytest.approx(0.5, abs=0.001)
        assert "duration_min" not in track["meta"]

    def test_comparison_that_cut_only_one_track_records_it(self, _server, wav_file, tmp_path):
        from tests.conftest import _make_wav_bytes

        longer = tmp_path / "longer.wav"
        longer.write_bytes(_make_wav_bytes(1000.0, 2.0))
        base, _ = _server
        _, raw = _post(base, "/compare", {"sources": [str(longer), wav_file], "duration": 0.02})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "compare_result"][0]["data"]
        assert ["duration_min" in track["meta"] for track in data["tracks"]] == [True, False]
        assert data["meta"]["duration_min"] == 0.02


class TestCompareEndpoint:
    def test_compare_needs_two_sources(self, _server, wav_file):
        base, _ = _server
        status, raw = _post(base, "/compare", {"sources": [wav_file]})
        assert status == 400

    def test_compare_refuses_more_than_max_tracks(self, _server, wav_file):
        base, _ = _server
        status, _ = _post(base, "/compare", {"sources": [wav_file] * (MAX_TRACKS + 1)})
        assert status == 400

    def test_compare_two_tracks(self, _server, wav_file, wav_file_b):
        base, _ = _server
        status, raw = _post(base, "/compare", {"sources": [wav_file, wav_file_b]})
        assert status == 200
        events = _parse_ndjson(raw)
        compare_events = [e for e in events if e["type"] == "compare_result"]
        assert len(compare_events) == 1
        data = compare_events[0]["data"]
        assert len(data["tracks"]) == 2
        assert len(data["transfer_functions"]) == 1
        tf = data["transfer_functions"][0]
        assert "freqs" in tf
        assert "delta_db" in tf

    def test_compare_uses_cache(self, _server, wav_file, wav_file_b):
        base, _ = _server
        # Pre-analyze wav_file to populate cache
        _post(base, "/analyze", {"url": wav_file})

        # Compare should use cache for wav_file
        _, raw = _post(base, "/compare", {"sources": [wav_file, wav_file_b]})
        events = _parse_ndjson(raw)
        stages = [e.get("stage") for e in events if e["type"] == "progress"]
        assert "cache" in stages  # wav_file served from cache

    def test_compare_meta_sources(self, _server, wav_file, wav_file_b):
        base, _ = _server
        _, raw = _post(base, "/compare", {"sources": [wav_file, wav_file_b]})
        events = _parse_ndjson(raw)
        data = [e for e in events if e["type"] == "compare_result"][0]["data"]
        assert data["meta"]["sources"] == [wav_file, wav_file_b]


class TestSaveEndpoint:
    def test_save_missing_data(self, _server):
        base, _ = _server
        status, _ = _post(base, "/save", {"filename": "test.json"})
        assert status == 400

    def test_save_cancel_dialog(self, _server):
        base, gui_mod = _server
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = None
        status, raw = _post(base, "/save", {"data": {"x": 1}, "filename": "t.json"})
        assert status == 200
        assert json.loads(raw)["saved"] is False

    def test_save_writes_file(self, _server, tmp_path):
        base, gui_mod = _server
        out = str(tmp_path / "result.json")
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = out
        data = {"spectrum": {"freqs": [100]}, "label": "test"}
        status, raw = _post(base, "/save", {"data": data, "filename": "r.json"})
        assert status == 200
        assert json.loads(raw)["saved"] is True
        saved = json.loads(Path(out).read_text(encoding="utf-8"))
        assert saved == data

    def test_save_from_cache(self, _server, wav_file, tmp_path):
        base, gui_mod = _server
        # Analyze to populate cache
        _post(base, "/analyze", {"url": wav_file})

        out = str(tmp_path / "cached.json")
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = out
        status, raw = _post(base, "/save", {
            "data": {"placeholder": True},
            "filename": "c.json",
            "source": wav_file,
            "duration": None,
        })
        assert status == 200
        assert json.loads(raw)["saved"] is True
        saved = json.loads(Path(out).read_text(encoding="utf-8"))
        assert "spectrum" in saved  # real data from cache, not placeholder


class TestLoadEndpoint:
    def test_load_cancel(self, _server):
        base, gui_mod = _server
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = None
        status, raw = _post(base, "/load", {})
        assert status == 200
        assert json.loads(raw)["loaded"] is False

    def test_load_single_json(self, _server, wav_file, tmp_path):
        base, gui_mod = _server
        # Create a valid analysis JSON
        _, raw = _post(base, "/analyze", {"url": wav_file})
        result_data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]

        json_path = str(tmp_path / "single.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(result_data, f)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [json_path]
        status, raw = _post(base, "/load", {})
        assert status == 200
        resp = json.loads(raw)
        assert resp["loaded"] is True
        assert resp["type"] == "single"
        assert resp["data"]["spectrum"] == result_data["spectrum"]

    def test_load_multi_json(self, _server, wav_file, wav_file_b, tmp_path):
        base, gui_mod = _server
        paths = []
        for wf in [wav_file, wav_file_b]:
            _, raw = _post(base, "/analyze", {"url": wf})
            data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]
            p = str(tmp_path / f"track_{len(paths)}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
            paths.append(p)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = paths
        status, raw = _post(base, "/load", {})
        assert status == 200
        resp = json.loads(raw)
        assert resp["loaded"] is True
        assert resp["type"] == "multi"
        assert len(resp["items"]) == 2

    def test_load_compare_json_rejected(self, _server, wav_file, wav_file_b, tmp_path):
        """/load answers 400 to a comparison result."""
        base, gui_mod = _server
        _, raw = _post(base, "/compare", {"sources": [wav_file, wav_file_b]})
        data = [e for e in _parse_ndjson(raw) if e["type"] == "compare_result"][0]["data"]

        json_path = str(tmp_path / "compare.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [json_path]
        status, raw = _post(base, "/load", {})
        assert status == 400
        assert "compare" in json.loads(raw)["error"].lower()

    @pytest.mark.parametrize("files", [1, 2], ids=["single", "multi"])
    @pytest.mark.parametrize("path, recorded", [
        ("/analyze", True), ("/analyze", False), ("/compare", True), ("/compare", False),
    ], ids=["analyze_recorded", "analyze_unrecorded", "compare_recorded", "compare_unrecorded"])
    def test_cli_json_answers_a_later_analysis_only_without_a_recorded_duration(
            self, _server, wav_file, wav_file_b, tmp_path, capsys, path, recorded, files):
        from analyze_spectrum.cli import main

        base, gui_mod = _server
        assert main([wav_file, "--duration", "0.005", "--json"]) == 0
        printed = capsys.readouterr().out
        data = json.loads(printed[printed.index("{"):])
        if not recorded:
            del data["meta"]["duration_min"]
        saved = tmp_path / "short.json"
        saved.write_text(json.dumps(data), encoding="utf-8")
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [str(saved)] * files
        status, raw = _post(base, "/load", {})
        assert status == 200
        assert json.loads(raw)["loaded"] is True

        if path == "/analyze":
            _, raw = _post(base, path, {"url": wav_file})
            events = _parse_ndjson(raw)
            track = [e for e in events if e["type"] == "result"][0]["data"]
        else:
            _, raw = _post(base, path, {"sources": [wav_file, wav_file_b]})
            events = _parse_ndjson(raw)
            track = [e for e in events if e["type"] == "compare_result"][0]["data"]["tracks"][0]
        assert track["duration_sec"] == pytest.approx(0.5 if recorded else 0.3, abs=0.001)

    def test_cli_json_of_a_source_shorter_than_its_duration_answers_a_later_analysis(self, _server, wav_file, tmp_path, capsys):
        from analyze_spectrum.cli import main

        base, gui_mod = _server
        assert main([wav_file, "--duration", "1", "--json"]) == 0
        printed = capsys.readouterr().out
        saved = tmp_path / "whole.json"
        saved.write_text(printed[printed.index("{"):], encoding="utf-8")
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [str(saved)]
        status, _ = _post(base, "/load", {})
        assert status == 200

        _, raw = _post(base, "/analyze", {"url": wav_file})
        assert [e["stage"] for e in _parse_ndjson(raw) if e["type"] == "progress"] == ["cache"]

    def _load_one(self, base, gui_mod, tmp_path, data, name):
        json_path = str(tmp_path / name)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [json_path]
        return _post(base, "/load", {})

    def _analyzed(self, base, wav):
        _, raw = _post(base, "/analyze", {"url": wav})
        return [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]

    def test_load_schema_outdated_url(self, _server, wav_file, tmp_path):
        """A result missing a rendered field, with a URL source, is outdated."""
        base, gui_mod = _server
        result_data = self._analyzed(base, wav_file)
        del result_data["summary"]["band_energy"]
        result_data["meta"]["source"] = "https://example.com/test"

        status, raw = self._load_one(base, gui_mod, tmp_path, result_data, "old_schema.json")
        assert status == 200
        resp = json.loads(raw)
        assert resp["loaded"] is True
        assert resp["schema_outdated"] is True
        assert resp["source_available"] is True

    def test_load_schema_outdated_missing_file(self, _server, wav_file, tmp_path):
        """Outdated result whose local source file no longer exists."""
        base, gui_mod = _server
        result_data = self._analyzed(base, wav_file)
        del result_data["bands"]
        result_data["meta"]["source"] = "/nonexistent/old_recording.wav"

        status, raw = self._load_one(base, gui_mod, tmp_path, result_data, "old_schema_missing.json")
        assert status == 200
        resp = json.loads(raw)
        assert resp["schema_outdated"] is True
        assert resp["source_available"] is False

    @pytest.mark.parametrize("version", [0, None])
    def test_load_complete_result_ignores_version_value(self, _server, wav_file, tmp_path, version):
        """A result with every rendered field loads as current and is cached,
        whatever meta.schema_version says or whether it is present."""
        base, gui_mod = _server
        result_data = self._analyzed(base, wav_file)
        src = f"/nonexistent/complete_{version}.wav"
        result_data["meta"]["source"] = src
        if version is None:
            del result_data["meta"]["schema_version"]
        else:
            result_data["meta"]["schema_version"] = version

        status, raw = self._load_one(base, gui_mod, tmp_path, result_data, "complete.json")
        assert status == 200
        resp = json.loads(raw)
        assert "schema_outdated" not in resp
        assert gui_mod._cache_get(src, None) is not None

    def test_load_outdated_result_not_cached(self, _server, wav_file, tmp_path):
        base, gui_mod = _server
        result_data = self._analyzed(base, wav_file)
        src = "/nonexistent/outdated_not_cached.wav"
        result_data["meta"]["source"] = src
        del result_data["summary"]["band_energy"]["air_5k_10k"]

        status, raw = self._load_one(base, gui_mod, tmp_path, result_data, "outdated.json")
        assert json.loads(raw)["schema_outdated"] is True
        assert gui_mod._cache_get(src, None) is None

    @pytest.mark.parametrize("version", ["1", 1.0, True, [1]])
    def test_load_non_int_schema_version_rejected(self, _server, wav_file, tmp_path, version):
        base, gui_mod = _server
        result_data = self._analyzed(base, wav_file)
        result_data["meta"]["schema_version"] = version

        status, raw = self._load_one(base, gui_mod, tmp_path, result_data, "bad_version.json")
        assert status == 400
        assert "schema_version" in json.loads(raw)["error"]

    def test_load_multi_caches_only_complete_items(self, _server, wav_file, wav_file_b, tmp_path):
        base, gui_mod = _server
        complete = self._analyzed(base, wav_file)
        complete["meta"]["source"] = "/nonexistent/multi_complete.wav"
        outdated = self._analyzed(base, wav_file_b)
        outdated["meta"]["source"] = "/nonexistent/multi_outdated.wav"
        del outdated["spectrum"]["psd_db"]
        paths = []
        for i, d in enumerate([complete, outdated]):
            p = str(tmp_path / f"multi_{i}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f)
            paths.append(p)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = paths
        status, raw = _post(base, "/load", {})
        assert status == 200
        assert len(json.loads(raw)["items"]) == 2
        assert gui_mod._cache_get("/nonexistent/multi_complete.wav", None) is not None
        assert gui_mod._cache_get("/nonexistent/multi_outdated.wav", None) is None

    def test_load_invalid_json(self, _server, tmp_path):
        base, gui_mod = _server
        bad = str(tmp_path / "bad.json")
        with open(bad, "w") as f:
            json.dump({"foo": "bar"}, f)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [bad]
        status, raw = _post(base, "/load", {})
        assert status == 400

    def test_load_caches_data(self, _server, wav_file, tmp_path):
        base, gui_mod = _server
        _, raw = _post(base, "/analyze", {"url": wav_file})
        result_data = [e for e in _parse_ndjson(raw) if e["type"] == "result"][0]["data"]

        gui_mod._result_cache.clear()  # clear cache

        json_path = str(tmp_path / "to_cache.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(result_data, f)

        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = [json_path]
        _post(base, "/load", {})

        # Should now be cached
        cached = gui_mod._cache_get(wav_file, None)
        assert cached is not None
        assert cached["spectrum"] == result_data["spectrum"]


class TestBrowseEndpoint:
    def test_browse_cancel(self, _server):
        base, gui_mod = _server
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = None
        status, raw = _post(base, "/browse", {})
        assert status == 200
        assert json.loads(raw)["selected"] is False

    def test_browse_select_file(self, _server, wav_file):
        base, gui_mod = _server
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.return_value = wav_file
        status, raw = _post(base, "/browse", {})
        assert status == 200
        result = json.loads(raw)
        assert result["selected"] is True
        assert result["path"] == wav_file

    def test_browse_dialog_lock_conflict(self, _server):
        base, gui_mod = _server
        gui_mod._dialog_lock.acquire()
        try:
            status, raw = _post(base, "/browse", {})
            assert status == 409
        finally:
            gui_mod._dialog_lock.release()

    def test_browse_dialog_exception(self, _server):
        base, gui_mod = _server
        gui_mod._window = MagicMock()
        gui_mod._window.create_file_dialog.side_effect = RuntimeError("dialog failed")
        status, raw = _post(base, "/browse", {})
        assert status == 500
        body = json.loads(raw)
        assert "dialog" in body["error"].lower()


class TestUploadEndpoint:
    def test_upload_empty_rejected(self, _server):
        """Upload with no content is rejected."""
        import urllib.request
        base, _ = _server
        req = urllib.request.Request(
            base + "/upload",
            data=b"",
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": "0",
                "X-Filename": "test.wav",
            },
        )
        try:
            resp = urllib.request.urlopen(req)
            status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
        assert status == 400

    def test_upload_bad_extension_rejected(self, _server):
        """Upload with unsupported extension is rejected."""
        import urllib.request
        base, _ = _server
        payload = b"\x00" * 100
        req = urllib.request.Request(
            base + "/upload",
            data=payload,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(payload)),
                "X-Filename": "malware.exe",
            },
        )
        try:
            resp = urllib.request.urlopen(req)
            status = resp.status
            raw = resp.read().decode()
        except urllib.error.HTTPError as e:
            status = e.code
            raw = e.read().decode()
        assert status == 400
        assert "unsupported" in raw.lower() or "file type" in raw.lower()

    def test_upload_wav_success(self, _server):
        """Upload a valid WAV file."""
        import urllib.request
        from tests.conftest import _make_wav_bytes
        base, _ = _server
        payload = _make_wav_bytes(440.0, 0.1)
        req = urllib.request.Request(
            base + "/upload",
            data=payload,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(payload)),
                "X-Filename": "uploaded.wav",
            },
        )
        resp = urllib.request.urlopen(req)
        assert resp.status == 200
        result = json.loads(resp.read().decode())
        assert result["uploaded"] is True
        assert result["path"].endswith(".wav")
