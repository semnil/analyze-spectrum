"""Spectral analysis: Welch PSD, 1/3 octave bands, intelligibility metrics."""

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import signal

SAMPLE_RATE = 48000
NPERSEG = 4096
NOVERLAP = NPERSEG // 2

THIRD_OCTAVE_CENTERS = np.array([
    25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200,
    250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000,
    2500, 3150, 4000, 5000, 6300, 8000, 10000,
])
_THIRD_OCT_FACTOR = 2 ** (1 / 6)

BAND_DEFS = {
    "sub_20_80":       (20, 80),
    "low_80_200":      (80, 200),
    "low_mid_200_500": (200, 500),
    "mid_500_2k":      (500, 2000),
    "presence_2k_5k":  (2000, 5000),
    "air_5k_10k":      (5000, 10000),
}

# ANSI S3.5-1997 derived ranges for Low/Intelligibility ratio
LOW_RANGE = (20, 200)
INTEL_RANGE = (1000, 5000)

# Passband reference for HPF estimation
HPF_PASSBAND = (300, 600)

# True Peak oversampling factor (ITU-R BS.1770)
_TRUE_PEAK_OVERSAMPLE = 4
_TRUE_PEAK_CHUNK = SAMPLE_RATE * 30  # process in 30s chunks


@dataclass
class SpectrumResult:
    """Result of spectral analysis for a single audio track."""

    label: str
    sample_rate: int
    duration_sec: float
    rms_dbfs: float
    peak_dbfs: float

    # Welch PSD
    freqs: np.ndarray
    psd: np.ndarray          # linear power
    psd_db: np.ndarray       # 10*log10(psd)

    # 1/3 octave bands
    band_centers: np.ndarray
    band_energy_db: np.ndarray

    # Summary metrics
    low_intel_ratio_db: float | None
    spectral_centroid_hz: float
    hpf_3db_hz: float | None
    hpf_6db_hz: float | None
    rolloff_db_per_decade: float | None
    crest_factor_db: float = 0.0
    true_peak_dbtp: float = 0.0
    spectral_tilt_db_oct: float = 0.0
    presence_mid_ratio_db: float | None = 0.0
    brightness_db: float | None = 0.0
    hf_rolloff_hz: float | None = None
    band_energy: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Serialize to JSON-safe dictionary."""
        d = {
            "label": self.label,
            "sample_rate": self.sample_rate,
            "duration_sec": round(self.duration_sec, 3),
            "rms_dbfs": round(self.rms_dbfs, 1),
            "peak_dbfs": round(self.peak_dbfs, 1),
            "true_peak_dbtp": round(self.true_peak_dbtp, 1),
            "spectrum": {
                "freqs": self.freqs.tolist(),
                "psd_db": np.round(self.psd_db, 2).tolist(),
            },
            "bands": {
                "centers": self.band_centers.tolist(),
                "energy_db": np.round(self.band_energy_db, 1).tolist(),
            },
            "summary": {
                "low_intel_ratio_db": (round(self.low_intel_ratio_db, 1)
                                       if self.low_intel_ratio_db is not None else None),
                "spectral_centroid_hz": round(self.spectral_centroid_hz, 0),
                "hpf_3db_hz": (round(self.hpf_3db_hz)
                               if self.hpf_3db_hz is not None else None),
                "hpf_6db_hz": (round(self.hpf_6db_hz)
                               if self.hpf_6db_hz is not None else None),
                "rolloff_db_per_decade": (round(self.rolloff_db_per_decade, 1)
                                          if self.rolloff_db_per_decade is not None else None),
                "crest_factor_db": round(self.crest_factor_db, 1),
                "spectral_tilt_db_oct": round(self.spectral_tilt_db_oct, 1),
                "presence_mid_ratio_db": (round(self.presence_mid_ratio_db, 1)
                                          if self.presence_mid_ratio_db is not None else None),
                "brightness_db": (round(self.brightness_db, 1)
                                  if self.brightness_db is not None else None),
                "hf_rolloff_hz": (round(self.hf_rolloff_hz)
                                  if self.hf_rolloff_hz is not None else None),
                "band_energy": {k: round(v, 1) for k, v in self.band_energy.items()},
            },
        }
        return _json_safe(d)


def missing_result_fields(data: dict) -> list[str]:
    """Return the dotted paths of structural fields a serialized result lacks.

    These are the containers and series the GUI renders from; scalar metrics
    are not listed because the GUI displays an absent scalar as a placeholder.
    """
    missing = []
    for group, keys in (("spectrum", ("freqs", "psd_db")),
                        ("bands", ("centers", "energy_db"))):
        obj = data.get(group)
        for k in keys:
            if not isinstance(obj, dict) or not isinstance(obj.get(k), list):
                missing.append(f"{group}.{k}")
    summary = data.get("summary")
    band_energy = summary.get("band_energy") if isinstance(summary, dict) else None
    if not isinstance(summary, dict):
        missing.append("summary")
    elif not isinstance(band_energy, dict):
        missing.append("summary.band_energy")
    else:
        missing.extend(f"summary.band_energy.{k}" for k in BAND_DEFS
                       if k not in band_energy)
    return missing


from analyze_common.json_util import json_safe as _json_safe  # noqa: E402


@dataclass
class CompareResult:
    """Result of multi-track comparison."""

    tracks: list[SpectrumResult]
    transfer_functions: list[dict]  # [{label, track_index, freqs, delta_db}]

    def to_dict(self) -> dict:
        return _json_safe({
            "tracks": [t.to_dict() for t in self.tracks],
            "transfer_functions": [
                {
                    "label": tf["label"],
                    "track_index": tf["track_index"],
                    "freqs": tf["freqs"].tolist(),
                    "delta_db": np.round(tf["delta_db"], 2).tolist(),
                    # Preserve sample-rate-mismatch warnings set by
                    # compare_tracks so the frontend can surface them; the
                    # key is optional, so only include it when present.
                    **({"warning": tf["warning"]} if "warning" in tf else {}),
                    **({"eq": tf["eq"]} if "eq" in tf else {}),
                }
                for tf in self.transfer_functions
            ],
        })


def _db(x: float | np.ndarray) -> float | np.ndarray:
    """Convert linear power to dB (10*log10)."""
    return 10 * np.log10(np.maximum(x, 1e-20))


def _band_energy(
    freqs: np.ndarray, psd: np.ndarray, lo: float, hi: float
) -> float:
    """Sum PSD within [lo, hi) Hz band, return linear energy."""
    df = freqs[1] - freqs[0]
    mask = (freqs >= lo) & (freqs < hi)
    return float(np.sum(psd[mask]) * df)


_MAX_CHUNK = SAMPLE_RATE * 600  # 10 minutes per chunk


def compute_welch(
    data: np.ndarray, sr: int = SAMPLE_RATE
) -> tuple[np.ndarray, np.ndarray]:
    """Compute Welch PSD estimate.

    Returns (freqs, psd) where psd is in linear power spectral density.
    Adjusts nperseg/noverlap if the signal is shorter than the default window.
    For long signals (>10 min), processes in chunks and averages PSD to
    avoid excessive memory allocation by scipy.
    """
    n = len(data)
    nperseg = min(NPERSEG, n)
    noverlap = min(NOVERLAP, nperseg - 1) if nperseg > 1 else 0

    if n <= _MAX_CHUNK:
        return signal.welch(data, fs=sr, nperseg=nperseg, noverlap=noverlap)

    # Chunked processing for long signals
    freqs = None
    psd_sum = None
    n_chunks = 0
    for start in range(0, n, _MAX_CHUNK):
        chunk = data[start:start + _MAX_CHUNK]
        if len(chunk) < nperseg:
            break
        f, p = signal.welch(chunk, fs=sr, nperseg=nperseg, noverlap=noverlap)
        if freqs is None:
            freqs = f
            psd_sum = p
        else:
            psd_sum += p
        n_chunks += 1

    if n_chunks == 0:
        # All chunks were shorter than nperseg; fall back to non-chunked
        return signal.welch(data, fs=sr, nperseg=nperseg, noverlap=noverlap)

    return freqs, psd_sum / n_chunks


def compute_third_octave_bands(
    freqs: np.ndarray, psd: np.ndarray
) -> np.ndarray:
    """Compute 1/3 octave band energy in dB for each center frequency.

    When a band is narrower than the frequency resolution (common at low
    frequencies with nperseg=4096 / 48kHz → df=11.7 Hz), interpolate the
    PSD at the band center to estimate energy instead of summing zero bins.
    """
    df = freqs[1] - freqs[0]
    result = np.empty(len(THIRD_OCTAVE_CENTERS))
    for i, fc in enumerate(THIRD_OCTAVE_CENTERS):
        lo = fc / _THIRD_OCT_FACTOR
        hi = fc * _THIRD_OCT_FACTOR
        mask = (freqs >= lo) & (freqs < hi)
        n_bins = np.sum(mask)
        if n_bins >= 1:
            energy = np.sum(psd[mask]) * df
        else:
            # Band is narrower than freq resolution — interpolate PSD
            # at band center and multiply by band width
            psd_interp = float(np.interp(fc, freqs, psd))
            energy = psd_interp * (hi - lo)
        result[i] = _db(energy)
    return result


def compute_low_intel_ratio(freqs: np.ndarray, psd: np.ndarray) -> float:
    """Compute Low (<200Hz) / Intelligibility (1-5kHz) energy ratio in dB.

    Based on ANSI S3.5-1997 band importance function:
    200Hz and below contribute ~6% to SII, while 1-5kHz contributes ~72%.
    A ratio near 0 dB indicates balanced low/intel energy.
    """
    low = _band_energy(freqs, psd, *LOW_RANGE)
    intel = _band_energy(freqs, psd, *INTEL_RANGE)
    return float(_db(low / (intel + 1e-20)))


def compute_spectral_centroid(
    freqs: np.ndarray, psd: np.ndarray,
    lo: float = 80, hi: float = 8000,
) -> float:
    """Compute spectral centroid (energy-weighted mean frequency)."""
    mask = (freqs >= lo) & (freqs <= hi)
    f_sel = freqs[mask]
    p_sel = psd[mask]
    return float(np.sum(f_sel * p_sel) / (np.sum(p_sel) + 1e-20))


def estimate_hpf(
    freqs: np.ndarray, psd_db: np.ndarray,
    passband: tuple[float, float] = HPF_PASSBAND,
) -> tuple[float | None, float | None, float | None]:
    """Estimate HPF -3dB point, -6dB point, and rolloff slope.

    Passband level is the average PSD in the passband region.
    Returns (hpf_3db_hz, hpf_6db_hz, rolloff_db_per_decade).
    """
    pb_mask = (freqs >= passband[0]) & (freqs <= passband[1])
    if not np.any(pb_mask):
        return None, None, None
    passband_level = np.mean(psd_db[pb_mask])

    low_mask = (freqs >= 20) & (freqs < passband[0])
    f_low = freqs[low_mask]
    db_low = psd_db[low_mask]

    # Rolloff slope (dB/decade) via linear regression on log-freq
    slope_mask = (freqs >= 40) & (freqs <= 120)
    if np.sum(slope_mask) >= 3:
        log_f = np.log10(freqs[slope_mask])
        slope = np.polyfit(log_f, psd_db[slope_mask], 1)[0]
        rolloff = float(slope)
    else:
        rolloff = None

    # Suppress false positives: if rolloff slope is shallower than ~6 dB/dec
    # (positive slopes indicate signal energy rising into the passband, not a
    # filter; near-flat slopes are noise floor), there is no meaningful HPF.
    if rolloff is None or rolloff < 6:
        return None, None, rolloff

    # -3dB crossing
    below_3 = np.where(db_low < passband_level - 3)[0]
    hpf_3db = float(f_low[below_3[-1]]) if len(below_3) > 0 else None

    # -6dB crossing
    below_6 = np.where(db_low < passband_level - 6)[0]
    hpf_6db = float(f_low[below_6[-1]]) if len(below_6) > 0 else None

    return hpf_3db, hpf_6db, rolloff


def compute_true_peak(data: np.ndarray, sr: int = SAMPLE_RATE) -> float:
    """Compute ITU-R BS.1770 True Peak via 4x oversampling.

    Measures per-channel and returns the maximum across all channels.
    Accepts 1D (mono) or 2D (samples, channels) arrays.
    Processes in chunks to limit memory usage.
    Returns true peak in dBTP.
    """
    if data.ndim == 1:
        data = data[:, np.newaxis]

    peak = 0.0
    for ch in range(data.shape[1]):
        ch_data = data[:, ch]
        for start in range(0, len(ch_data), _TRUE_PEAK_CHUNK):
            chunk = ch_data[start:start + _TRUE_PEAK_CHUNK]
            upsampled = signal.resample_poly(chunk, _TRUE_PEAK_OVERSAMPLE, 1)
            chunk_peak = float(np.max(np.abs(upsampled)))
            if chunk_peak > peak:
                peak = chunk_peak
    return max(float(20 * np.log10(peak + 1e-20)), -120.0)


def compute_spectral_tilt(
    freqs: np.ndarray, psd_db: np.ndarray,
    lo: float = 80, hi: float = 10000,
) -> float:
    """Compute spectral tilt (dB/octave) via linear regression on log2(freq).

    Negative values mean high frequencies are quieter (typical for music).
    Professional mixes typically show -3 to -4 dB/oct.
    """
    mask = (freqs >= lo) & (freqs <= hi)
    if np.sum(mask) < 3:
        return 0.0
    log2_f = np.log2(freqs[mask])
    slope = np.polyfit(log2_f, psd_db[mask], 1)[0]
    return float(slope)


def compute_presence_mid_ratio(freqs: np.ndarray, psd: np.ndarray) -> float:
    """Compute Presence (2-5kHz) / Mid (500-2kHz) energy ratio in dB.

    Positive = voice/instrument "cuts through"; negative = recessed.
    """
    presence = _band_energy(freqs, psd, 2000, 5000)
    mid = _band_energy(freqs, psd, 500, 2000)
    return float(_db(presence / (mid + 1e-20)))


def compute_brightness(freqs: np.ndarray, psd: np.ndarray) -> float:
    """Compute Air (5-10kHz) / (Mid+Presence 500-5kHz) energy ratio in dB.

    Measures relative high-frequency sparkle.
    """
    air = _band_energy(freqs, psd, 5000, 10000)
    mid_pres = _band_energy(freqs, psd, 500, 5000)
    return float(_db(air / (mid_pres + 1e-20)))


def estimate_hf_rolloff(
    freqs: np.ndarray, psd_db: np.ndarray,
    ref_band: tuple[float, float] = (500, 2000),
    threshold: float = -10,
) -> float | None:
    """Estimate high-frequency rolloff point.

    Finds the frequency above ref_band where PSD drops below
    ref_band average + threshold (dB).
    Detects LPF or codec high-frequency cutoff.
    """
    ref_mask = (freqs >= ref_band[0]) & (freqs <= ref_band[1])
    if not np.any(ref_mask):
        return None
    ref_level = np.mean(psd_db[ref_mask])
    target = ref_level + threshold

    hi_mask = freqs > ref_band[1]
    f_hi = freqs[hi_mask]
    db_hi = psd_db[hi_mask]

    below = np.where(db_hi < target)[0]
    if len(below) == 0:
        return None
    return float(f_hi[below[0]])


def analyze_track(
    data: np.ndarray,
    label: str = "track",
    sr: int = SAMPLE_RATE,
    stereo_data: np.ndarray | None = None,
) -> SpectrumResult:
    """Run full spectral analysis on a mono float32 PCM array.

    Non-finite samples are replaced in the arrays passed in, so the PCM is
    held in memory once.

    Args:
        data: mono audio samples (float32, values in [-1, 1]).
        label: identifier for this track (e.g. "original", "v3").
        sr: sample rate in Hz.
        stereo_data: optional stereo PCM (samples, channels) for True Peak.
            If None, True Peak is computed from mono data.

    Returns:
        SpectrumResult with all computed metrics.
    """
    if len(data) < 2:
        raise ValueError("data must have at least 2 samples")

    # Sanitize non-finite samples (some codecs / float32 WAV can yield NaN / ±Inf)
    # so downstream stats never produce JSON-incompatible values.
    data = np.nan_to_num(data, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)
    if stereo_data is not None:
        stereo_data = np.nan_to_num(stereo_data, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)

    duration = len(data) / sr
    rms = float(20 * np.log10(np.sqrt(np.mean(data ** 2)) + 1e-20))
    peak = float(20 * np.log10(np.max(np.abs(data)) + 1e-20))
    tp_source = stereo_data if stereo_data is not None else data
    true_peak = compute_true_peak(tp_source, sr)
    # Silence guard: when rms is at the floor (≤ -120 dBFS), crest factor
    # becomes meaningless (true_peak - (-120)) and can yield nonsensical
    # triple-digit dB values.  Report 0.0 dB instead.
    is_silent = rms <= -120
    if is_silent:
        crest = 0.0
    else:
        crest = true_peak - rms

    freqs, psd = compute_welch(data, sr)
    psd_db = _db(psd)

    band_energy_db = compute_third_octave_bands(freqs, psd)
    centroid = compute_spectral_centroid(freqs, psd)
    hpf_3, hpf_6, rolloff = estimate_hpf(freqs, psd_db)
    tilt = compute_spectral_tilt(freqs, psd_db)
    hf_roll = estimate_hf_rolloff(freqs, psd_db)
    # For silent input, band-ratio metrics collapse to _db(1e-20 / 1e-20) ≈
    # -200 dB which is noise, not a real measurement.  Report None so the
    # frontend can render "N/A" instead of a misleading fixed value.
    if is_silent:
        ratio = None
        pres_mid = None
        bright = None
    else:
        ratio = compute_low_intel_ratio(freqs, psd)
        pres_mid = compute_presence_mid_ratio(freqs, psd)
        bright = compute_brightness(freqs, psd)

    bands = {}
    for name, (lo, hi) in BAND_DEFS.items():
        e = _band_energy(freqs, psd, lo, hi)
        bands[name] = float(_db(e))

    return SpectrumResult(
        label=label,
        sample_rate=sr,
        duration_sec=duration,
        rms_dbfs=rms,
        peak_dbfs=peak,
        freqs=freqs,
        psd=psd,
        psd_db=psd_db,
        band_centers=THIRD_OCTAVE_CENTERS,
        band_energy_db=band_energy_db,
        low_intel_ratio_db=ratio,
        spectral_centroid_hz=centroid,
        hpf_3db_hz=hpf_3,
        hpf_6db_hz=hpf_6,
        rolloff_db_per_decade=rolloff,
        crest_factor_db=crest,
        true_peak_dbtp=true_peak,
        spectral_tilt_db_oct=tilt,
        presence_mid_ratio_db=pres_mid,
        brightness_db=bright,
        hf_rolloff_hz=hf_roll,
        band_energy=bands,
    )


EQ_BANDS_DEFAULT = 5
EQ_FIT_RANGE = (20.0, 16000.0)
EQ_GRID_STEP_OCT = 1 / 24
EQ_SMOOTH_OCT = 1 / 6
EQ_GAIN_LIMIT_DB = 24.0
EQ_Q_RANGE = (0.3, 10.0)
EQ_STOP_DB = 0.5


def peaking_eq_response_db(
    freqs: np.ndarray, f0: float, gain_db: float, q: float, sample_rate: int,
) -> np.ndarray:
    """Magnitude (dB) of an RBJ cookbook peaking biquad at each frequency."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / sample_rate
    alpha = np.sin(w0) / (2 * q)
    b = np.array([1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a])
    den = np.array([1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a])
    z = np.exp(-1j * 2 * np.pi * np.asarray(freqs, dtype=float) / sample_rate)
    h = (b[0] + b[1] * z + b[2] * z ** 2) / (den[0] + den[1] * z + den[2] * z ** 2)
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


