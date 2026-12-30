"""Render charts and their PNG export with the real browser scripts."""

import base64
import struct

import numpy as np
import pytest

from analyze_spectrum.analysis import analyze_track, compare_tracks
from tests.test_frontend import _HAS_PLAYWRIGHT, _app_server


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_transfer_curve_and_eq_are_in_the_rendered_comparison_and_export(theme, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label="Reference"), analyze_track(samples * 2, label="Louder")]
    data = compare_tracks(tracks).to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, device_scale_factor=2, locale="en-US")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.evaluate("mode => { window.i18n.setLang('en'); setThemeMode(mode); }", theme)
                page.evaluate("data => { clearResults(); renderCompare(data); }", data)
                page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                assert page.locator(".chart-title", has_text="Transfer Function").count() == 1
                assert "Preamp" in page.locator("#results").inner_text()
                # Sample the gain curve between grid lines and below the legend.
                pixel = page.evaluate("""() => {
                    const canvas = chartCanvasRefs.find(ref => ref.title === 'Transfer Function').canvas;
                    const ratio = window.devicePixelRatio;
                    const x = (55 + (canvas.clientWidth - 75) / 2) * ratio;
                    const gain = 20 * Math.log10(2);
                    const y = (36 + (canvas.clientHeight - 86) * (1 - (gain + 20) / 40)) * ratio;
                    const pixels = canvas.getContext('2d').getImageData(Math.floor(x)-2, Math.floor(y)-2, 5, 5).data;
                    let ink = 0;
                    for (let i = 3; i < pixels.length; i += 4) if (pixels[i]) ink++;
                    return ink;
                }""")
                assert pixel > 0
                exported = page.evaluate("""async data => {
                    const url = captureImage(data);
                    const image = new Image();
                    image.src = url;
                    await image.decode();
                    const canvas = document.createElement('canvas');
                    canvas.width = image.width; canvas.height = image.height;
                    const ctx = canvas.getContext('2d');
                    ctx.drawImage(image, 0, 0);
                    const color = getThemeColors().trackColors[1].slice(1).match(/../g).map(value => parseInt(value, 16));
                    const pixels = ctx.getImageData(0, 2400, canvas.width, canvas.height - 2400).data;
                    let chartPixels = 0;
                    for (let i = 0; i < pixels.length; i += 4)
                        if (color.every((value, channel) => pixels[i+channel] === value)) chartPixels++;
                    return {url, chartPixels};
                }""", data)
                assert exported["chartPixels"] > 0
                png = base64.b64decode(exported["url"].split(",", 1)[1])
                assert png[:8] == b"\x89PNG\r\n\x1a\n"
                width, height = struct.unpack(">II", png[16:24])
                assert width == 2200
                assert height > 2500
                assert errors == []
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
def test_chart_text_is_drawn_in_the_font_of_the_page(monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label="Reference"), analyze_track(samples * 2, label="Louder")]
    data = compare_tracks(tracks).to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.add_init_script("""
                    window.__chartFonts = new Map();
                    const fillText = CanvasRenderingContext2D.prototype.fillText;
                    CanvasRenderingContext2D.prototype.fillText = function (...args) {
                        const fonts = window.__chartFonts.get(this.canvas) || new Set();
                        window.__chartFonts.set(this.canvas, fonts.add(this.font));
                        return fillText.apply(this, args);
                    };
                """)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.evaluate("window.i18n.setLang('en')")
                page.evaluate("data => { clearResults(); renderCompare(data); }", data)
                page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                fonts = page.evaluate("""() => Object.fromEntries(chartCanvasRefs.map(
                    ref => [ref.title, Array.from(window.__chartFonts.get(ref.canvas) || [])]))""")
                assert {"PSD Spectrum", "1/3 Octave Band Analysis", "Transfer Function", "Low-End Detail", "Mid-High Detail"} <= set(fonts)
                page_families = page.evaluate("getComputedStyle(document.body).fontFamily").split(", ")
                for title, used in fonts.items():
                    assert used, title
                    assert all(font.split("px ", 1)[1].split(", ") == page_families for font in used), (title, used)
                legend = page.evaluate("getComputedStyle(document.querySelector('.u-legend .u-label')).fontFamily")
                assert legend.split(", ") == page_families
                exported = page.evaluate("""data => {
                    window.__chartFonts.clear();
                    captureImage(data);
                    return Array.from(window.__chartFonts.values()).flatMap(fonts => Array.from(fonts));
                }""", data)
                assert exported
                assert all(font.split("px ", 1)[1].split(", ") == page_families for font in exported), exported
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


