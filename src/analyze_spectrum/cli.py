"""CLI entry point for analyze-spectrum."""

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

from analyze_spectrum import __version__, make_compare_meta, make_meta, recorded_minutes
from analyze_spectrum.analysis import EQ_BANDS_DEFAULT, analyze_track, compare_tracks
from analyze_spectrum.download import compute_middle, is_url, resolve_source
from analyze_spectrum.pcm import extract_audio, probe_info
from analyze_common.tempdirs import InstanceLock


def _print_summary(result) -> None:
    """Print analysis summary to stdout."""
    s = result
    print(f"\n  [{s.label}]")
    print(f"  Duration: {s.duration_sec:.2f}s  RMS: {s.rms_dbfs:.1f} dBFS  Peak: {s.peak_dbfs:.1f} dBFS")
    if s.low_intel_ratio_db is not None:
        print(f"  Low/Intel ratio: {s.low_intel_ratio_db:+.1f} dB")
    else:
        print(f"  Low/Intel ratio: N/A")
    print(f"  Spectral centroid: {s.spectral_centroid_hz:.0f} Hz")
    if s.hpf_3db_hz is not None:
        print(f"  HPF -3dB: ~{s.hpf_3db_hz:.0f} Hz", end="")
        if s.rolloff_db_per_decade is not None:
            print(f"  ({s.rolloff_db_per_decade:.0f} dB/dec)", end="")
        print()
    print(f"  Band energy:")
    for name, val in s.band_energy.items():
        print(f"    {name:20s}: {val:+.1f} dB")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="analyze-spectrum",
        description="Spectral analysis and EQ verification tool.",
    )
    parser.add_argument("sources", nargs="+",
                        help="Audio file paths or URLs")
    def _positive_finite_float(v):
        f = float(v)
        if not math.isfinite(f) or f <= 0:
            raise argparse.ArgumentTypeError(f"must be a positive finite number, got {v!r}")
        if f > 240:
            raise argparse.ArgumentTypeError("duration must be <= 240 minutes")
        return f

    parser.add_argument("--duration", type=_positive_finite_float, default=None,
                        help="Analyze only N minutes from the middle")
    parser.add_argument("--output-dir", type=str, default=None,
                        help="Output directory for JSON results")
    def _non_negative_int(v):
        n = int(v)
        if n < 0:
            raise argparse.ArgumentTypeError(f"must be 0 or greater, got {v!r}")
        return n

    parser.add_argument("--eq-bands", type=_non_negative_int, default=EQ_BANDS_DEFAULT,
                        help=f"Max peaking bands in the estimated EQ per transfer function "
                             f"(default {EQ_BANDS_DEFAULT})")
    parser.add_argument("--json", action="store_true",
                        help="Output raw JSON to stdout")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    results = []
    cut_minutes = None
    with InstanceLock("spectrum_"), tempfile.TemporaryDirectory(prefix="spectrum_") as workdir:
        for i, source in enumerate(args.sources):
            print(f"[{i + 1}/{len(args.sources)}] Processing: {source}", file=sys.stderr)

            try:
                path, label = resolve_source(source, workdir)
                ch, total_sec = probe_info(path)
            except Exception as exc:
                print(f"  Error: {exc}", file=sys.stderr)
                return 1

            ss, dur = None, None
            if args.duration is not None:
                ss, dur, msg = compute_middle(total_sec, args.duration)
                print(f"  {msg}", file=sys.stderr)
            cut_minutes = recorded_minutes(args.duration, ss) or cut_minutes

            print(f"  Extracting PCM...", file=sys.stderr)
            try:
                mono, stereo = extract_audio(path, ss=ss, duration=dur, channels=ch)
            except Exception as exc:
                print(f"  Error extracting audio: {exc}", file=sys.stderr)
                return 1

            print(f"  Analyzing spectrum...", file=sys.stderr)
            try:
                result = analyze_track(mono, label=label, stereo_data=stereo)
            except Exception as exc:
                print(f"  Error analyzing: {exc}", file=sys.stderr)
                return 1
            del mono, stereo  # freed before the next source is downloaded and extracted
            results.append(result)
            _print_summary(result)

    if len(results) >= 2:
        comparison = compare_tracks(results, eq_bands=args.eq_bands)
        print(f"\n=== Transfer Functions ===")
        for tf in comparison.transfer_functions:
            # Show summary of transfer function
            freqs = tf["freqs"]
            delta = tf["delta_db"]
            low_mask = (freqs >= 20) & (freqs < 200)
            mid_mask = (freqs >= 500) & (freqs < 2000)
            hi_mask = (freqs >= 2000) & (freqs < 5000)
            print(f"  {tf['label']}:")
            print(f"    Low (<200Hz):  {np.mean(delta[low_mask]):+.1f} dB avg")
            print(f"    Mid (500-2k):  {np.mean(delta[mid_mask]):+.1f} dB avg")
            print(f"    Pres (2-5k):   {np.mean(delta[hi_mask]):+.1f} dB avg")
            eq = tf.get("eq")
            if eq is not None:
                lo, hi = eq["fit_range_hz"]
                print(f"    Estimated EQ ({lo:.0f}-{hi:.0f} Hz, residual {eq['residual_rms_db']:.2f} dB rms):")
                print(f"      Preamp: {eq['preamp_db']:+.1f} dB")
                for b in eq["bands"]:
                    print(f"      Peak {b['freq_hz']:8.1f} Hz  {b['gain_db']:+5.1f} dB  Q {b['q']:.2f}")

        output_data = comparison.to_dict()
        output_data["meta"] = make_compare_meta(args.sources, cut_minutes)
    else:
        output_data = results[0].to_dict()
        output_data["meta"] = make_meta(args.sources[0], cut_minutes)

    if args.json:
        print(json.dumps(output_data, ensure_ascii=False, allow_nan=False))

    if args.output_dir:
        out_dir = Path(args.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "analysis.json"
        if out_path.exists():
            n = 1
            while True:
                out_path = out_dir / f"analysis_{n}.json"
                if not out_path.exists():
                    break
                n += 1
        out_path.write_text(json.dumps(output_data, ensure_ascii=False, indent=2, allow_nan=False))
        print(f"\nSaved: {out_path}", file=sys.stderr)

    return 0