def _q_from_width(grid: np.ndarray, residual: np.ndarray, idx: int) -> float:
    """Q from the octave width where |residual| stays above half its peak."""
    half = abs(residual[idx]) / 2
    sign = np.sign(residual[idx])
    lo = idx
    while lo > 0 and sign * residual[lo - 1] > half:
        lo -= 1
    hi = idx
    while hi < len(grid) - 1 and sign * residual[hi + 1] > half:
        hi += 1
    bw = max(math.log2(grid[hi] / grid[lo]), EQ_GRID_STEP_OCT)
    q = math.sqrt(2 ** bw) / (2 ** bw - 1)
    return float(np.clip(q, *EQ_Q_RANGE))


def estimate_parametric_eq(
    freqs: np.ndarray,
    delta_db: np.ndarray,
    n_bands: int = EQ_BANDS_DEFAULT,
    sample_rate: int = SAMPLE_RATE,
) -> dict | None:
    """Fit a preamp gain plus up to ``n_bands`` peaking filters to a transfer function.

    The transfer function is smoothed over EQ_SMOOTH_OCT and resampled onto a
    log-frequency grid (EQ_GRID_STEP_OCT) inside EQ_FIT_RANGE, clipped below
    0.45 * sample_rate.  Bands are added one at a time at the largest residual
    and all parameters are refined jointly by least squares after each addition;
    adding stops once the largest residual is below EQ_STOP_DB.  Returns None
    when fewer than 8 grid points fall inside the fit range.
    """
    from scipy.optimize import least_squares

    freqs = np.asarray(freqs, dtype=float)
    delta_db = np.asarray(delta_db, dtype=float)
    ok = np.isfinite(freqs) & np.isfinite(delta_db) & (freqs > 0)
    freqs, delta_db = freqs[ok], delta_db[ok]
    if freqs.size == 0:
        return None
    lo = EQ_FIT_RANGE[0]
    hi = min(EQ_FIT_RANGE[1], 0.45 * sample_rate, float(freqs[-1]))
    if hi <= lo:
        return None
    grid = lo * 2 ** np.arange(0, math.log2(hi / lo), EQ_GRID_STEP_OCT)
    if grid.size < 8:
        return None
    half = 2 ** (EQ_SMOOTH_OCT / 2)
    target = np.empty(grid.size)
    for i, f in enumerate(grid):
        sel = (freqs >= f / half) & (freqs <= f * half)
        target[i] = float(np.mean(delta_db[sel])) if sel.any() else float(np.interp(f, freqs, delta_db))

    log_lo, log_hi = math.log2(lo), math.log2(hi)

    def model(p: np.ndarray) -> np.ndarray:
        out = np.full(grid.size, p[0])
        for k in range(1, len(p), 3):
            out = out + peaking_eq_response_db(grid, 2 ** p[k], p[k + 1], 2 ** p[k + 2], sample_rate)
        return out

    def bounds(n: int) -> tuple[list[float], list[float]]:
        lb = [-np.inf] + [log_lo, -EQ_GAIN_LIMIT_DB, math.log2(EQ_Q_RANGE[0])] * n
        ub = [np.inf] + [log_hi, EQ_GAIN_LIMIT_DB, math.log2(EQ_Q_RANGE[1])] * n
        return lb, ub

    params = np.array([float(np.median(target))])
    residual = target - model(params)
    for _ in range(max(0, int(n_bands))):
        idx = int(np.argmax(np.abs(residual)))
        if abs(residual[idx]) < EQ_STOP_DB:
            break
        gain = float(np.clip(residual[idx], -EQ_GAIN_LIMIT_DB, EQ_GAIN_LIMIT_DB))
        q = _q_from_width(grid, residual, idx)
        params = np.concatenate([params, [math.log2(grid[idx]), gain, math.log2(q)]])
        lb, ub = bounds((len(params) - 1) // 3)
        params = np.clip(params, lb, ub)
        fit = least_squares(lambda p: model(p) - target, params, bounds=(lb, ub))
        params = fit.x
        residual = target - model(params)

    bands = [
        {
            "freq_hz": round(float(2 ** params[k]), 1),
            "gain_db": round(float(params[k + 1]), 1),
            "q": round(float(2 ** params[k + 2]), 2),
        }
        for k in range(1, len(params), 3)
    ]
    bands.sort(key=lambda b: b["freq_hz"])
    return {
        "preamp_db": round(float(params[0]), 1),
        "bands": bands,
        "residual_rms_db": round(float(np.sqrt(np.mean(residual ** 2))), 2),
        "fit_range_hz": [round(lo, 1), round(hi, 1)],
    }


def compare_tracks(
    results: list[SpectrumResult],
    eq_bands: int = EQ_BANDS_DEFAULT,
) -> CompareResult:
    """Compare multiple SpectrumResults and compute transfer functions.

    Transfer functions are computed against the first track (reference).
    Each carries ``eq``: the parametric EQ that, applied to the reference,
    approximates the other track (see estimate_parametric_eq).
    """
    if len(results) < 2:
        return CompareResult(tracks=results, transfer_functions=[])

    ref = results[0]
    tfs = []
    for i, other in enumerate(results[1:], start=1):
        # Clip the reference frequency grid to the common Nyquist band when
        # sample rates differ, so we never extrapolate above the other
        # track's Nyquist frequency.
        nyquist = min(float(ref.freqs[-1]), float(other.freqs[-1]))
        grid = ref.freqs[ref.freqs <= nyquist]
        if len(other.freqs) == len(grid) and np.array_equal(other.freqs, grid):
            delta = other.psd_db[:len(grid)] - ref.psd_db[:len(grid)]
        else:
            delta = np.interp(grid, other.freqs, other.psd_db) - ref.psd_db[:len(grid)]
        tf = {
            "label": f"{other.label} − {ref.label}",
            "track_index": i,
            "freqs": grid,
            "delta_db": delta,
            "eq": estimate_parametric_eq(grid, delta, eq_bands, ref.sample_rate),
        }
        if ref.sample_rate != other.sample_rate:
            tf["warning"] = (
                f"sample rate mismatch ({ref.sample_rate} vs "
                f"{other.sample_rate}); clipped to {nyquist:.0f} Hz"
            )
        tfs.append(tf)

    return CompareResult(tracks=results, transfer_functions=tfs)