_TEXT_RECORDER = """
    window.__texts = [];
    window.__lines = [];
    const fillText = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest) {
        const size = this.measureText(String(text));
        const left = this.textAlign === 'center' ? x - size.width / 2 : this.textAlign === 'right' ? x - size.width : x;
        const m = this.getTransform();
        const corners = [
            [left, y - size.actualBoundingBoxAscent], [left + size.width, y - size.actualBoundingBoxAscent],
            [left, y + size.actualBoundingBoxDescent], [left + size.width, y + size.actualBoundingBoxDescent],
        ].map(([cx, cy]) => [m.a * cx + m.c * cy + m.e, m.b * cx + m.d * cy + m.f]);
        window.__texts.push({
            text: String(text), canvas: this.canvas, align: this.textAlign, y,
            x0: Math.min(...corners.map(c => c[0])), x1: Math.max(...corners.map(c => c[0])),
            y0: Math.min(...corners.map(c => c[1])), y1: Math.max(...corners.map(c => c[1])),
        });
        return fillText.call(this, text, x, y, ...rest);
    };
    const moveTo = CanvasRenderingContext2D.prototype.moveTo;
    const lineTo = CanvasRenderingContext2D.prototype.lineTo;
    CanvasRenderingContext2D.prototype.moveTo = function (x, y) { this.__from = [x, y]; return moveTo.call(this, x, y); };
    CanvasRenderingContext2D.prototype.lineTo = function (x, y) {
        if (this.__from && this.__from[1] === y) window.__lines.push({y, length: Math.abs(x - this.__from[0])});
        return lineTo.call(this, x, y);
    };
"""


