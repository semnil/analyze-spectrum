# analyze-spectrum

A tool that comprehensively analyzes the frequency spectrum of a YouTube video or a local audio file.
It combines level measurement, spectral shape evaluation, band balance analysis and A/B comparison.
Built on the same architecture as analyze-loudness (pywebview + a local HTTP server).

## Documentation languages

- **Override of the language rule in the global rules' `rules-documents.md`**: this file is written entirely in English, and the documents are maintained in both English and Japanese — English at `README.md` and `docs/<name>.md`, Japanese at `README.ja.md` and `docs/<name>.ja.md`

## Architecture overview

```mermaid
graph LR
    A["pywebview<br>(WebView2 / WebKit)"] -->|"HTTP<br>127.0.0.1:random"| B["Local HTTP server<br>(gui.py)"]
    B -->|"NDJSON stream"| C["Analysis pipeline"]
    C --> D["yt_dlp.YoutubeDL API / local file"]
    D --> E["ffmpeg f32le 48kHz,<br>then mono + all-channel arrays"]
    E --> F["scipy.signal.welch<br>(spectral analysis)"]
    F --> G["JSON response<br>{summary, spectrum, bands}"]
    G --> A
```

## Analysis

The steps of the pipeline and their formulas, the reference standards and the value and rationale of each parameter are in `docs/architecture.md`: sections "Analysis pipeline", "PCM conversion (mono downmix)", "Analysis parameters" and "Reference standards". Read them before changing a step, a metric or a constant in `src/analyze_spectrum/analysis.py` or `src/analyze_spectrum/pcm.py`.

- The mono PCM is mixed in `pcm.py` from the source's channels (stereo `0.5*L + 0.5*R`, 3 or more channels the mean), never by letting ffmpeg downmix with `-ac 1` (its coefficients add +3 dB to a correlated stereo signal)
- True Peak is measured on the PCM of all the source's channels, for each channel separately, and the highest one is the result (ITU-R BS.1770)

## Directory layout

The tree of the repository, with what each workflow, script, module and test file holds, is in `docs/architecture.md`, section "Directory layout". Read it before adding, moving or renaming a file, and change the tree in the same change.

## CLI usage

```
python3 -m venv .venv            # Windows: python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# Single file analysis
analyze-spectrum "https://www.youtube.com/watch?v=XXXXX"
analyze-spectrum ./recording.m4a

# A/B comparison
analyze-spectrum original.m4a eq_v1.m4a eq_v2.m4a

# Duration limit (middle extraction)
analyze-spectrum "https://..." --duration 2

# Estimated EQ: up to 3 peaking bands per transfer function (default 5)
analyze-spectrum original.m4a eq_v1.m4a --eq-bands 3
```

## GUI usage

### Launching during development

```
pip install -e ".[gui]"
analyze-spectrum-gui
```

### Build and distribution

```bash
# Windows
.venv/Scripts/python build.py              # download assets + PyInstaller bundle
.venv/Scripts/python build.py --installer  # + Inno Setup installer (.exe)

# macOS (requires create-dmg: brew install create-dmg)
.venv/bin/python build.py
.venv/bin/python build.py --installer      # + DMG
```

The flags are in the "Building a consumer" section of `vendor/py-analyze-common/README.md`.

> **Note**: run it with the python of this project's venv: `.venv/bin/python` (macOS) / `.venv/Scripts/python` (Windows).

## Dependencies

What the CLI and the GUI depend on, and how each dependency reaches the bundle, are in `docs/architecture.md`, section "Dependencies". Read it before adding, removing or re-pinning a dependency.

- `py-analyze-common` is the git submodule `vendor/py-analyze-common`. It is not listed in `pyproject.toml`; it is used through `sys.path` injection
- Dependabot moves yt-dlp and yt-dlp-ejs in one pull request (the `yt-dlp` group of `.github/dependabot.yml`); `tests/test_yt_dlp_ejs.py` fails when the version or scripts of the installed yt-dlp-ejs are not the ones the installed yt-dlp accepts
- ffmpeg, ffprobe and deno are bundled from `build_assets/bin/`

## Tests

