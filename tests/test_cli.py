"""Tests for analyze_spectrum.cli module."""

from unittest.mock import patch, MagicMock

import numpy as np
import pytest

from analyze_spectrum.download import is_url


class TestIsUrl:
    def test_https(self):
        assert is_url("https://www.youtube.com/watch?v=abc")

    def test_http(self):
        assert is_url("http://example.com/file.m4a")

    def test_local_path(self):
        assert not is_url("/path/to/file.m4a")
        assert not is_url("file.wav")
        assert not is_url("C:\\Users\\file.m4a")


class TestPrintSummary:
    @staticmethod
    def _result(**fields):
        from types import SimpleNamespace
        base = dict(label="clip", duration_sec=1.0, rms_dbfs=-20.0, peak_dbfs=-6.0, low_intel_ratio_db=1.5,
                    spectral_centroid_hz=635.0, hpf_3db_hz=None, rolloff_db_per_decade=None,
                    band_energy={"sub_20_80": -45.0})
        return SimpleNamespace(**{**base, **fields})

    def test_missing_ratio_is_not_available(self, capsys):
        from analyze_spectrum.cli import _print_summary
        _print_summary(self._result(low_intel_ratio_db=None))
        out = capsys.readouterr().out
        assert "Low/Intel ratio: N/A" in out
        assert "HPF" not in out

    def test_hpf_without_a_slope_prints_only_the_frequency(self, capsys):
        from analyze_spectrum.cli import _print_summary
        _print_summary(self._result(hpf_3db_hz=95.0))
        out = capsys.readouterr().out
        assert "Low/Intel ratio: +1.5 dB" in out
        assert "HPF -3dB: ~95 Hz\n" in out
        assert "dB/dec" not in out

    def test_hpf_with_a_slope_prints_both(self, capsys):
        from analyze_spectrum.cli import _print_summary
        _print_summary(self._result(hpf_3db_hz=95.0, rolloff_db_per_decade=24.0))
        assert "HPF -3dB: ~95 Hz  (24 dB/dec)\n" in capsys.readouterr().out


class TestEqBandsOption:
    def test_negative_rejected(self):
        from analyze_spectrum.cli import main
        with pytest.raises(SystemExit):
            main(["a.wav", "--eq-bands", "-1"])

    def test_json_carries_capped_eq(self, wav_file, wav_file_b, capsys):
        import json
        from analyze_spectrum.cli import main
        assert main([wav_file, wav_file_b, "--json", "--eq-bands", "1"]) == 0
        out = capsys.readouterr().out
        data = json.loads(out[out.index("{"):])
        eq = data["transfer_functions"][0]["eq"]
        assert len(eq["bands"]) <= 1
        assert "Estimated EQ" in out