# Records the canvas, the color and the line width of each stroke.
_STROKE_RECORDER = """
    window.__strokes = [];
    const stroke = CanvasRenderingContext2D.prototype.stroke;
    CanvasRenderingContext2D.prototype.stroke = function () {
        window.__strokes.push({canvas: this.canvas, color: String(this.strokeStyle).toLowerCase(), width: this.lineWidth});
        return stroke.apply(this, arguments);
    };
"""


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("without_bins, positions", [(None, [1, 2]), (1, [2])], ids=["all", "one_without_bins"])
def test_transfer_curves_have_the_color_of_their_track(without_bins, positions, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples * (i + 1), label=f"Track {i}").to_dict() for i in range(3)]
    if without_bins is not None:
        tracks[without_bins]["spectrum"] = {"freqs": [], "psd_db": []}
    data = {"tracks": tracks, "transfer_functions": gui._transfer_functions_from_dicts(tracks), "meta": {}}
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.add_init_script(_STROKE_RECORDER)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                drawn = page.evaluate("""data => {
                    clearResults();
                    renderCompare(data);
                    // The track positions of the strokes of a line width in a chart, by their palette color.
                    const palette = getThemeColors().trackColors.map(color => color.toLowerCase());
                    const strokes = (title, width) => window.__strokes
                        .filter(s => s.canvas === chartCanvasRefs.find(ref => ref.title === title).canvas)
                        .filter(s => Math.abs(s.width - width) < 0.01 && palette.includes(s.color))
                        .map(s => palette.indexOf(s.color));
                    return {
                        curves: strokes('Transfer Function', 1.8), legend: strokes('Transfer Function', 2),
                        tracks: strokes('Mid-High Detail', 1.8),
                    };
                }""", data)
                assert drawn == {"curves": positions, "legend": positions, "tracks": [0, 1, 2]}
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("low, high, step", [(-10, 10, 5), (-25, 25, 5), (-60, 30, 10), (-110, 95, 20), (-210, 210, 50)])
def test_transfer_tick_labels_stay_apart_on_any_range(low, high, step, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.add_init_script(_TEXT_RECORDER)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                ticks = page.evaluate("""([low, high]) => {
                    const canvas = document.createElement('canvas');
                    canvas.style.cssText = 'display:block;width:1000px;height:280px';
                    document.body.appendChild(canvas);
                    window.__texts.length = 0;
                    window.__lines.length = 0;
                    renderTransfer(canvas, [{label: 'A', track_index: 1, freqs: [20, 1000, 20000], delta_db: [low, 0, high]}]);
                    return {
                        labels: window.__texts.filter(t => t.align === 'right').map(t => ({db: Number(t.text), y: t.y})),
                        lines: window.__lines.slice(),
                    };
                }""", [low, high])
                values = [tick["db"] for tick in ticks["labels"]]
                assert 0 in values
                assert all(value % step == 0 for value in values)
                assert all(b - a == step for a, b in zip(values, values[1:]))
                gaps = [a["y"] - b["y"] for a, b in zip(ticks["labels"], ticks["labels"][1:])]
                assert min(gaps) >= 14
                # Each label sits 3 px below its grid line, which spans the plot; the legend's swatches are short.
                grid = {round(line["y"], 3) for line in ticks["lines"] if line["length"] > 100}
                assert {round(tick["y"] - 3, 3) for tick in ticks["labels"]} == grid
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("names", [
    ["A", "B", "C", "D", "E", "F"],
    ["ノイズ一", "ノイズ二", "ノイズ三", "ノイズ四", "ノイズ五", "ノイズ六"],
    [f"Track {i} Official Audio Remaster Live At Some Very Long Venue Name" for i in range(6)],
    [f"とても長い日本語の題名がついた動画の音声トラック番号{i}を比較するための試料です" * 2 for i in range(6)],
], ids=["short", "short_ja", "long", "long_ja"])
def test_legend_stays_clear_of_other_chart_text_and_on_the_canvas(names, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for width in (1100, 900, 500):
                    page = browser.new_page(viewport={"width": width, "height": 800}, locale="en-US")
                    page.add_init_script(_TEXT_RECORDER)
                    page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                    page.evaluate("window.analyzeUpdate.ready")
                    page.evaluate("window.i18n.setLang('en')")
                    for count in (2, 6):
                        tracks = [analyze_track(samples * (i + 1), label=names[i]) for i in range(count)]
                        data = compare_tracks(tracks).to_dict()
                        problems = page.evaluate("""data => {
                            window.__texts.length = 0;
                            clearResults();
                            renderCompare(data);
                            const labels = data.tracks.map(t => t.label).concat(data.transfer_functions.map(t => t.label));
                            const isLegend = text => labels.includes(text) ||
                                (text.endsWith('...') && labels.some(label => label.startsWith(text.slice(0, -3))));
                            const problems = [];
                            let legends = 0;
                            for (const ref of chartCanvasRefs) {
                                const texts = window.__texts.filter(t => t.canvas === ref.canvas);
                                for (const a of texts.filter(t => isLegend(t.text))) {
                                    legends++;
                                    if (a.x0 < 0 || a.x1 > ref.canvas.clientWidth) problems.push([ref.title, 'off the canvas', a.text]);
                                    for (const b of texts) {
                                        if (a === b) continue;
                                        if (Math.min(a.x1, b.x1) > Math.max(a.x0, b.x0) && Math.min(a.y1, b.y1) > Math.max(a.y0, b.y0))
                                            problems.push([ref.title, a.text, b.text]);
                                    }
                                }
                            }
                            return {legends, problems};
                        }""", data)
                        assert problems["legends"] >= 3 * count, (width, count)
                        assert problems["problems"] == [], (width, count)
                    page.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
def test_truncated_text_keeps_whole_characters(monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                results = page.evaluate(r"""() => {
                    const ctx = document.createElement('canvas').getContext('2d');
                    const text = '\u{1F3B5}'.repeat(40);
                    const full = ctx.measureText(text).width;
                    const rows = [];
                    for (let maxW = 20; maxW < full; maxW += 3) rows.push(_truncText(ctx, text, maxW));
                    const names = [0, 1].map(n => safeName('x'.repeat(n) + '\u{1F3B5}'.repeat(60)));
                    return {rows, lone: rows.filter(row => /[\uD800-\uDBFF]\.\.\.$/.test(row)).length, names};
                }""")
                assert results["rows"]
                assert results["lone"] == 0
                # The label in a saved file's name: at most 80 UTF-16 code units, two of them an emoji.
                assert results["names"] == ["\U0001F3B5" * 40, "x" + "\U0001F3B5" * 39]
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
@pytest.mark.parametrize("name", ["Song", "W" * 150], ids=["short", "long"])
def test_png_names_stay_inside_the_image_and_clear_of_the_version(name, kind, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label=name), analyze_track(samples * 2, label=name)]
    data = compare_tracks(tracks).to_dict() if kind == "compare" else tracks[0].to_dict()
    data["meta"] = {"version": "10.20.30"}
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.evaluate("window.i18n.setLang('en')")
                page.evaluate("({data, compare}) => { clearResults(); if (compare) renderCompare(data); else renderSingle(data); }",
                              {"data": data, "compare": kind == "compare"})
                page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                texts = page.evaluate("""data => {
                    const context = CanvasRenderingContext2D.prototype, fillText = context.fillText, texts = [];
                    context.fillText = function (text, x, y) {
                        const width = this.measureText(text).width;
                        const left = x - ({center: width / 2, right: width}[this.textAlign] || 0);
                        texts.push({text, left, right: left + width, font: this.font, align: this.textAlign});
                        return fillText.apply(this, arguments);
                    };
                    try { captureImage(data); } finally { context.fillText = fillText; }
                    return texts;
                }""", data)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    # The content of the PNG is 1052 of its 1100 CSS px wide.
    assert all(text["left"] >= 23.99 and text["right"] <= 1076.01 for text in texts), texts
    title = next(text for text in texts if text["font"].startswith("bold 18px"))
    version = next(text for text in texts if text["text"] == "analyze-spectrum v10.20.30")
    assert title["right"] + 11.99 <= version["left"], (title, version)
    # A single result has its name in the title, a comparison the names it compares above each EQ table.
    if kind == "single":
        whole, drawn = name, title["text"]
    else:
        whole, drawn = data["transfer_functions"][0]["label"], next(text["text"] for text in texts if text["align"] == "left")
    if name == "Song":
        assert drawn == whole
    else:
        assert drawn.endswith("...") and len(drawn) > 20 and whole.startswith(drawn[:-3]), drawn


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
def test_marker_labels_take_a_second_row_and_are_left_out_when_they_do_not_fit(monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    base = compare_tracks([analyze_track(samples, label=name) for name in "ABCD"]).to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1200, "height": 900}, locale="en-US")
                page.add_init_script(_TEXT_RECORDER)
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.evaluate("window.i18n.setLang('en')")

                def draw(hf, hpf):
                    return page.evaluate("""({data, hf, hpf}) => {
                        data.tracks.forEach((track, i) => {
                            track.summary.hf_rolloff_hz = hf[i] ?? null;
                            track.summary.hpf_3db_hz = hpf[i] ?? null;
                        });
                        window.__texts.length = 0;
                        window.__lines.length = 0;
                        clearResults();
                        renderCompare(data);
                        const rows = {};
                        for (const ref of chartCanvasRefs) {
                            const texts = window.__texts.filter(t => t.canvas === ref.canvas);
                            const labels = texts.filter(t => /^(HF|HPF) /.test(t.text));
                            if (labels.length) rows[ref.title] = {
                                labels: labels.map(t => ({text: t.text, y: t.y, x0: t.x0, x1: t.x1, y0: t.y0, y1: t.y1})),
                                others: texts.filter(t => !/^(HF|HPF) /.test(t.text)).map(t => ({x0: t.x0, x1: t.x1, y0: t.y0, y1: t.y1})),
                                bottom: ref.canvas.clientHeight,
                            };
                        }
                        return rows;
                    }""", {"data": base, "hf": hf, "hpf": hpf})

                def assert_clear(row):
                    every = row["labels"] + row["others"]
                    for label in row["labels"]:
                        assert label["y1"] <= row["bottom"]
                        for other in every:
                            if other is not label:
                                assert not (min(label["x1"], other["x1"]) > max(label["x0"], other["x0"])
                                            and min(label["y1"], other["y1"]) > max(label["y0"], other["y0"])), (label, other)

                apart = draw([13000, 16800], [59, 117])
                assert [label["text"] for label in apart["Mid-High Detail"]["labels"]] == ["HF 13.0kHz", "HF 16.8kHz"]
                assert len({label["y"] for label in apart["Mid-High Detail"]["labels"]}) == 1
                assert [label["text"] for label in apart["Low-End Detail"]["labels"]] == ["HPF 59Hz", "HPF 117Hz"]
                assert len({label["y"] for label in apart["Low-End Detail"]["labels"]}) == 1

                near = draw([16800, 18700, 17000, 17500], [82, 94, 88, 90])
                for title, count in (("Mid-High Detail", 2), ("Low-End Detail", 2)):
                    row = near[title]
                    assert len(row["labels"]) == count, row["labels"]
                    assert len({label["y"] for label in row["labels"]}) == 2
                    assert_clear(row)

                # At the middle of Mid-High Detail's log axis the second row would reach the axis title.
                at_title = draw([3100, 3200], [])["Mid-High Detail"]
                assert [label["text"] for label in at_title["labels"]] == ["HF 3.1kHz"]
                assert_clear(at_title)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
def test_png_export_is_the_same_size_at_every_display_scale(kind, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label="Reference"), analyze_track(samples * 2, label="Louder")]
    data = compare_tracks(tracks).to_dict() if kind == "compare" else tracks[0].to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                sizes = {}
                for scale in (1, 1.25, 1.5, 1.75, 2):
                    page = browser.new_page(viewport={"width": 1100, "height": 800}, device_scale_factor=scale, locale="en-US")
                    page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                    page.evaluate("window.analyzeUpdate.ready")
                    page.evaluate("window.i18n.setLang('en')")
                    page.evaluate("({data, compare}) => { clearResults(); if (compare) renderCompare(data); else renderSingle(data); }",
                                  {"data": data, "compare": kind == "compare"})
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    charts = page.evaluate("""() => chartCanvasRefs.map(ref => ({
                        box: _exportSize(ref.canvas), bitmap: {w: ref.canvas.width, h: ref.canvas.height}}))""")
                    assert len(charts) == (5 if kind == "compare" else 4)
                    if scale in (1, 2):
                        # A whole scale cuts no pixel, so the box is the bitmap; a border other than the one in common.css breaks this.
                        assert all(chart["bitmap"] == {"w": chart["box"]["w"] * scale, "h": chart["box"]["h"] * scale}
                                   for chart in charts), (scale, charts)
                    png = base64.b64decode(page.evaluate("data => captureImage(data)", data).split(",", 1)[1])
                    sizes[scale] = struct.unpack(">II", png[16:24])
                    page.close()
                assert set(sizes.values()) == {sizes[1]}, sizes
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
def test_png_export_is_as_high_as_what_it_draws(kind, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label="Reference"), analyze_track(samples * 2, label="Louder")]
    data = compare_tracks(tracks).to_dict() if kind == "compare" else tracks[0].to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                shrunk, gap = {}, {}
                for width in (1000, 1400):
                    page = browser.new_page(viewport={"width": width, "height": 800}, locale="en-US")
                    page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                    page.evaluate("window.analyzeUpdate.ready")
                    page.evaluate("window.i18n.setLang('en')")
                    page.evaluate("({data, compare}) => { clearResults(); if (compare) renderCompare(data); else renderSingle(data); }",
                                  {"data": data, "compare": kind == "compare"})
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    drawn = page.evaluate("""data => {
                        const calls = [];
                        const drawImage = CanvasRenderingContext2D.prototype.drawImage;
                        CanvasRenderingContext2D.prototype.drawImage = function (source, x, y, w, h) {
                            calls.push({y, w, h});
                            return drawImage.apply(this, arguments);
                        };
                        try {
                            return {url: captureImage(data), calls, boxes: chartCanvasRefs.map(ref => _exportSize(ref.canvas))};
                        } finally {
                            CanvasRenderingContext2D.prototype.drawImage = drawImage;
                        }
                    }""", data)
                    assert len(drawn["calls"]) == len(drawn["boxes"]) == (5 if kind == "compare" else 4)
                    shrunk[width] = [call["w"] < box["w"] for call, box in zip(drawn["calls"], drawn["boxes"])]
                    png = base64.b64decode(drawn["url"].split(",", 1)[1])
                    gap[width] = struct.unpack(">II", png[16:24])[1] / 2 - (drawn["calls"][-1]["y"] + drawn["calls"][-1]["h"])
                    page.close()
                # The wide page has a chart wider than the PNG's content, which is drawn smaller; the narrow one has none.
                assert any(shrunk[1400]) and not any(shrunk[1000]), shrunk
                # The PNG ends 16 + 24 CSS px under its last chart, its height rounded up to a whole CSS px.
                assert all(40 <= value < 41 for value in gap.values()), gap
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


