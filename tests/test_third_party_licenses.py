"""The license texts THIRD_PARTY_LICENSES.txt names and their bundling: py-analyze-common's
analyze_common.testing.third_party_licenses. Also the pin the notice points at for the release of the macOS build."""

from pathlib import Path

from analyze_common.testing.third_party_licenses import *  # noqa: F401,F403

_ROOT = Path(__file__).resolve().parents[1]


def test_the_bundle_puts_the_pin_next_to_the_notice():
    """The notice names the release of the macOS build by ffmpeg.json next to it, so the spec ships the pin there."""
    notice = " ".join((_ROOT / "THIRD_PARTY_LICENSES.txt").read_text(encoding="utf-8").split())
    assert "ffmpeg.json next to this file names that release" in notice
    (spec,) = _ROOT.glob("*.spec")
    assert '(os.path.join(ROOT, "build_assets/ffmpeg.json"), "."),' in spec.read_text(encoding="utf-8")