class TestCliRun:
    def test_output_dir_without_a_collision_gets_analysis_json(self, wav_file, tmp_path, capsys):
        import json
        from analyze_spectrum.cli import main

        out = tmp_path / "fresh" / "nested"
        assert main([wav_file, "--output-dir", str(out)]) == 0
        saved = json.loads((out / "analysis.json").read_text(encoding="utf-8"))
        assert saved["meta"]["source"] == wav_file
        assert [p.name for p in out.iterdir()] == ["analysis.json"]
        assert f"Saved: {out / 'analysis.json'}" in capsys.readouterr().err

    def test_transfer_function_without_an_eq_prints_no_eq_block(self, wav_file, wav_file_b, capsys):
        from analyze_spectrum.cli import main

        with patch("analyze_spectrum.analysis.estimate_parametric_eq", return_value=None):
            assert main([wav_file, wav_file_b]) == 0
        out = capsys.readouterr().out
        assert "test_1khz \u2212 test_440hz:" in out
        assert "Mid (500-2k):" in out
        assert "Estimated EQ" not in out


    def test_single_json_and_output_collision(self, wav_file, tmp_path, capsys):
        import json
        from analyze_spectrum import SCHEMA_VERSION
        from analyze_spectrum.cli import main

        out = tmp_path / "out"
        out.mkdir()
        for name in ("analysis.json", "analysis_1.json"):
            (out / name).write_text("keep", encoding="utf-8")
        assert main([wav_file, "--duration", "0.005", "--json", "--output-dir", str(out)]) == 0
        printed = capsys.readouterr()
        data = json.loads(printed.out[printed.out.index("{"):])
        assert json.loads((out / "analysis_2.json").read_text()) == data
        assert data["meta"]["schema_version"] == SCHEMA_VERSION
        assert data["meta"]["source"] == wav_file
        assert data["meta"]["duration_min"] == 0.005
        assert data["duration_sec"] == pytest.approx(0.3, abs=0.001)
        assert data["label"] == "test_440hz"
        assert all((out / name).read_text() == "keep" for name in ("analysis.json", "analysis_1.json"))

    def test_full_length_json_records_no_duration(self, wav_file, capsys):
        import json
        from analyze_spectrum.cli import main

        assert main([wav_file, "--json"]) == 0
        printed = capsys.readouterr()
        data = json.loads(printed.out[printed.out.index("{"):])
        assert data["duration_sec"] == pytest.approx(0.5, abs=0.001)
        assert "duration_min" not in data["meta"]

    def test_source_shorter_than_the_duration_records_none(self, wav_file, capsys):
        import json
        from analyze_spectrum.cli import main

        assert main([wav_file, "--duration", "1", "--json"]) == 0
        printed = capsys.readouterr()
        data = json.loads(printed.out[printed.out.index("{"):])
        assert data["duration_sec"] == pytest.approx(0.5, abs=0.001)
        assert "duration_min" not in data["meta"]

    def test_source_estimated_too_short_is_analyzed_to_its_end(self, wav_file, capsys, monkeypatch):
        import json
        from analyze_spectrum import cli

        monkeypatch.setattr(cli, "probe_info", lambda path: (1, 0.2))
        assert cli.main([wav_file, "--duration", "1", "--json"]) == 0
        printed = capsys.readouterr()
        data = json.loads(printed.out[printed.out.index("{"):])
        assert data["duration_sec"] == pytest.approx(0.5, abs=0.001)
        assert "duration_min" not in data["meta"]

    @pytest.mark.parametrize("duration, recorded", [("0.005", 0.005), ("1", None)], ids=["cut", "shorter"])
    def test_comparison_records_a_duration_that_cut_its_tracks(self, wav_file, wav_file_b, capsys, duration, recorded):
        import json
        from analyze_spectrum.cli import main

        assert main([wav_file, wav_file_b, "--duration", duration, "--json"]) == 0
        printed = capsys.readouterr()
        data = json.loads(printed.out[printed.out.index("{"):])
        assert data["meta"].get("duration_min") == recorded
        assert data["meta"]["sources"] == [wav_file, wav_file_b]

    def test_comparison_records_a_duration_that_cut_only_one_track(self, wav_file, tmp_path, capsys):
        import json
        from analyze_spectrum.cli import main
        from tests.conftest import _make_wav_bytes

        longer = tmp_path / "longer.wav"
        longer.write_bytes(_make_wav_bytes(1000.0, 2.0))
        # The source the duration cuts comes first and last, so the record does not rest on the last track.
        for sources in ([str(longer), wav_file], [wav_file, str(longer)]):
            assert main([*sources, "--duration", "0.02", "--json"]) == 0
            printed = capsys.readouterr()
            data = json.loads(printed.out[printed.out.index("{"):])
            assert data["meta"]["duration_min"] == 0.02

    @pytest.mark.parametrize("duration", ["0", "-1", "nan", "inf", "-inf", "abc", "240.001", "1e9"])
    def test_invalid_duration_starts_no_work(self, duration):
        from analyze_spectrum import cli

        with patch.object(cli, "resolve_source") as resolve:
            with pytest.raises(SystemExit) as error:
                cli.main(["a.wav", "--duration=" + duration])
        assert error.value.code == 2
        resolve.assert_not_called()

    def test_duration_above_the_limit_names_the_limit(self, capsys):
        from analyze_spectrum import cli

        with pytest.raises(SystemExit):
            cli.main(["a.wav", "--duration=240.001"])
        assert "duration must be <= 240 minutes" in capsys.readouterr().err

    def test_duration_at_the_limit_starts_work(self):
        from analyze_spectrum import cli

        with patch.object(cli, "resolve_source", side_effect=RuntimeError("stop here")) as resolve:
            assert cli.main(["a.wav", "--duration=240"]) == 1
        resolve.assert_called_once()

    @pytest.mark.parametrize("stage, message", [
        ("resolve_source", "Error: broken"),
        ("probe_info", "Error: broken"),
        ("extract_audio", "Error extracting audio: broken"),
        ("analyze_track", "Error analyzing: broken"),
    ])
    def test_failed_stage_stops_later_work_and_removes_temp_directory(self, tmp_path, capsys, stage, message):
        from pathlib import Path
        from analyze_spectrum import cli

        workdirs = []

        def resolve(source, workdir):
            workdirs.append(Path(workdir))
            return str(tmp_path / "audio.wav"), "Clip"

        with patch.object(cli, "resolve_source", side_effect=resolve) as source, \
             patch.object(cli, "probe_info", return_value=(1, 5.0)) as probe, \
             patch.object(cli, "extract_audio", return_value=(np.ones(4), np.ones((4, 1)))) as extract, \
             patch.object(cli, "analyze_track") as analyze, \
             patch.object(cli, "compare_tracks") as compare:
            steps = {"resolve_source": source, "probe_info": probe, "extract_audio": extract, "analyze_track": analyze}
            steps[stage].side_effect = RuntimeError("broken")
            out = tmp_path / "out"
            assert cli.main(["a.wav", "b.wav", "--output-dir", str(out)]) == 1
            ordered = list(steps)
            for later in ordered[ordered.index(stage) + 1:]:
                steps[later].assert_not_called()
            compare.assert_not_called()
        assert message in capsys.readouterr().err
        assert source.call_count == 1
        assert not out.exists()
        if stage == "resolve_source":
            workdirs.append(Path(source.call_args.args[1]))
        assert workdirs and all(not workdir.exists() for workdir in workdirs)