# The tables of the PNG as they are drawn: the column edges of each and the span of each header's text. The band headers
# get texts as wide as `widths` asks for, so that the page's font does not decide which of them is too wide.
EXPORT_TABLES_JS = """({data, widths}) => {
    const context = CanvasRenderingContext2D.prototype;
    const original = {fillText: context.fillText, moveTo: context.moveTo, strokeRect: context.strokeRect};
    const translate = window.i18n.t;
    const measure = document.createElement('canvas').getContext('2d');
    measure.font = 'bold 13px ' + CHART_FONT_FAMILY;
    const texts = {};
    for (const [header, width] of Object.entries(widths)) {
        texts[header] = '';
        while (measure.measureText(texts[header]).width < width) texts[header] += 'i';
    }
    const drawn = [], moves = [], tables = [];
    context.fillText = function (text, x, y) {
        const half = this.measureText(text).width / 2;
        drawn.push({y, left: x - half, right: x + half});
        return original.fillText.apply(this, arguments);
    };
    context.moveTo = function (x, y) { moves.push({x, y}); return original.moveTo.apply(this, arguments); };
    context.strokeRect = function (x, y, w, h) { tables.push({x, y, w}); return original.strokeRect.apply(this, arguments); };
    window.i18n.t = key => texts[key] || translate(key);
    try {
        captureImage(data);
    } finally {
        Object.assign(context, original);
        window.i18n.t = translate;
    }
    return tables.map(({x, y, w}) => ({
        edges: [x, ...moves.filter(move => move.y === y).map(move => move.x), x + w],
        headers: drawn.filter(text => text.y === y + 13).map(({left, right}) => [left, right]),
    }));
}"""


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
def test_png_table_headers_stay_inside_their_columns(kind, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    # "Low (80-200)" fits an equal share of the comparison's table, but not of what "Low-Mid (200-500)" leaves.
    widths = {"Sub (20-80)": 60, "Low (80-200)": 102, "Low-Mid (200-500)": 170, "Mid (500-2k)": 90, "Presence (2-5k)": 80, "Air (5-10k)": 60}
    wide = ["Low (80-200)", "Low-Mid (200-500)"] if kind == "compare" else ["Low-Mid (200-500)"]
    data = _column_data(kind)
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.evaluate("window.i18n.setLang('en')")
                page.evaluate(RENDER_JS, {"data": data, "compare": kind == "compare"})
                page.evaluate(FRAMES_JS, 2)
                bands = page.evaluate(EXPORT_TABLES_JS, {"data": data, "widths": widths})[2]
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    edges, headers = bands["edges"], bands["headers"]
    columns = [right - left for left, right in zip(edges, edges[1:])]
    assert len(columns) == len(headers) == (7 if kind == "compare" else 6), bands
    # 6 CSS px stay free on each side of a header, as beside a value.
    assert all(left + 6 <= text[0] + 0.01 and text[1] <= right - 6 + 0.01
               for left, right, text in zip(edges, edges[1:], headers)), bands
    if kind == "compare":
        assert columns.pop(0) == 316, columns  # 30% of the table's 1052 CSS px
    equal = [column for name, column in zip(widths, columns) if name not in wide]
    assert max(equal) - min(equal) < 0.01, columns
    assert all(column > max(equal) + 1 for name, column in zip(widths, columns) if name in wide), columns


COLUMN_JS = """() => {
    const results = document.getElementById('results');
    const uplotCanvases = activeUPlots.map(u => u.ctx.canvas);
    return {
        scrolls: document.documentElement.scrollHeight > innerHeight,
        scrollbar: innerWidth - document.documentElement.clientWidth,
        column: results.getBoundingClientRect().right,
        charts: chartCanvasRefs.map(ref => ref.canvas.getBoundingClientRect().right),
        uplots: activeUPlots.map(u => [u.width, u.root.parentElement.clientWidth]),
        canvases: chartCanvasRefs.filter(ref => !uplotCanvases.includes(ref.canvas))
            .map(ref => [ref.canvas.width / devicePixelRatio, ref.canvas.clientWidth]),
    };
}"""

FRAMES_JS = "n => new Promise(resolve => { const next = k => k ? requestAnimationFrame(() => next(k - 1)) : resolve(); next(n); })"

RENDER_JS = "({data, compare}) => { clearResults(); if (compare) renderCompare(data); else renderSingle(data); }"


def _column_data(kind):
    samples = np.random.default_rng(7).normal(0, 0.05, 12000)
    tracks = [analyze_track(samples, label="Reference"), analyze_track(samples * 2, label="Louder")]
    return compare_tracks(tracks).to_dict() if kind == "compare" else tracks[0].to_dict()


def _assert_charts_fit_the_column(layout):
    # Each uPlot chart is as wide as its wrapper, each canvas chart's bitmap as wide as its canvas, and no chart ends
    # right of the result column.
    assert layout["uplots"] and all(width == column for width, column in layout["uplots"]), layout
    assert layout["canvases"] and all(bitmap == box for bitmap, box in layout["canvases"]), layout
    assert max(layout["charts"]) <= layout["column"], layout


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
def test_charts_stay_inside_the_column_when_the_result_makes_the_page_scroll(kind, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    data = _column_data(kind)
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, ignore_default_args=["--hide-scrollbars"])
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                # Without Playwright's --hide-scrollbars and with the scrollbar styled 12 px wide, the result's scrollbar
                # takes 12 px of the page (checked below), a width other than the engine's default.
                page.add_style_tag(content="::-webkit-scrollbar { width: 12px; }")
                # Read in the task that draws the result, before the page is painted with it, and again two frames on.
                drawn = page.evaluate("args => { (" + RENDER_JS + ")(args); return (" + COLUMN_JS + ")(); }",
                                      {"data": data, "compare": kind == "compare"})
                page.evaluate(FRAMES_JS, 2)
                for layout in (drawn, page.evaluate(COLUMN_JS)):
                    assert layout["scrolls"] and layout["scrollbar"] == 12, layout
                    _assert_charts_fit_the_column(layout)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
@pytest.mark.parametrize("kind", ["single", "compare"])
@pytest.mark.parametrize("change", ["appears", "goes"])
def test_charts_fit_the_column_again_when_the_scrollbar_comes_or_goes_after_the_draw(kind, change, monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui

    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    data = _column_data(kind)
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, ignore_default_args=["--hide-scrollbars"])
            try:
                # The result is taller than 800 px and shorter than 4000 px; while it is drawn the page's overflow holds
                # the scrollbar away (appears) or on (goes), and dropping that rule afterwards changes the column's
                # width with no other change to the page.
                appears = change == "appears"
                page = browser.new_page(viewport={"width": 1100, "height": 800 if appears else 4000}, locale="en-US")
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                page.add_style_tag(content="::-webkit-scrollbar { width: 12px; }")
                hold = page.add_style_tag(content=f"html {{ overflow-y: {'hidden' if appears else 'scroll'}; }}")
                page.evaluate(RENDER_JS, {"data": data, "compare": kind == "compare"})
                page.evaluate(FRAMES_JS, 2)
                drawn = page.evaluate("document.documentElement.clientWidth")
                hold.evaluate("el => el.remove()")
                page.evaluate(FRAMES_JS, 3)
                layout = page.evaluate(COLUMN_JS)
                assert layout["scrolls"] == appears and layout["scrollbar"] == (12 if appears else 0), layout
                assert drawn == 1100 - (0 if appears else 12), drawn
                _assert_charts_fit_the_column(layout)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


TOOLTIP_JS = """() => {
    const tip = document.querySelector('.tip-popup').getBoundingClientRect();
    return {scrolls: document.documentElement.scrollHeight > innerHeight,
            page: document.documentElement.clientWidth, right: tip.right};
}"""

RIGHTMOST_TIP_JS = """() => {
    const tips = Array.from(document.querySelectorAll('.has-tip'));
    const centre = el => { const b = el.getBoundingClientRect(); return b.left + b.width / 2; };
    return tips.indexOf(tips.reduce((a, b) => centre(b) > centre(a) ? b : a));
}"""


@pytest.mark.skipif(not _HAS_PLAYWRIGHT, reason="playwright not installed")
def test_a_tooltip_at_the_right_edge_ends_left_of_the_scrollbar(monkeypatch):
    from playwright.sync_api import sync_playwright
    from analyze_spectrum import gui
    monkeypatch.setattr(gui._updater, "status", lambda: {"supported": False, "launch_check": False})
    data = analyze_track(np.random.default_rng(7).normal(0, 0.05, 12000), label="Reference").to_dict()
    server = _app_server("analyze_spectrum.gui")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, ignore_default_args=["--hide-scrollbars"])
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 800}, locale="en-US")
                page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
                page.evaluate("window.analyzeUpdate.ready")
                # Without Playwright's --hide-scrollbars and with the scrollbar styled 12 px wide, the result's scrollbar
                # takes 12 px of the page (checked below).
                page.add_style_tag(content="::-webkit-scrollbar { width: 12px; }")
                page.evaluate("data => { clearResults(); renderSingle(data); }", data)
                page.evaluate(FRAMES_JS, 2)
                anchor = page.locator(".has-tip").nth(page.evaluate(RIGHTMOST_TIP_JS))
                anchor.scroll_into_view_if_needed()
                anchor.hover()
                page.wait_for_selector(".tip-popup")
                edges = page.evaluate(TOOLTIP_JS)
                assert edges["scrolls"] and edges["page"] == 1100 - 12, edges
                assert edges["right"] <= edges["page"], edges
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