```bash
pytest -q                                          # all tests
pytest -q --cov --cov-report=term-missing          # with line and branch coverage of src/analyze_spectrum, without __main__.py ([tool.coverage.run] in pyproject.toml)
pytest -q --js-coverage=coverage-js.lcov           # with the line coverage of frontend/*.js that the Playwright tests run, as LCOV (tests/js_coverage.py)
python -m playwright install --with-deps chromium  # first time only (used by test_frontend.py)
python build.py --ffmpeg-only && EXPECT_FFMPEG_DIR=build_assets/bin pytest -q tests/test_ffmpeg_binary.py  # with the bundled ffmpeg / ffprobe
```

The procedures this app shares with analyze-loudness (running the tests from a git worktree, test runs for each commit of a pull request, probing the real app on macOS) are in `vendor/py-analyze-common/docs/development.md`.

`codecov/project` is a required check of master; `codecov/patch` is not. Before changing `.github/workflows/ci.yaml`, read its comments: how the coverage reaches Codecov and what a failed upload does are there.

What each test file covers and how the following work are in `docs/architecture.md`, section "Tests": "Test layout", "JavaScript coverage" (what `--js-coverage` counts and when it fails a test), "Browser operation tests" (`tests/test_browser_operations.py`) and "ffmpeg / ffprobe binary test" (`tests/test_ffmpeg_binary.py`). Read them before adding a test file or changing those tests.

## GUI endpoints

The table of every endpoint (method, request, response and error status) and the Host and Content-Type checks of POST are in `docs/architecture.md`, section "GUI endpoints". Read it before adding or changing an endpoint, and change the table in the same change.

## Response format (GUI NDJSON)

The JSON of a single analysis result (`type: "result"`) and of a comparison result (`type: "compare_result"`) is in `docs/architecture.md`, section "Response format (GUI NDJSON)". Read it before adding, renaming or removing a field, together with "Schema versioning" below.

## Design decisions

These descriptions are in `docs/architecture.md`, in the section named here. Read the section before changing what it describes:

| Before changing | Section of `docs/architecture.md` |
|---|---|
| the accent color, or which CSS lives in py-analyze-common's `common.css` and which in `frontend/style.css` | "Accent color" |
| how yt-dlp is called or bundled | "yt-dlp is used through the Python API (no binary is bundled)" |
| how much audio is read into memory | "PCM conversion approach" |
| the comparison of tracks | "Comparison mode" |
| a chart, its text or its fonts | "Chart types" |
| the result cache, or what `/analyze`, `/compare`, `/save` and `/load` read from it and write to it | "Result cache" |
| what Load JSON does with the value waiting in the input field | "Keeping the pending source on Load JSON" |
| how Submit, Remove Track and moving a row decide the mode and the next run | "Frontend state management" |
| the theme switch | "Theme" |
| what the eye button hides | "Hidden titles" |
| the UI strings or the language switch | "i18n (languages)" |
| where the theme, language and titles mode are saved | "Saving the theme and language" |
| file drops | "WebView2 drag & drop" |
| what the `<head>` of `frontend/index.html` loads, `boot.js`, or the window's color while the page loads | "White-flash prevention" |
| how ffmpeg, ffprobe or deno is started | "Starting ffmpeg / ffprobe by absolute path" |

Rules from those sections:

- The `h1` rules in the narrow-screen `@media` queries stay in `frontend/style.css`: they have to come after the `h1` in `style.css`
- A new place that shows a title, a URL or a file path of a source draws it from `_shownData()` (page and saved image), writes it with `_setNamedStatus()` (status line; the server sends it as `name`, apart from `message`) or puts it in the field with `_fillUrlInput()`, so the eye button hides it
- No yt-dlp binary is bundled; `yt_dlp.YoutubeDL` is called directly as a Python library
- Elements whose text `main.js` writes according to the state (the theme button's `aria-label`, the submit button's text and `aria-label`) do not get `data-i18n*`
- WebView2's `AllowExternalDrop` is left at its default, true
- `gui.py` creates only one `SettingsStore` for the settings file (`_settings`) and passes it to both `Updater` and `UiSettings`
- The `<head>` of `frontend/index.html` loads `common/settings.js`, `common/i18n.js`, `i18n.js` and `common/boot.js`, in this order, before the CSS
- `gui.py` calls `show_window_color_until_paint()` right after `webview.create_window()`
- `extract_audio()` starts ffmpeg by the absolute path that py-analyze-common's `find_executable()` returns

### Accessibility and engine behavior