def test_pcm_of_a_source_is_freed_before_the_next_one_is_fetched(monkeypatch):
    import weakref
    from analyze_spectrum import cli

    pcm, alive = [], []

    def resolve(source, workdir):
        alive.append(sum(ref() is not None for ref in pcm))
        return source, source

    def extract(path, **kwargs):
        mono = np.random.default_rng(1).normal(0, 0.1, 9600).astype(np.float32)
        stereo = np.column_stack([mono, mono])
        pcm.extend([weakref.ref(mono), weakref.ref(stereo)])
        return mono, stereo

    monkeypatch.setattr(cli, "resolve_source", resolve)
    monkeypatch.setattr(cli, "probe_info", lambda path: (2, 0.2))
    monkeypatch.setattr(cli, "extract_audio", extract)
    assert cli.main(["a.wav", "b.wav", "c.wav"]) == 0
    assert len(pcm) == 6
    assert alive == [0, 0, 0]


def test_the_cli_holds_the_instance_lock_while_its_work_folder_exists(wav_file, tmp_path, monkeypatch):
    import glob
    import tempfile
    from analyze_spectrum import cli

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    pattern = str(tmp_path / "spectrum_instance_*.lock")
    seen = []
    resolve = cli.resolve_source

    def watching(source, workdir):
        seen.extend(glob.glob(pattern))
        return resolve(source, workdir)

    monkeypatch.setattr(cli, "resolve_source", watching)
    assert cli.main([wav_file]) == 0
    assert len(seen) == 1
    assert glob.glob(pattern) == []


class TestResolveSource:
    def test_url_is_downloaded_into_the_work_folder(self, tmp_path):
        from analyze_spectrum import download

        with patch.object(download, "download_audio", return_value=("/work/a.m4a", "Title")) as fetch:
            assert download.resolve_source("https://example.com/a", str(tmp_path)) == ("/work/a.m4a", "Title")
        fetch.assert_called_once_with("https://example.com/a", str(tmp_path))

    def test_local_file_is_used_in_place_and_labelled_by_its_stem(self, wav_file, tmp_path):
        from analyze_spectrum import download

        with patch.object(download, "download_audio") as fetch:
            assert download.resolve_source(wav_file, str(tmp_path)) == (wav_file, "test_440hz")
        fetch.assert_not_called()

    def test_missing_local_file_raises(self, tmp_path):
        from analyze_spectrum import download

        with pytest.raises(FileNotFoundError, match="File not found"):
            download.resolve_source(str(tmp_path / "gone.wav"), str(tmp_path))


def test_importing_the_package_again_keeps_the_vendor_path_once():
    import importlib
    import sys
    import analyze_spectrum

    vendor = str(analyze_spectrum._VENDOR)
    assert vendor in sys.path
    before = list(sys.path)
    importlib.reload(analyze_spectrum)
    assert sys.path == before
