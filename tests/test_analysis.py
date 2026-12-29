"""Tests for analyze_spectrum.analysis module."""

import numpy as np
import pytest

from analyze_spectrum.analysis import (
    NPERSEG,
    SAMPLE_RATE,
    THIRD_OCTAVE_CENTERS,
    SpectrumResult,
    CompareResult,
    analyze_track,
    compare_tracks,
    compute_low_intel_ratio,
    compute_spectral_centroid,
    compute_third_octave_bands,
    compute_welch,
    estimate_hpf,
    missing_result_fields,
    estimate_parametric_eq,
    peaking_eq_response_db,
)


def _sine(freq: float, duration: float = 1.0, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Generate a sine wave at the given frequency."""
    t = np.arange(int(sr * duration)) / sr
    return (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _white_noise(duration: float = 2.0, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Generate white noise."""
    rng = np.random.default_rng(42)
    return (0.1 * rng.standard_normal(int(sr * duration))).astype(np.float32)


class TestComputeWelch:
    def test_returns_freqs_and_psd(self):
        data = _sine(1000)
        freqs, psd = compute_welch(data)
        assert len(freqs) == len(psd)
        assert freqs[0] == 0.0
        assert freqs[-1] <= SAMPLE_RATE / 2

    def test_peak_at_signal_freq(self):
        data = _sine(1000, duration=2.0)
        freqs, psd = compute_welch(data)
        peak_idx = np.argmax(psd)
        peak_freq = freqs[peak_idx]
        assert abs(peak_freq - 1000) < 20

    def test_short_signal(self):
        # Signal shorter than nperseg should still work (welch auto-adjusts)
        short = np.zeros(100, dtype=np.float32)
        freqs, psd = compute_welch(short)
        assert len(freqs) > 0

    def test_chunked_long_signal(self):
        """Signals exceeding _MAX_CHUNK are processed in chunks."""
        from analyze_spectrum.analysis import _MAX_CHUNK
        # Create signal just over 1 chunk (use noise for consistent PSD)
        n = _MAX_CHUNK + SAMPLE_RATE * 60  # 11 minutes
        rng = np.random.default_rng(99)
        data = (0.1 * rng.standard_normal(n)).astype(np.float32)
        freqs, psd = compute_welch(data)
        assert len(freqs) > 0
        assert np.all(np.isfinite(psd))
        # Should have same freq resolution as non-chunked
        assert abs(freqs[1] - freqs[0] - SAMPLE_RATE / NPERSEG) < 0.01

    def test_chunked_signal_drops_a_trailing_chunk_shorter_than_the_window(self, monkeypatch):
        from scipy import signal
        monkeypatch.setattr("analyze_spectrum.analysis._MAX_CHUNK", 5000)
        data = _white_noise(duration=0.125)  # 6000 samples: a 5000-sample chunk and a 1000-sample rest
        freqs, psd = compute_welch(data)
        expected_freqs, expected_psd = signal.welch(data[:5000], fs=SAMPLE_RATE, nperseg=NPERSEG, noverlap=NPERSEG // 2)
        np.testing.assert_array_equal(freqs, expected_freqs)
        np.testing.assert_allclose(psd, expected_psd)

    def test_chunks_all_shorter_than_the_window_fall_back_to_one_pass(self, monkeypatch):
        from scipy import signal
        monkeypatch.setattr("analyze_spectrum.analysis._MAX_CHUNK", 3000)
        data = _white_noise(duration=0.125)  # 6000 samples: every 3000-sample chunk is shorter than NPERSEG
        freqs, psd = compute_welch(data)
        expected_freqs, expected_psd = signal.welch(data, fs=SAMPLE_RATE, nperseg=NPERSEG, noverlap=NPERSEG // 2)
        np.testing.assert_array_equal(freqs, expected_freqs)
        np.testing.assert_allclose(psd, expected_psd)


class TestThirdOctaveBands:
    def test_band_count(self):
        data = _white_noise()
        freqs, psd = compute_welch(data)
        bands = compute_third_octave_bands(freqs, psd)
        assert len(bands) == len(THIRD_OCTAVE_CENTERS)

    def test_all_finite(self):
        data = _white_noise()
        freqs, psd = compute_welch(data)
        bands = compute_third_octave_bands(freqs, psd)
        assert np.all(np.isfinite(bands))

    def test_tone_concentrated(self):
        # 1kHz tone should have high energy in 1kHz band
        data = _sine(1000, duration=2.0)
        freqs, psd = compute_welch(data)
        bands = compute_third_octave_bands(freqs, psd)
        idx_1k = np.argmin(np.abs(THIRD_OCTAVE_CENTERS - 1000))
        # 1kHz band should be near the maximum
        assert bands[idx_1k] >= np.max(bands) - 3

    def test_low_freq_interpolation(self):
        """Low-freq bands (25-40 Hz) should not be -200 dB even with standard nperseg."""
        data = _white_noise(duration=3.0)
        freqs, psd = compute_welch(data)
        bands = compute_third_octave_bands(freqs, psd)
        # 25 Hz band (index 0) should be reasonable, not -200 dB
        assert bands[0] > -120
        # Difference between low bands and mid bands should be bounded
        mid_avg = np.mean(bands[10:15])
        assert abs(bands[0] - mid_avg) < 30


class TestLowIntelRatio:
    def test_low_heavy_positive(self):
        # 100Hz tone: low band has all energy, intel band has none
        data = _sine(100, duration=2.0)
        freqs, psd = compute_welch(data)
        ratio = compute_low_intel_ratio(freqs, psd)
        assert ratio > 20

    def test_high_tone_negative(self):
        # 3kHz tone: intel band has energy, low has none
        data = _sine(3000, duration=2.0)
        freqs, psd = compute_welch(data)
        ratio = compute_low_intel_ratio(freqs, psd)
        assert ratio < -20

    def test_white_noise_near_zero(self):
        data = _white_noise(duration=5.0)
        freqs, psd = compute_welch(data)
        ratio = compute_low_intel_ratio(freqs, psd)
        # White noise: ratio depends on bandwidth ratio
        # 180Hz bandwidth vs 4000Hz bandwidth => should be negative
        assert ratio < 0


class TestSpectralCentroid:
    def test_sine_at_freq(self):
        data = _sine(2000, duration=2.0)
        freqs, psd = compute_welch(data)
        centroid = compute_spectral_centroid(freqs, psd)
        assert abs(centroid - 2000) < 100

    def test_low_tone_low_centroid(self):
        data = _sine(200, duration=2.0)
        freqs, psd = compute_welch(data)
        centroid = compute_spectral_centroid(freqs, psd)
        assert centroid < 500


class TestEstimateHpf:
    def test_no_hpf_returns_none(self):
        data = _white_noise(duration=3.0)
        freqs, psd = compute_welch(data)
        psd_db = 10 * np.log10(psd + 1e-20)
        hpf3, hpf6, slope = estimate_hpf(freqs, psd_db)
        # White noise has no HPF, so -3dB point should be None or very low
        # (depends on noise realization, but should not be above 100Hz)
        if hpf3 is not None:
            assert hpf3 < 50

    def test_filtered_signal(self):
        from scipy.signal import butter, sosfilt
        data = _white_noise(duration=3.0)
        sos = butter(2, 200, btype="high", fs=SAMPLE_RATE, output="sos")
        filtered = sosfilt(sos, data).astype(np.float32)
        freqs, psd = compute_welch(filtered)
        psd_db = 10 * np.log10(psd + 1e-20)
        hpf3, hpf6, slope = estimate_hpf(freqs, psd_db)
        if hpf3 is not None:
            assert 100 < hpf3 < 300


    def test_too_few_bins_for_the_slope_report_no_rolloff(self):
        freqs = np.arange(0, 24001, 500.0)  # no bin between 40 and 120 Hz
        psd_db = np.full(freqs.size, -30.0)
        assert estimate_hpf(freqs, psd_db) == (None, None, None)


class TestAnalyzeTrack:
    def test_returns_spectrum_result(self):
        data = _white_noise()
        result = analyze_track(data, label="test")
        assert isinstance(result, SpectrumResult)
        assert result.label == "test"
        assert result.sample_rate == SAMPLE_RATE
        assert result.duration_sec > 0

    def test_to_dict_serializable(self):
        import json
        data = _white_noise()
        result = analyze_track(data, label="test")
        d = result.to_dict()
        # Should be JSON-serializable
        json_str = json.dumps(d)
        assert len(json_str) > 0

    def test_band_energy_keys(self):
        data = _white_noise()
        result = analyze_track(data, label="test")
        expected_keys = {"sub_20_80", "low_80_200", "low_mid_200_500",
                         "mid_500_2k", "presence_2k_5k", "air_5k_10k"}
        assert set(result.band_energy.keys()) == expected_keys

    def test_empty_array_raises(self):
        with pytest.raises(ValueError, match="at least 2 samples"):
            analyze_track(np.array([], dtype=np.float32))

    def test_single_sample_raises(self):
        with pytest.raises(ValueError, match="at least 2 samples"):
            analyze_track(np.array([0.1], dtype=np.float32))

    def test_nan_inf_samples_serialize_strict_json(self):
        """NaN/±Inf samples must not leak into the JSON output."""
        import json
        data = _white_noise(duration=2.0).copy()
        data[100:200] = np.nan
        data[300:400] = np.inf
        data[500:600] = -np.inf
        result = analyze_track(data, label="nan_inf")
        d = result.to_dict()
        # allow_nan=False must not raise
        json_str = json.dumps(d, allow_nan=False)
        assert "NaN" not in json_str
        assert "Infinity" not in json_str


    def test_pcm_is_analyzed_in_the_arrays_passed_in(self, monkeypatch):
        """A copy would hold the PCM of the track in memory twice."""
        from analyze_spectrum import analysis

        measured = {}
        for name in ("compute_true_peak", "compute_welch"):
            def recording(samples, sr, name=name, original=getattr(analysis, name)):
                measured[name] = samples
                return original(samples, sr)
            monkeypatch.setattr(analysis, name, recording)
        mono = _white_noise(duration=2.0).astype(np.float32)
        stereo = np.column_stack([mono, mono])
        mono[100], stereo[200, 1] = np.nan, np.inf
        result = analyze_track(mono, label="t", stereo_data=stereo)
        assert np.shares_memory(measured["compute_true_peak"], stereo)
        assert np.shares_memory(measured["compute_welch"], mono)
        assert (mono[100], stereo[200, 1]) == (0.0, 1.0)
        assert np.isfinite([result.rms_dbfs, result.true_peak_dbtp]).all()

    def test_silent_input_returns_none_metrics(self):
        data = np.zeros(SAMPLE_RATE * 2, dtype=np.float32)
        result = analyze_track(data, label="silent")
        assert result.low_intel_ratio_db is None
        assert result.presence_mid_ratio_db is None
        assert result.brightness_db is None
        d = result.to_dict()
        assert d["summary"]["low_intel_ratio_db"] is None

    def test_two_samples_minimum(self):
        data = np.array([0.1, -0.1], dtype=np.float32)
        result = analyze_track(data, label="tiny")
        assert result.duration_sec > 0


class TestCompareTracks:
    def test_single_track_no_tf(self):
        data = _white_noise()
        r = analyze_track(data, label="a")
        comp = compare_tracks([r])
        assert len(comp.transfer_functions) == 0

    def test_two_tracks_one_tf(self):
        d1 = _white_noise(duration=2.0)
        d2 = _white_noise(duration=2.0) * 0.5  # attenuated
        r1 = analyze_track(d1, label="ref")
        r2 = analyze_track(d2, label="cut")
        comp = compare_tracks([r1, r2])
        assert len(comp.transfer_functions) == 1
        assert "cut − ref" in comp.transfer_functions[0]["label"]

    def test_to_dict_serializable(self):
        import json
        d1 = _white_noise(duration=2.0)
        d2 = _white_noise(duration=2.0)
        r1 = analyze_track(d1, label="a")
        r2 = analyze_track(d2, label="b")
        comp = compare_tracks([r1, r2])
        d = comp.to_dict()
        json_str = json.dumps(d)
        assert len(json_str) > 0

    def test_three_tracks(self):
        results = [analyze_track(_white_noise(), label=f"v{i}") for i in range(3)]
        comp = compare_tracks(results)
        assert len(comp.transfer_functions) == 2
        assert [tf["track_index"] for tf in comp.to_dict()["transfer_functions"]] == [1, 2]

    def test_sample_rate_mismatch_carries_a_warning(self):
        import dataclasses
        ref = analyze_track(_white_noise(), label="ref")
        other = dataclasses.replace(analyze_track(_white_noise(), label="other"), sample_rate=44100)
        comp = compare_tracks([ref, other])
        warning = comp.transfer_functions[0]["warning"]
        assert warning == f"sample rate mismatch (48000 vs 44100); clipped to {ref.freqs[-1]:.0f} Hz"
        assert comp.to_dict()["transfer_functions"][0]["warning"] == warning

    def test_equal_sample_rates_carry_no_warning(self):
        results = [analyze_track(_white_noise(), label=name) for name in ("a", "b")]
        assert "warning" not in compare_tracks(results).transfer_functions[0]

    def test_different_length_tracks(self):
        # Short signal produces different nperseg, hence different freq array length
        short = _sine(1000, duration=0.05)  # ~2400 samples, nperseg < 4096
        long = _white_noise(duration=2.0)   # ~96000 samples, nperseg = 4096
        r1 = analyze_track(long, label="ref")
        r2 = analyze_track(short, label="short")
        assert len(r1.freqs) != len(r2.freqs)
        comp = compare_tracks([r1, r2])
        assert len(comp.transfer_functions) == 1
        tf = comp.transfer_functions[0]
        assert len(tf["delta_db"]) == len(r1.freqs)


class TestMissingResultFields:
    def _result(self):
        return analyze_track(_sine(1000), label="t").to_dict()

    def test_serialized_result_is_complete(self):
        assert missing_result_fields(self._result()) == []

    @pytest.mark.parametrize("drop, expected", [
        (("spectrum",), ["spectrum.freqs", "spectrum.psd_db"]),
        (("spectrum", "psd_db"), ["spectrum.psd_db"]),
        (("bands",), ["bands.centers", "bands.energy_db"]),
        (("bands", "centers"), ["bands.centers"]),
        (("summary",), ["summary"]),
        (("summary", "band_energy"), ["summary.band_energy"]),
        (("summary", "band_energy", "air_5k_10k"), ["summary.band_energy.air_5k_10k"]),
    ])
    def test_reports_each_missing_field(self, drop, expected):
        d = self._result()
        parent = d
        for k in drop[:-1]:
            parent = parent[k]
        del parent[drop[-1]]
        assert missing_result_fields(d) == expected

    def test_wrong_container_type_counts_as_missing(self):
        d = self._result()
        d["spectrum"]["freqs"] = "not a list"
        d["summary"]["band_energy"] = []
        assert missing_result_fields(d) == ["spectrum.freqs", "summary.band_energy"]

    def test_absent_scalar_metric_is_not_missing(self):
        d = self._result()
        del d["summary"]["crest_factor_db"]
        del d["rms_dbfs"]
        assert missing_result_fields(d) == []


def _peaking_sos(f0, gain_db, q, fs=SAMPLE_RATE):
    from scipy.signal import tf2sos
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a]
    d = [1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a]
    return tf2sos(b, d)


def _eq_curve(freqs, preamp, bands):
    out = np.full(len(freqs), float(preamp))
    for f0, g, q in bands:
        out += peaking_eq_response_db(freqs, f0, g, q, SAMPLE_RATE)
    return out


class TestParametricEq:
    def test_response_peaks_at_center_with_gain(self):
        r = peaking_eq_response_db(np.array([10.0, 1000.0, 20000.0]), 1000, 6.0, 1.0, SAMPLE_RATE)
        assert r[1] == pytest.approx(6.0, abs=1e-6)
        assert abs(r[0]) < 0.1
        assert abs(r[2]) < 0.5

    @pytest.mark.parametrize("bands, preamp", [
        ([(120, 6.0, 1.0), (1000, -4.0, 2.0), (6000, 5.0, 1.5)], 0.0),
        ([(300, -6.0, 0.8), (3000, 4.0, 3.0)], -3.0),
    ])
    def test_recovers_applied_eq(self, bands, preamp):
        from scipy.signal import sosfilt
        rng = np.random.default_rng(0)
        x = 0.1 * rng.standard_normal(SAMPLE_RATE * 10)
        y = x * 10 ** (preamp / 20)
        for f0, g, q in bands:
            y = sosfilt(_peaking_sos(f0, g, q), y)
        ref = analyze_track(x.astype(np.float32), label="ref")
        other = analyze_track(y.astype(np.float32), label="eq")
        est = estimate_parametric_eq(ref.freqs, other.psd_db - ref.psd_db, n_bands=len(bands) + 2)

        grid = 20 * 2 ** np.arange(0, np.log2(16000 / 20), 1 / 24)
        fitted = _eq_curve(grid, est["preamp_db"],
                           [(b["freq_hz"], b["gain_db"], b["q"]) for b in est["bands"]])
        assert np.max(np.abs(fitted - _eq_curve(grid, preamp, bands))) < 0.5
        assert est["preamp_db"] == pytest.approx(preamp, abs=0.5)
        big = [b for b in est["bands"] if abs(b["gain_db"]) >= 1.0]
        assert len(big) == len(bands)
        for (f0, g, _), b in zip(sorted(bands), big):
            assert b["freq_hz"] == pytest.approx(f0, rel=0.05)
            assert b["gain_db"] == pytest.approx(g, abs=0.5)

    def test_flat_transfer_function_has_no_bands(self):
        freqs = np.linspace(0, 24000, 2049)
        est = estimate_parametric_eq(freqs, np.full(freqs.size, -2.0))
        assert est["bands"] == []
        assert est["preamp_db"] == pytest.approx(-2.0)
        assert est["residual_rms_db"] == pytest.approx(0.0)

    def test_band_count_is_capped(self):
        freqs = np.linspace(0, 24000, 2049)
        delta = _eq_curve(freqs, 0.0, [(100, 6, 2), (500, -6, 2), (2000, 6, 2), (8000, -6, 2)])
        est = estimate_parametric_eq(freqs, delta, n_bands=2)
        assert len(est["bands"]) == 2
        assert est["fit_range_hz"] == [20.0, 16000.0]

    def test_too_few_points_returns_none(self):
        assert estimate_parametric_eq(np.array([0.0, 10.0, 22.0]), np.zeros(3)) is None
        assert estimate_parametric_eq(np.array([]), np.array([])) is None

    def test_fit_range_above_the_usable_band_returns_none(self):
        freqs = np.linspace(1, 20, 40)  # nothing above the 20 Hz lower edge of the fit range
        assert estimate_parametric_eq(freqs, np.zeros(freqs.size)) is None
        full = np.linspace(0, 24000, 2049)
        assert estimate_parametric_eq(full, np.zeros(full.size), sample_rate=40) is None

    def test_compare_tracks_attaches_eq(self):
        r1 = analyze_track(_sine(1000, duration=1.0), label="a")
        r2 = analyze_track(_sine(1000, duration=1.0) * 0.5, label="b")
        comp = compare_tracks([r1, r2], eq_bands=1)
        eq = comp.transfer_functions[0]["eq"]
        assert len(eq["bands"]) <= 1
        assert comp.to_dict()["transfer_functions"][0]["eq"] == eq