- Before a change made for accessibility reasons is proposed or made, measure whether it changes the appearance or an output file (a saved PNG and the like), and give the result with the proposal.
- The behavior of an engine is measured in that engine before it is written down, never inferred from a specification such as ARIA. What cannot be measured is written as not measured, with what would settle it.

### yt-dlp version pin

`pyproject.toml` has an exact pin `yt-dlp==<version>`. Who updates it, why it is pinned and how to look into a reported download failure are in the "yt-dlp version pin" section of `vendor/py-analyze-common/AGENTS.md`.

### macOS is Apple Silicon (arm64) only (v1.3.0+)

The reason is in the "Building a consumer (build)" section of `vendor/py-analyze-common/AGENTS.md`.

### Bundled ffmpeg pin

`build_assets/ffmpeg.json` holds the pin. How each OS bundles it, how it is updated and how the release build checks the distributed copies are in the "Bundled ffmpeg pin (ffmpeg_release)" section of `vendor/py-analyze-common/AGENTS.md`.

### Schema versioning

- The single source of truth is `SCHEMA_VERSION` (an integer) in `src/analyze_spectrum/__init__.py`. It is raised independently of `__version__` (the app version)
- Compatibility is judged by whether fields exist, not by the version number. The single source of truth for the list of fields needed for drawing is `missing_result_fields()` in `analysis.py`
- The table of versions, the fields of `meta` and what `/load` does with a result that lacks fields are in `docs/architecture.md`, section "Schema versioning". Read it before adding, renaming or removing a field of the result JSON

### Temp folders of a killed run

`gui.py` holds py-analyze-common's `InstanceLock` while it runs, and the CLI holds one while its work folder exists. When the GUI ends, `_cleanup_orphan_tempdirs()` removes the `spectrum_*` temp folders a killed run left behind, unless another instance runs (the "Temp folders a killed process left behind (tempdirs)" section of `vendor/py-analyze-common/AGENTS.md`).

### Window icon

Why `webview.start(icon=...)` gets the icon only on Windows, and what the AppUserModelID does, are in the "Window icon" section of `vendor/py-analyze-common/AGENTS.md`. `main()` sets `com.semnil.spectrum-analyzer` with `set_app_user_model_id()`.

### pywebview file_types constraint

Descriptions in pywebview's `file_types` use only letters, digits, underscores and spaces: `parse_file_type()` raises `ValueError` on anything else.

### Auto-update

How an update runs, what the user sees, what is verified, how each OS applies it and the signing key are in `vendor/py-analyze-common/docs/auto-update.md`.

What this app holds (`UPDATE_CONFIG`, `_exit_for_update()`, `_setUpdateLock()` and the location of the settings file) is in `docs/architecture.md`, section "Auto-update". Tests point the settings file at a temporary folder with `_isolated_settings` in `tests/conftest.py`.

## Release procedure

The steps are in the "Releasing a consumer" section of `vendor/py-analyze-common/AGENTS.md`. In this app `__version__` is in `src/analyze_spectrum/__init__.py`, the Windows installer is `SpectrumAnalyzer-X.Y.Z-setup.exe` and the macOS DMG is `Spectrum-Analyzer.dmg`.

### Pinned release dependencies

What the release jobs install, the commands that regenerate `requirements/*.txt` and what fails when they are not regenerated are in the section of the same name in `vendor/py-analyze-common/AGENTS.md`.

### Automatic patch release

What `.github/workflows/ffmpeg-watch.yml` does daily, and its prerequisite, are in the section of the same name in `vendor/py-analyze-common/AGENTS.md`.

## Versioning

The single source of truth is `__version__` in `src/analyze_spectrum/__init__.py`. All other files read it from here dynamically:

| File | How it is read |
|----------|----------|
| `pyproject.toml` | `[tool.setuptools.dynamic]` `attr` (AST extraction, no import) |
| `analyze-spectrum.spec` | regex read in `_read_version()` |
| `installer.iss` | injected with `/DMyAppVersion=` by `_build_inno()` of py-analyze-common's `analyze_common/build.py` (run by `build.py`) |

On a version bump, change only `__version__` in `__init__.py`.

## Known constraints

- The GUI's comparison is limited to 6 tracks (chart readability); the CLI has no limit
- Real-time input (microphone) is out of scope
