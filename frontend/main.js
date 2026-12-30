let activeUPlots = [];
// [{canvas, title}] per chart, in page order.  A canvas chart's entry also has
// draw(), which draws it again, and width, the canvas's width when it was last
// drawn (see _addCanvasChart()).
let chartCanvasRefs = [];
let compareSources = [];
let lastData = null;
let isBusy = false;
let _busyCancelable = true;
let activeAbort = null;
let lastSource = null;
let lastDuration = null;
// Sources reflected by the currently rendered lastData (single = [src],
// compare = [...track sources]).  Compared against compareSources to detect
// when track edits or loads make the visible chart inconsistent.
let _displayedSources = [];

// Color-blind friendly hues (blue / orange / purple / cyan) first so the
// first four tracks remain distinguishable for deuteranopia / protanopia
// viewers; red / green come last.
const TRACK_COLORS = [
  "#1976D2", "#F57C00", "#7B1FA2", "#00838F", "#D32F2F", "#388E3C"
];

// Dark mode colors (brighter for dark backgrounds), same ordering rationale.
const TRACK_COLORS_DARK = [
  "#64b5f6", "#ffa726", "#ce93d8", "#4dd0e1", "#ef5350", "#66bb6a"
];

// Theme management: "light" | "dark" | "auto" (follows system)
// _themeMode stores the user's preference, _appliedTheme is what's active
var _themeMode = "auto";

function isDark() {
  return document.documentElement.getAttribute("data-theme") === "dark";
}

function getThemeColors() {
  var dark = isDark();
  return {
    text: dark ? "#e0e0e0" : "#333",
    textSecondary: dark ? "#aaa" : "#666",
    textMuted: dark ? "#a0a0b0" : "#666",
    grid: dark ? "#2a2a4a" : "#eee",
    gridStrong: dark ? "#333355" : "#ddd",
    zero: dark ? "#666" : "#999",
    bg: dark ? "#16213e" : "#fff",
    trackColors: dark ? TRACK_COLORS_DARK : TRACK_COLORS,
  };
}

function _applyTheme() {
  _applyThemeMode(_themeMode);
}

// The result as the page and the saved image show it: the data itself or, while titles are hidden, a copy in which
// "Track n" stands for each title and no source is named.
function _shownData(data) {
  if (!_titlesHidden()) return data;
  if (!data.tracks) return { ...data, label: "", meta: { ...data.meta, source: undefined } };
  const names = data.tracks.map((_, i) => _hiddenTrackName(i + 1));
  return {
    ...data,
    tracks: data.tracks.map((t, i) => ({ ...t, label: names[i] })),
    transfer_functions: (data.transfer_functions || []).map(tf => ({ ...tf, label: names[tf.track_index] + " \u2212 " + names[0] })),
  };
}

function setThemeMode(mode) {
  _themeMode = mode;
  var wasDark = isDark();
  _applyTheme();
  updateCompareUI();
  if (isDark() !== wasDark) _reRenderCharts();
  _saveSetting("theme", mode);
}

// Keeps the theme, the language or the titles mode in the app's settings file.
// When the save fails, the choice stays in effect until the app quits and the
// cause is shown.
function _saveSetting(name, value) {
  window.analyzeSettings.save(name, value).catch(function (err) {
    showError(window.i18n.t("err.setting_save_failed") + err.message);
  });
}

function _reRenderCharts() {
  if (lastData) {
    var data = lastData;
    _redrawKeepingFocus(resultsEl, function () {
      clearResults();
      if (data.tracks) {
        renderCompare(data);
      } else {
        renderSingle(data);
      }
    });
  }
}

// Resize uPlot + Canvas charts on window resize.  uPlot needs an explicit
// setSize; Canvas charts (octave / lowend / midhigh / transfer) render once
// at a fixed width so we re-run the full renderer against lastData.
window.addEventListener("resize", function() {
  _afterResize(function() {
    activeUPlots.forEach(function(u) {
      var wrap = u.root.parentElement;
      if (wrap) u.setSize({width: wrap.clientWidth, height: u.height});
    });
    if (lastData) _reRenderCharts();
  });
});

// A chart takes its width when it is drawn.  The page's vertical scrollbar can
// appear or go afterwards (the rest of the result, or a later change, makes the
// page taller or shorter), which narrows or widens the result column without a
// `resize` event.  This gives each uPlot chart its wrapper's width again and
// draws again each canvas chart whose canvas changed width.
function _fitCharts() {
  activeUPlots.forEach(function(u) {
    var wrap = u.root.parentElement;
    if (wrap && wrap.clientWidth !== u.width) u.setSize({width: wrap.clientWidth, height: u.height});
  });
  chartCanvasRefs.forEach(function(ref) {
    if (ref.draw && ref.canvas.clientWidth !== ref.width) ref.draw();
  });
}

// Init theme
(function() {
  var saved = (window.analyzeSettings || {}).theme;
  _themeMode = (saved === "light" || saved === "dark") ? saved : "auto";
  _applyTheme();
})();

// Cycle: light -> dark -> auto -> light
function _attachThemeToggle() {
  var btn = document.getElementById("theme-toggle");
  if (!btn) return;
  btn.addEventListener("click", function() {
    var next = { light: "dark", dark: "auto", auto: "light" };
    setThemeMode(next[_themeMode]);
  });
  _applyTheme();
}
if (document.getElementById("theme-toggle")) {
  _attachThemeToggle();
} else {
  document.addEventListener("DOMContentLoaded", _attachThemeToggle);
}

// Language toggle (EN <-> JA)
function _applyLangButton() {
  var btn = document.getElementById("lang-toggle");
  if (!btn) return;
  var cur = window.i18n.lang();
  btn.textContent = window.i18n.t("lang.label." + cur);
  btn.title = window.i18n.t("lang.title." + cur);
}
function _attachLangToggle() {
  var btn = document.getElementById("lang-toggle");
  if (!btn) return;
  btn.addEventListener("click", function () {
    var next = window.i18n.lang() === "ja" ? "en" : "ja";
    window.i18n.setLang(next);
    _saveSetting("lang", next);
  });
  _applyLangButton();
}
if (document.getElementById("lang-toggle")) {
  _attachLangToggle();
} else {
  document.addEventListener("DOMContentLoaded", _attachLangToggle);
}
_applyDropText();

_addTitlesToggle(function (mode) {
  updateCompareUI();
  _reRenderCharts();
  _saveSetting("titles", mode);
});

window.i18n.onChange(function () {
  _applyLangButton();
  _applyTitlesMode();
  _applyTheme();
  _applyDropText();
  if (submitBtn) _applySubmitButton();
  updateCompareUI();
  // Re-emit the active error so "Error: " prefix and Copy button follow
  // the new language without waiting for the next failure.
  if (_lastErrorMessage != null) showError(_lastErrorMessage);
  _reRenderCharts();
});

// Follow system changes when in auto mode
if (window.matchMedia) {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function() {
    if (_themeMode === "auto") {
      var wasDark = isDark();
      _applyTheme();
      updateCompareUI();
      if (isDark() !== wasDark) _reRenderCharts();
    }
  });
}

const form = document.getElementById("analyze-form");
const urlInput = document.getElementById("url-input");
const browseBtn = document.getElementById("browse-btn");
const submitBtn = document.getElementById("submit-btn");
const addBtn = document.getElementById("add-btn");
const loadBtn = document.getElementById("load-btn");
const trackList = document.getElementById("track-list");
const compareBar = document.getElementById("compare-bar");
const clearBtn = document.getElementById("clear-btn");
const statusEl = document.getElementById("status");
const resultsEl = document.getElementById("results");

// Runs _fitCharts() in the frame after the result column changes size.  The fit
// waits for that frame: a size changed inside the observer's callback is
// reported as a ResizeObserver loop.
var _fitFrame = 0;
new ResizeObserver(function() {
  if (!_fitFrame) _fitFrame = requestAnimationFrame(function() {
    _fitFrame = 0;
    _fitCharts();
  });
}).observe(resultsEl);

// Context menu for text input (right-click paste/cut/copy/select all)
(function() {
  var menu = null;
  function closeMenu() { if (menu) { menu.remove(); menu = null; } }
  document.addEventListener("click", closeMenu);
  document.addEventListener("contextmenu", (e) => {
    closeMenu();
    var el = e.target;
    if (el.tagName !== "INPUT" || el.type !== "text") return;
    e.preventDefault();
    menu = document.createElement("div");
    menu.className = "ctx-menu";
    menu.setAttribute("role", "menu");
    var start = el.selectionStart;
    var end = el.selectionEnd;
    var hasSelection = start !== end;
    var hasClipboard = !!navigator.clipboard;
    var items = [
      { label: window.i18n.t("ctx.cut"), fn: () => {
          if (start === end) return;
          var sel = el.value.slice(start, end);
          navigator.clipboard.writeText(sel);
          el.setRangeText("", start, end, "end");
        }, disabled: !hasSelection || !hasClipboard },
      { label: window.i18n.t("ctx.copy"), fn: () => {
          navigator.clipboard.writeText(el.value.slice(start, end));
        }, disabled: !hasSelection || !hasClipboard },
      { label: window.i18n.t("ctx.paste"), fn: () => {
          navigator.clipboard.readText().then((t) => {
            el.setRangeText(t, start, end, "end");
          }).catch((e) => { console.warn("Clipboard read failed:", e); });
        }, disabled: !hasClipboard },
      { label: window.i18n.t("ctx.select_all"), fn: () => { el.select(); } },
    ];
    items.forEach((it, i) => {
      var btn = document.createElement("button");
      btn.textContent = it.label;
      btn.setAttribute("role", "menuitem");
      btn.dataset.idx = String(i);
      if (it.disabled) btn.disabled = true;
      btn.addEventListener("mousedown", (ev) => { ev.preventDefault(); el.focus(); it.fn(); closeMenu(); });
      menu.appendChild(btn);
    });
    menu.addEventListener("keydown", (ev) => {
      var btns = Array.from(menu.querySelectorAll("button:not(:disabled)"));
      var idx = btns.indexOf(document.activeElement);
      if (ev.key === "ArrowDown") { ev.preventDefault(); btns[(idx + 1) % btns.length].focus(); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); btns[(idx - 1 + btns.length) % btns.length].focus(); }
      else if (ev.key === "Escape") { closeMenu(); el.focus(); }
      else if (ev.key === "Enter") { ev.preventDefault(); if (idx >= 0) { el.focus(); items[parseInt(btns[idx].dataset.idx)].fn(); closeMenu(); } }
    });
    menu.style.left = e.clientX + "px";
    menu.style.top = e.clientY + "px";
    document.body.appendChild(menu);
    var rect = menu.getBoundingClientRect();
    // The page's width and height without its scrollbars.
    var pageWidth = document.documentElement.clientWidth;
    var pageHeight = document.documentElement.clientHeight;
    if (rect.right > pageWidth) menu.style.left = (pageWidth - rect.width - 4) + "px";
    if (rect.bottom > pageHeight) menu.style.top = (pageHeight - rect.height - 4) + "px";
    var firstEnabled = menu.querySelector("button:not(:disabled)");
    if (firstEnabled) firstEnabled.focus();
  });
})();

// Custom confirm modal — replaces window.confirm so we can show richer content.
// Falls back to window.confirm when tests stub it (detected via string contains).
function _confirmModal(message, detail) {
  // Test shim: when tests override window.confirm, reuse it for determinism.
  if (window.confirm !== _origConfirm) {
    return Promise.resolve(window.confirm(message + (detail ? "\n\n" + window.i18n.t("modal.source_label") + detail : "")));
  }
  return new Promise((resolve) => {
    var backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    var box = document.createElement("div");
    box.className = "modal-box";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    var msg = document.createElement("p");
    msg.className = "modal-message";
    msg.textContent = message;
    box.appendChild(msg);
    if (detail) {
      var d = document.createElement("p");
      d.className = "modal-detail";
      d.textContent = window.i18n.t("modal.source_label") + detail;
      box.appendChild(d);
    }
    var btns = document.createElement("div");
    btns.className = "modal-buttons";
    var cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = window.i18n.t("modal.cancel");
    cancel.className = "modal-cancel";
    var ok = document.createElement("button");
    ok.type = "button";
    ok.textContent = window.i18n.t("modal.ok");
    ok.className = "modal-ok";
    btns.appendChild(cancel);
    btns.appendChild(ok);
    box.appendChild(btns);
    backdrop.appendChild(box);
    document.body.appendChild(backdrop);
    function close(v) { document.removeEventListener("keydown", trap); backdrop.remove(); resolve(v); }
    cancel.addEventListener("click", () => close(false));
    ok.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) close(false);
    });
    var focusable = [cancel, ok];
    function trap(e) {
      if (e.key === "Escape") {
        close(false);
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        var idx = focusable.indexOf(document.activeElement);
        if (e.shiftKey) idx = (idx <= 0) ? focusable.length - 1 : idx - 1;
        else idx = (idx + 1) % focusable.length;
        focusable[idx].focus();
      }
    }
    document.addEventListener("keydown", trap);
    ok.focus();
  });
}
var _origConfirm = window.confirm;

function clearResults() {
  activeUPlots.forEach(u => u.destroy());
  activeUPlots = [];
  chartCanvasRefs = [];
  resultsEl.className = "";
  resultsEl.innerHTML = "";
  lastData = null;
  _displayedSources = [];
}

function _setDisplayedSources(arr) {
  _displayedSources = (arr || []).filter(function(s) { return !!s; });
}

// If the rendered chart no longer reflects compareSources, drop it so the
// user is not misled by a stale chart attached to an edited track list.
function _maybeInvalidateResults() {
  if (!lastData) return;
  if (lastData.tracks) {
    if (_displayedSources.length !== compareSources.length) {
      clearResults();
      return;
    }
    for (var i = 0; i < compareSources.length; i++) {
      if (_displayedSources[i] !== compareSources[i]) {
        clearResults();
        return;
      }
    }
  } else {
    // single render: any track edits move the user toward compare prep,
    // making the single chart no longer the relevant view.
    if (compareSources.length > 0) clearResults();
  }
}

function safeName(label) {
  // The cut leaves no half of a character that is two UTF-16 code units, such as an emoji.
  return (label || "untitled").replace(/[\x00-\x1f\\/:*?"<>|]/g, "_").slice(0, 80).replace(/[\uD800-\uDBFF]$/, "");
}

// The part of a saved file's name that tells results apart.
function _fileLabel(data, label) {
  return _titlesHidden() ? _hiddenFileName(data.meta && data.meta.analyzed_at) : safeName(label);
}

function _tryAddTrack(src) {
  if (src && compareSources.indexOf(src) === -1 && compareSources.length < MAX_TRACKS) {
    compareSources.push(src);
    return true;
  }
  return false;
}

function _effectiveTrackCount() {
  var n = compareSources.length;
  var pending = urlInput.value.trim();
  if (pending && compareSources.indexOf(pending) === -1) n++;
  return n;
}

function _submitLabel() {
  return _effectiveTrackCount() >= 2 ? window.i18n.t("btn.compare") : window.i18n.t("btn.analyze");
}

// The submit button's text and accessible name for the current state.  main.js
// is their only writer: the button carries no data-i18n attribute, so the
// language switch does not reset them.
function _applySubmitButton() {
  if (isBusy && _busyCancelable) {
    submitBtn.textContent = window.i18n.t("btn.cancel");
    submitBtn.setAttribute("aria-label", window.i18n.t("btn.cancel.aria"));
  } else if (isBusy) {
    submitBtn.textContent = window.i18n.t("btn.loading");
    submitBtn.removeAttribute("aria-label");
  } else {
    submitBtn.textContent = _submitLabel();
    submitBtn.removeAttribute("aria-label");
  }
}

function setBusy(busy, cancelable = true) {
  isBusy = busy;
  _busyCancelable = cancelable;
  browseBtn.disabled = busy;
  loadBtn.disabled = busy;
  addBtn.disabled = busy;
  clearBtn.disabled = busy;
  _applySubmitButton();
  if (busy) {
    if (cancelable) {
      submitBtn.classList.add("cancelling");
      submitBtn.disabled = false;
    } else {
      submitBtn.classList.remove("cancelling");
      submitBtn.disabled = true;
    }
    statusEl.classList.add("loading");
    statusEl.setAttribute("aria-busy", "true");
  } else {
    submitBtn.classList.remove("cancelling");
    submitBtn.disabled = false;
    statusEl.classList.remove("loading");
    statusEl.removeAttribute("aria-busy");
    activeAbort = null;
  }
  // Update track remove / reorder buttons (disabled during processing)
  trackList.querySelectorAll(".track-btn:not(.placeholder)").forEach((btn) => {
    btn.disabled = busy;
  });
}
_applySubmitButton();

_applyButtonIcons();

function _reserveButtonWidths() {
  _reserveButtonWidth(submitBtn, ["btn.analyze", "btn.compare", "btn.cancel", "btn.loading"]);
  _reserveButtonWidth(browseBtn, ["btn.browse"], "span");
  _reserveButtonWidth(addBtn, ["btn.add"]);
  _reserveButtonWidth(loadBtn, ["btn.load_json"], "span");
  // The compare bar starts hidden; reveal it only long enough to measure.
  const prevDisplay = compareBar.style.display;
  compareBar.style.display = "flex";
  _reserveButtonWidth(clearBtn, ["btn.clear"]);
  compareBar.style.display = prevDisplay;
}
_reserveButtonWidths();

// Widths reserved for the result-area buttons, which are created on each render.
// The copy button also cycles its label (copy / copied / failed) in place.
const _copyBtnWidth = _classButtonWidth("copy-btn", ["btn.copy", "btn.copied", "btn.copy_failed"]);
const _saveBtnWidths = {
  "btn.save_json": _classButtonWidth("save-btn", ["btn.save_json"]),
  "btn.save_image": _classButtonWidth("save-btn", ["btn.save_image"]),
};


function _swapTracks(i, j) {
  if (j < 0 || j >= compareSources.length) return;

  // FLIP animation: record initial positions before DOM update
  var prevItems = trackList.querySelectorAll(".track-item");
  var prevRectI = prevItems[i] ? prevItems[i].getBoundingClientRect() : null;
  var prevRectJ = prevItems[j] ? prevItems[j].getBoundingClientRect() : null;

  var tmp = compareSources[i];
  compareSources[i] = compareSources[j];
  compareSources[j] = tmp;
  updateCompareUI({ from: i, to: j });
  // The first track is the reference of the transfer functions, so a comparison on screen runs again in the new order.
  if (lastData && lastData.tracks) {
    _runAnalysis(true, null, true);
  } else {
    _maybeInvalidateResults();
  }

  var nextItems = trackList.querySelectorAll(".track-item");
  _flipTrackRow(nextItems[j], prevRectI);
  _flipTrackRow(nextItems[i], prevRectJ);
}

function _flipTrackRow(el, prevRect) {
  if (!el || !prevRect) return;
  var nextRect = el.getBoundingClientRect();
  var dy = prevRect.top - nextRect.top;
  if (!dy) return;
  el.style.transition = "none";
  el.style.transform = "translateY(" + dy + "px)";
  el.getBoundingClientRect();
  el.style.transition = "transform 220ms ease";
  el.style.transform = "";
  el.addEventListener("transitionend", function cleanup(ev) {
    if (ev.propertyName !== "transform") return;
    el.style.transition = "";
    el.style.transform = "";
    el.removeEventListener("transitionend", cleanup);
  });
}

// "url" for a source that is_url in analyze_common/download.py takes as a URL,
// "file" for any other source.
function _sourceKind(source) {
  return /^https?:\/\//.test(source) ? "url" : "file";
}

// move: {from, to} after a move swapped the tracks of those rows.
function updateCompareUI(move) {
  const colors = getThemeColors().trackColors;
  const rows = [];
  for (let i = 0; i < compareSources.length; i++) {
    rows.push(_createTrackRow({
      index: i, count: compareSources.length, color: colors[i % colors.length],
      kind: _sourceKind(compareSources[i]), label: compareSources[i], busy: isBusy || _updateLocked,
    }, {
      up: () => _swapTracks(i, i - 1),
      down: () => _swapTracks(i, i + 1),
      remove: () => {
        compareSources.splice(i, 1);
        updateCompareUI();
        _maybeInvalidateResults();
      },
    }));
  }
  _replaceTrackRows(trackList, rows, move);
  compareBar.style.display = compareSources.length > 0 ? "flex" : "none";
  if (!isBusy) submitBtn.textContent = _submitLabel();
}

urlInput.addEventListener("input", () => {
  if (isBusy) return;
  var label = _submitLabel();
  if (submitBtn.textContent !== label) submitBtn.textContent = label;
});

function cancelActive() {
  if (activeAbort) {
    activeAbort.abort();
    activeAbort = null;
  }
}

function _setStatusNormal() {
  // Keep the .loading modifier so the spinner persists across status updates.
  statusEl.classList.remove("error");
  statusEl.setAttribute("role", "status");
  statusEl.setAttribute("aria-live", "polite");
  _lastErrorMessage = null;
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (_updateLocked) return;
  if (isBusy) { cancelActive(); return; }

  // Unify sources: compareSources + pending urlInput value
  var pending = urlInput.value.trim();
  if (_tryAddTrack(pending)) {
    urlInput.value = "";
    updateCompareUI();
  } else if (pending && compareSources.length >= MAX_TRACKS) {
    showError(window.i18n.t("err.max_tracks", { max: MAX_TRACKS }));
    return;
  }

  // Determine mode from effective source count
  var isCompare = compareSources.length >= 2;
  var singleSource = null;
  if (!isCompare) {
    singleSource = compareSources.length === 1 ? compareSources[0] : pending;
    if (!singleSource) return;
  }

  await _runAnalysis(isCompare, singleSource);
});

// moved: a comparison on screen runs again after a move of its tracks. Its results stay until the new ones replace them
// or the run ends without them. The focus goes back to where it was unless it went elsewhere during the run, and the
// scroll position stays through the replacement.
async function _runAnalysis(isCompare, singleSource, moved = false) {
  statusEl.textContent = isCompare ? window.i18n.t("status.starting_comparison") : window.i18n.t("status.starting");
  _setStatusNormal();
  const focused = document.activeElement;
  setBusy(true);
  if (!moved) clearResults();

  activeAbort = new AbortController();
  try {
    var endpoint = isCompare ? "/compare" : "/analyze";
    var body = isCompare
      ? { sources: compareSources }
      : { url: singleSource };
    var resultType = isCompare ? "compare_result" : "result";

    const resp = await fetch(window.location.origin + endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: activeAbort.signal,
    });

    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.error || `HTTP ${resp.status}`);
    }

    const data = await readNdjsonStream(resp, resultType, activeAbort.signal);
    statusEl.textContent = "";
    const scrollY = window.scrollY;
    if (moved) clearResults();
    if (isCompare) {
      lastDuration = body.duration || null;
      lastSource = null;
      renderCompare(data);
    } else {
      lastSource = body.url;
      lastDuration = body.duration || null;
      renderSingle(data);
    }
    if (moved) {
      window.scrollTo(0, scrollY);
    } else {
      resultsEl.focus({ preventScroll: true });
    }
  } catch (err) {
    if (moved) clearResults();
    if (err.name === "AbortError") {
      statusEl.textContent = window.i18n.t("status.cancelled");
      _setStatusNormal();
    } else {
      showError(err.message);
    }
  } finally {
    setBusy(false);
    if (moved && (document.activeElement === focused || document.activeElement === document.body)) {
      focused.focus({ preventScroll: true });
    }
  }
}

// Browse local audio file
browseBtn.addEventListener("click", async () => {
  if (isBusy) return;
  try {
    const resp = await fetch(window.location.origin + "/browse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      showError(err.error || `HTTP ${resp.status}`);
      return;
    }
    const result = await resp.json();
    if (result.selected) {
      _fillUrlInput(result.path);
      urlInput.focus();
    }
  } catch (err) {
    showError(err.message);
  }
});

addBtn.addEventListener("click", () => {
  const url = urlInput.value.trim();
  if (!url) return;
  if (compareSources.length >= MAX_TRACKS) {
    showError(window.i18n.t("err.max_tracks", { max: MAX_TRACKS }));
    return;
  }
  if (compareSources.indexOf(url) !== -1) {
    showError(window.i18n.t("err.duplicate_track"));
    return;
  }
  compareSources.push(url);
  urlInput.value = "";
  urlInput.focus();
  updateCompareUI();
  _maybeInvalidateResults();
});

// Clear all tracks
clearBtn.addEventListener("click", () => {
  compareSources.length = 0;
  updateCompareUI();
  clearResults();
  statusEl.textContent = "";
  _setStatusNormal();
});

// Load JSON
loadBtn.addEventListener("click", async () => {
  if (isBusy) return;
  setBusy(true, false);
  statusEl.textContent = window.i18n.t("status.opening_file");
  _setStatusNormal();

  var loadAbort = new AbortController();
  var loadTimer = setTimeout(function () { loadAbort.abort(); }, 120000);
  try {
    const resp = await fetch(window.location.origin + "/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal: loadAbort.signal,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      showError(err.error || `HTTP ${resp.status}`);
      return;
    }
    const result = await resp.json();

    if (result.error) {
      showError(result.error);
      return;
    }
    if (!result.loaded) {
      statusEl.textContent = "";
      return;
    }

    // Loaded sources are routed through one of three paths so the resulting
    // UI state is predictable regardless of pre-existing tracks:
    //   1. solo render: only when the user starts from a clean slate
    //      (no tracks, no pending input).  Renders the single chart and
    //      mirrors the source into urlInput so a re-analyze is one click away.
    //   2. queue add: every other case.  Pending input + each loaded source
    //      are appended to compareSources; the chart area is left untouched
    //      except via _maybeInvalidateResults when the visible chart no
    //      longer matches the queue.
    //   3. as-is render: outdated schema, declined re-analysis.  Best-effort
    //      display of legacy data without touching compareSources / urlInput.

    if (result.schema_outdated) {
      var src = result.source || "";
      if (!result.source_available) {
        showError(window.i18n.t("err.outdated_no_source") + src);
        return;
      }
      var accepted = await _confirmModal(
        window.i18n.t("modal.outdated_prompt"),
        _titlesHidden() ? "" : src
      );
      if (accepted) {
        // Outdated data is not cached server-side — queue the source so the
        // user can re-analyze fresh via Analyze/Compare.
        _loadAddToQueue([src]);
      } else {
        // Best-effort display of legacy fields. compareSources / urlInput
        // are left intact; the user remains in whatever state they were in.
        clearResults();
        lastSource = null;
        lastDuration = null;
        statusEl.textContent = "";
        renderSingle(result.data);
        resultsEl.focus({ preventScroll: true });
      }
      return;
    }

    if (result.type === "multi") {
      var loadedSources = [];
      for (var i = 0; i < result.items.length; i++) {
        var item = result.items[i];
        var s = item.meta && item.meta.source;
        if (s) loadedSources.push(s);
      }
      _loadAddToQueue(loadedSources);
      return;
    }

    // single, latest schema
    var src = result.data.meta && result.data.meta.source;
    var initiallyEmpty = compareSources.length === 0 && !urlInput.value.trim();
    if (initiallyEmpty) {
      clearResults();
      if (src) _fillUrlInput(src);
      lastSource = null;
      lastDuration = null;
      statusEl.textContent = "";
      renderSingle(result.data);
      resultsEl.focus({ preventScroll: true });
    } else {
      _loadAddToQueue(src ? [src] : []);
    }
  } catch (err) {
    if (err.name === "AbortError") {
      showError(window.i18n.t("err.dialog_timeout"));
    } else {
      showError(err.message);
    }
  } finally {
    clearTimeout(loadTimer);
    setBusy(false);
  }
});

// Append loaded sources (plus any pending urlInput value) to compareSources.
// Reports total queued, how many were already queued and how many did not fit.
function _loadAddToQueue(loadedSources) {
  var pending = urlInput.value.trim();
  if (pending) _tryAddTrack(pending);
  urlInput.value = "";
  var duplicates = 0;
  var over = 0;
  for (var i = 0; i < loadedSources.length; i++) {
    if (compareSources.indexOf(loadedSources[i]) !== -1) duplicates++;
    else if (!_tryAddTrack(loadedSources[i])) over++;
  }
  updateCompareUI();
  _maybeInvalidateResults();
  if (compareSources.length >= 2) {
    var msg = compareSources.length + window.i18n.t("status.tracks_ready");
    if (duplicates > 0 && over > 0) {
      msg += window.i18n.t("status.skipped_duplicate_and_max", { duplicates: duplicates, over: over, max: MAX_TRACKS });
    } else if (duplicates > 0) {
      msg += window.i18n.t("status.skipped_duplicate", { count: duplicates });
    } else if (over > 0) {
      msg += window.i18n.t("status.skipped_max", { count: over, max: MAX_TRACKS });
    }
    statusEl.textContent = msg;
  } else {
    statusEl.textContent = "";
  }
  _setStatusNormal();
}

async function readNdjsonStream(resp, resultType, signal) {
  resultType = resultType || "result";
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;

  if (signal) {
    // Cancelling a stream the abort has already errored rejects; the abort is
    // reported by the read below.
    signal.addEventListener("abort", () => reader.cancel().catch(() => {}), { once: true });
  }

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const lines = buffer.split("\n");
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.trim()) continue;
        var event;
        try { event = JSON.parse(line); } catch (_) { continue; }

        if (event.type === "progress" && event.name) {
          _setNamedStatus(statusEl, event.message, event.name);
        } else if (event.type === "progress") {
          statusEl.textContent = event.message;
        } else if (event.type === resultType) {
          result = event.data;
        } else if (event.type === "error") {
          throw new Error(event.error);
        }
      }
    }
  } catch (err) {
    if (err.name === "AbortError" || (signal && signal.aborted)) {
      throw new DOMException("Aborted", "AbortError");
    }
    throw err;
  }

  // Stream closed cleanly but no result event was emitted — typically a
  // TCP reset or the server dropped the connection before flushing the
  // final line.  Surface this as "Connection interrupted" rather than the
  // older generic "No result" message which misled users into thinking the
  // analysis simply returned nothing.
  // A cancel can also end the read as done; the abort is still reported as one.
  if (signal && signal.aborted) throw new DOMException("Aborted", "AbortError");
  if (!result) throw new Error(window.i18n.t("err.stream_interrupted"));
  return result;
}

function _addCanvasChart(title, height, renderFn, renderArg) {
  const div = document.createElement("div");
  div.className = "chart-row";
  _chartTitle(div, title);
  const canvas = document.createElement("canvas");
  canvas.style.height = height;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", title);
  div.appendChild(canvas);
  resultsEl.appendChild(div);
  const ref = {
    canvas: canvas, title: title, width: 0, draw: function() {
      renderFn(canvas, renderArg);
      ref.width = canvas.clientWidth;
    },
  };
  ref.draw();
  chartCanvasRefs.push(ref);
}

function _addSpectrumChart(title, tracks) {
  const div = document.createElement("div");
  div.className = "chart-row";
  _chartTitle(div, title);
  resultsEl.appendChild(div);
  const uplot = renderSpectrum(div, tracks);
  activeUPlots.push(uplot);
  if (uplot.ctx) {
    uplot.ctx.canvas.setAttribute("role", "img");
    uplot.ctx.canvas.setAttribute("aria-label", title);
    chartCanvasRefs.push({canvas: uplot.ctx.canvas, title: title});
  }
}

function renderSingle(data) {
  lastData = data;
  resultsEl.className = "visible";
  chartCanvasRefs = [];

  const shown = _shownData(data);
  const titleRow = _createTitleRow(shown.label || window.i18n.t("result.analysis"));
  appendSaveButtons(titleRow, data);
  resultsEl.appendChild(titleRow);

  renderMeta(shown.meta);
  renderSingleSummary(shown);

  _addSpectrumChart("PSD Spectrum", [shown]);
  _addCanvasChart("1/3 Octave Band Analysis", "300px", renderOctave, [shown]);
  _addCanvasChart("Low-End Detail", "280px", renderLowEnd, [shown]);
  _addCanvasChart("Mid-High Detail", "280px", renderMidHigh, [shown]);

  _setDisplayedSources([data.meta && data.meta.source]);
  _fitCharts();
}

function renderCompare(data) {
  lastData = data;
  resultsEl.className = "visible";
  chartCanvasRefs = [];

  const titleRow = _createTitleRow(window.i18n.t("result.comparison"));

  // Save Image only (no JSON save for compare mode)
  const saveImgBtn = document.createElement("button");
  saveImgBtn.className = "save-btn";
  saveImgBtn.textContent = window.i18n.t("btn.save_image");
  saveImgBtn.style.minWidth = _saveBtnWidths["btn.save_image"] + "px";
  saveImgBtn.disabled = _updateLocked;
  saveImgBtn.addEventListener("click", () => saveImage(data));
  titleRow.appendChild(saveImgBtn);

  resultsEl.appendChild(titleRow);

  const shown = _shownData(data);
  renderMeta(shown.meta);
  renderCompareSummary(shown.tracks);
  renderLegend(shown.tracks);

  _addSpectrumChart("PSD Spectrum", shown.tracks);
  _addCanvasChart("1/3 Octave Band Analysis", "300px", renderOctave, shown.tracks);

  if (shown.transfer_functions && shown.transfer_functions.length > 0) {
    _addCanvasChart("Transfer Function", "280px", renderTransfer, shown.transfer_functions);
    renderEqTables(shown.transfer_functions);
  }

  _addCanvasChart("Low-End Detail", "280px", renderLowEnd, shown.tracks);
  _addCanvasChart("Mid-High Detail", "280px", renderMidHigh, shown.tracks);

  _setDisplayedSources(data.tracks.map(function(t) {
    return t.meta && t.meta.source;
  }));
  _fitCharts();
}

function renderMeta(meta) {
  if (!meta) return;
  const el = document.createElement("div");
  el.className = "meta-info";
  const parts = [];
  if (meta.analyzed_at) {
    const d = new Date(meta.analyzed_at);
    parts.push(d.toLocaleString());
  }
  if (meta.source) parts.push(meta.source);
  if (meta.sources) parts.push(meta.sources.length + " " + window.i18n.t("meta.tracks"));
  el.textContent = parts.join(" | ");
  resultsEl.appendChild(el);
}

var _TIP_KEYS = {
  "Duration": "tip.duration",
  "RMS": "tip.rms",
  "True Peak": "tip.true_peak",
  "Crest": "tip.crest",
  "Low/Intel Ratio": "tip.low_intel",
  "Low/Intel": "tip.low_intel",
  "Spectral Centroid": "tip.centroid",
  "Centroid": "tip.centroid",
  "HPF -3dB": "tip.hpf",
  "Tilt": "tip.tilt",
  "Pres/Mid": "tip.pres_mid",
  "Bright": "tip.bright",
  "HF Rolloff": "tip.hf_rolloff",
  "Sub (20-80)": "tip.sub",
  "Low (80-200)": "tip.low",
  "Low-Mid (200-500)": "tip.low_mid",
  "Mid (500-2k)": "tip.mid",
  "Presence (2-5k)": "tip.presence",
  "Air (5-10k)": "tip.air",
  "PSD Spectrum": "tip.chart_psd",
  "1/3 Octave Band Analysis": "tip.chart_octave",
  "Transfer Function": "tip.chart_transfer",
  "Low-End Detail": "tip.chart_lowend",
  "Mid-High Detail": "tip.chart_midhigh",
  "Estimated EQ": "tip.chart_eq",
};

function _tipFor(key) {
  var tipKey = _TIP_KEYS[key];
  return tipKey ? () => window.i18n.t(tipKey) : undefined;
}

function _chartTitle(parent, text) {
  var el = document.createElement("div");
  el.className = "chart-title";
  el.textContent = window.i18n.t(text);
  var tip = _tipFor(text);
  if (tip) _addTip(el, tip);
  parent.appendChild(el);
}

document.addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  if (e.key === "Escape" && activeAbort) {
    e.preventDefault();
    cancelActive();
    return;
  }
  if (e.key === "Escape" && _tipEl) _hideTip();
});

function _addRow(table, cells, isHeader) {
  const row = document.createElement("tr");
  for (const text of cells) {
    const cell = document.createElement(isHeader ? "th" : "td");
    cell.textContent = isHeader ? window.i18n.t(text) : text;
    if (isHeader) {
      var tip = _tipFor(text);
      if (tip) _addTip(cell, tip);
    }
    row.appendChild(cell);
  }
  _tableBody(table).appendChild(row);
}

function _tableBody(table) {
  return table.tBodies[0] || table.createTBody();
}

function _fmtHz(val) {
  return val != null ? "~" + fmt(val, 0) + " Hz" : "N/A";
}

function _formatTrackMetrics(t) {
  var s = t.summary;
  function _sdb(v) { return v == null ? "N/A" : fmtSign(v, 1) + " dB"; }
  return {
    rms: fmt(t.rms_dbfs, 1) + " dBFS",
    peak: fmt(t.true_peak_dbtp, 1) + " dBTP",
    crest: fmt(s.crest_factor_db, 1) + " dB",
    lowIntel: _sdb(s.low_intel_ratio_db),
    centroid: fmt(s.spectral_centroid_hz, 0) + " Hz",
    tilt: fmt(s.spectral_tilt_db_oct, 1) + " dB/oct",
    presMid: _sdb(s.presence_mid_ratio_db),
    bright: _sdb(s.brightness_db),
    hpf: _fmtHz(s.hpf_3db_hz),
    hfRolloff: _fmtHz(s.hf_rolloff_hz),
    sub: fmt(s.band_energy.sub_20_80, 1) + " dB",
    low: fmt(s.band_energy.low_80_200, 1) + " dB",
    lowMid: fmt(s.band_energy.low_mid_200_500, 1) + " dB",
    mid: fmt(s.band_energy.mid_500_2k, 1) + " dB",
    presence: fmt(s.band_energy.presence_2k_5k, 1) + " dB",
    air: fmt(s.band_energy.air_5k_10k, 1) + " dB",
  };
}

function renderSingleSummary(data) {
  var m = _formatTrackMetrics(data);
  const table = document.createElement("table");
  table.className = "summary-table";

  _addRow(table, ["Duration", "RMS", "True Peak", "Crest"], true);
  _addRow(table, [
    fmt(data.duration_sec, 2) + "s",
    m.rms, m.peak, m.crest,
  ], false);
  _addRow(table, ["Tilt", "Low/Intel Ratio", "Spectral Centroid",
    "Pres/Mid", "Bright", "HPF -3dB", "HF Rolloff"], true);
  _addRow(table, [
    m.tilt, m.lowIntel, m.centroid, m.presMid, m.bright, m.hpf, m.hfRolloff,
  ], false);
  _addRow(table, ["Sub (20-80)", "Low (80-200)", "Low-Mid (200-500)",
    "Mid (500-2k)", "Presence (2-5k)", "Air (5-10k)"], true);
  _addRow(table, [
    m.sub, m.low, m.lowMid, m.mid, m.presence, m.air,
  ], false);

  resultsEl.appendChild(table);
}

function renderCompareSummary(tracks) {
  var specs = _buildSummaryTables({ tracks: tracks });
  for (var ti = 0; ti < specs.length; ti++) {
    var spec = specs[ti];
    const table = document.createElement("table");
    table.className = "summary-table";
    _addRow(table, spec.header, true);
    for (var r = 0; r < spec.rows.length; r++) {
      const row = document.createElement("tr");
      const labelCell = document.createElement("td");
      labelCell.className = "label-cell";
      labelCell.textContent = r === 0 ? spec.rows[r][0] + window.i18n.t("label.ref_suffix") : spec.rows[r][0];
      row.appendChild(labelCell);
      for (var ci = 1; ci < spec.rows[r].length; ci++) {
        const cell = document.createElement("td");
        cell.textContent = spec.rows[r][ci];
        row.appendChild(cell);
      }
      _tableBody(table).appendChild(row);
    }
    resultsEl.appendChild(table);
  }
}

// One entry per transfer function: caption, table (preamp row, then each
// peaking filter; null when there is no estimate) and note.  Shared by the
// on-screen tables and the saved image.
function _buildEqTables(transferFunctions) {
  return transferFunctions.map(function(tf) {
    const eq = tf.eq;
    if (!eq) return { caption: tf.label, header: null, rows: [], note: window.i18n.t("eq.no_fit") };
    const rows = [[window.i18n.t("Preamp"), "-", fmtSign(eq.preamp_db, 1) + " dB", "-"]];
    eq.bands.forEach(function(b, i) {
      rows.push([
        window.i18n.t("Peak") + " " + (i + 1),
        fmt(b.freq_hz, b.freq_hz < 100 ? 1 : 0) + " Hz",
        fmtSign(b.gain_db, 1) + " dB",
        fmt(b.q, 2),
      ]);
    });
    return {
      caption: tf.label,
      header: ["Filter", "Frequency", "Gain", "Q"],
      rows: rows,
      note: window.i18n.t("eq.fit_range") + ": " + fmt(eq.fit_range_hz[0], 0) + "-" +
        fmt(eq.fit_range_hz[1], 0) + " Hz / " + window.i18n.t("eq.residual") + ": " +
        fmt(eq.residual_rms_db, 2) + " dB RMS",
    };
  });
}

function renderEqTables(transferFunctions) {
  const div = document.createElement("div");
  div.className = "chart-row eq-tables";
  _chartTitle(div, "Estimated EQ");
  for (const spec of _buildEqTables(transferFunctions)) {
    const caption = document.createElement("div");
    caption.className = "eq-caption";
    caption.textContent = spec.caption;
    div.appendChild(caption);
    if (spec.header) {
      const table = document.createElement("table");
      table.className = "summary-table eq-table";
      _addRow(table, spec.header, true);
      for (const row of spec.rows) _addRow(table, row, false);
      div.appendChild(table);
    }
    const note = document.createElement("div");
    note.className = "eq-note";
    note.textContent = spec.note;
    div.appendChild(note);
  }
  resultsEl.appendChild(div);
}

function renderLegend(tracks) {
  const bar = document.createElement("div");
  bar.className = "legend-bar";
  for (let i = 0; i < tracks.length; i++) {
    const item = document.createElement("div");
    item.className = "legend-item";
    const swatch = document.createElement("span");
    swatch.className = "legend-swatch";
    swatch.style.background = getThemeColors().trackColors[i % TRACK_COLORS.length];
    if (i === 0) {
      swatch.style.outline = "2px solid var(--text)";
      swatch.style.outlineOffset = "1px";
    }
    item.appendChild(swatch);
    const label = document.createElement("span");
    label.textContent = i === 0 ? tracks[i].label + window.i18n.t("label.ref_suffix") : tracks[i].label;
    item.appendChild(label);
    bar.appendChild(item);
  }
  resultsEl.appendChild(bar);
}

function appendSaveButtons(container, data) {
  const saveBtn = document.createElement("button");
  saveBtn.className = "save-btn";
  saveBtn.textContent = window.i18n.t("btn.save_json");
  saveBtn.style.minWidth = _saveBtnWidths["btn.save_json"] + "px";
  saveBtn.disabled = _updateLocked;
  saveBtn.addEventListener("click", () => saveResult(data));
  container.appendChild(saveBtn);

  const saveImgBtn = document.createElement("button");
  saveImgBtn.className = "save-btn";
  saveImgBtn.textContent = window.i18n.t("btn.save_image");
  saveImgBtn.style.minWidth = _saveBtnWidths["btn.save_image"] + "px";
  saveImgBtn.disabled = _updateLocked;
  saveImgBtn.addEventListener("click", () => saveImage(data));
  container.appendChild(saveImgBtn);
}

function fmt(val, decimals) {
  if (val == null || !isFinite(val)) return "?";
  return val.toFixed(decimals);
}

function fmtSign(val, decimals) {
  if (val == null || !isFinite(val)) return "?";
  const s = val.toFixed(decimals);
  return val > 0 ? `+${s}` : s;
}

// The status line after a save: the saved path, the error, or, when the file
// dialog was cancelled, nothing. A cancel leaves a line written after the save
// began: `nodeAtStart` is the first node of the line at that moment.
function _showSaveOutcome(result, nodeAtStart) {
  if (result.saved) {
    _setNamedStatus(statusEl, window.i18n.t("status.saved"), result.path);
    _setStatusNormal();
  } else if (result.error) {
    showError(window.i18n.t("err.save_failed") + result.error);
  } else if (statusEl.firstChild === nodeAtStart) {
    statusEl.textContent = "";
    _setStatusNormal();
  }
}

async function saveResult(data) {
  if (_updateLocked) return;
  const filename = `spectrum_${_fileLabel(data, data.label || "spectrum")}.json`;
  const nodeAtStart = statusEl.firstChild;
  try {
    const body = { data, filename };
    if (lastSource) body.source = lastSource;
    if (lastDuration != null) body.duration = lastDuration;
    const resp = await fetch(window.location.origin + "/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      showError(window.i18n.t("err.save_failed") + (err.error || ("HTTP " + resp.status)));
      return;
    }
    _showSaveOutcome(await resp.json(), nodeAtStart);
  } catch (err) {
    showError(window.i18n.t("err.save_failed") + err.message);
  }
}

function _buildSummaryTables(data) {
  if (data.tracks) {
    var table1 = {
      header: ["Track", "Duration", "RMS", "True Peak", "Crest"],
      rows: data.tracks.map((t) => {
        var m = _formatTrackMetrics(t);
        return [t.label, fmt(t.duration_sec, 2) + "s", m.rms, m.peak, m.crest];
      }),
    };
    var table2 = {
      header: ["Track", "Tilt", "Low/Intel", "Centroid", "Pres/Mid", "Bright", "HPF -3dB", "HF Rolloff"],
      rows: data.tracks.map((t) => {
        var m = _formatTrackMetrics(t);
        return [t.label, m.tilt, m.lowIntel, m.centroid, m.presMid, m.bright, m.hpf, m.hfRolloff];
      }),
    };
    var table3 = {
      header: ["Track", "Sub (20-80)", "Low (80-200)", "Low-Mid (200-500)", "Mid (500-2k)", "Presence (2-5k)", "Air (5-10k)"],
      rows: data.tracks.map((t) => {
        var m = _formatTrackMetrics(t);
        return [t.label, m.sub, m.low, m.lowMid, m.mid, m.presence, m.air];
      }),
    };
    return [table1, table2, table3];
  }
  var m = _formatTrackMetrics(data);
  var t1 = {
    header: ["Duration", "RMS", "True Peak", "Crest"],
    rows: [[fmt(data.duration_sec, 2) + "s", m.rms, m.peak, m.crest]],
  };
  var t2 = {
    header: ["Tilt", "Low/Intel Ratio", "Spectral Centroid", "Pres/Mid", "Bright", "HPF -3dB", "HF Rolloff"],
    rows: [[m.tilt, m.lowIntel, m.centroid, m.presMid, m.bright, m.hpf, m.hfRolloff]],
  };
  var t3 = {
    header: ["Sub (20-80)", "Low (80-200)", "Low-Mid (200-500)", "Mid (500-2k)", "Presence (2-5k)", "Air (5-10k)"],
    rows: [[m.sub, m.low, m.lowMid, m.mid, m.presence, m.air]],
  };
  return [t1, t2, t3];
}

// Column widths of a table w wide, where the header of column i needs needed[i]: "Track" takes 30%, and the other columns
// share the rest equally, except that a column whose header needs more than its share takes what it needs.
function _calcColWidths(header, needed, w) {
  const widths = Array(header.length);
  let shared = header.map((_, i) => i);
  let rest = w;
  if (header[0] === "Track") {
    widths[0] = Math.round(w * 0.30);
    rest -= widths[0];
    shared = shared.slice(1);
  }
  // From the widest header: once one fits an equal share of what is left, so do the ones after it.
  shared.sort((a, b) => needed[b] - needed[a]);
  shared.forEach((i, done) => {
    widths[i] = Math.max(needed[i], rest / (shared.length - done));
    rest -= widths[i];
  });
  return widths;
}

// Marker labels below a chart's x axis, in the markers' order: on the first row, or on the second row when they would
// come within 4 px of a label there. A label that fits on neither, or would reach the axis title on the second row, is
// not drawn; its marker line and the summary table still show the value.
function _drawMarkerLabels(ctx, markers, y, titleSpan) {
  const rows = [[], [titleSpan]];
  ctx.textAlign = "center";
  for (const marker of markers) {
    const half = ctx.measureText(marker.text).width / 2;
    const span = [marker.x - half, marker.x + half];
    const row = rows.findIndex(taken => taken.every(other => span[1] + 4 <= other[0] || other[1] + 4 <= span[0]));
    if (row < 0) continue;
    rows[row].push(span);
    ctx.fillStyle = marker.color;
    ctx.fillText(marker.text, marker.x, y + row * 11);
  }
}

function _truncText(ctx, text, maxW) {
  if (ctx.measureText(text).width <= maxW) return text;
  var t = text;
  while (t.length > 0 && ctx.measureText(t + "...").width > maxW) {
    t = Array.from(t).slice(0, -1).join("");
  }
  return t + "...";
}

function _drawTable(ctx, x0, y, w, header, rows, dark) {
  const ROW_H = 26;
  const CELL_PAD = 6;
  const FONT = "13px " + CHART_FONT_FAMILY;
  const BOLD = "bold " + FONT;
  ctx.font = BOLD;
  const headerTexts = header.map(name => window.i18n.t(name));
  const colWidths = _calcColWidths(header, headerTexts.map(text => ctx.measureText(text).width + CELL_PAD * 2), w);
  const lineColor = dark ? "#2a4a6a" : "#90CAF9";
  const totalH = ROW_H * (1 + rows.length);

  // Header background
  ctx.fillStyle = dark ? "#1e3a5f" : "#BBDEFB";
  ctx.fillRect(x0, y, w, ROW_H);

  // Header text
  ctx.fillStyle = dark ? "#90caf9" : "#0D47A1";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  var cx = x0;
  for (let i = 0; i < header.length; i++) {
    ctx.fillText(headerTexts[i], cx + colWidths[i] / 2, y + ROW_H / 2);
    cx += colWidths[i];
  }
  y += ROW_H;

  // Data rows
  ctx.font = FONT;
  for (let r = 0; r < rows.length; r++) {
    ctx.fillStyle = r % 2 === 0
      ? (dark ? "#16213e" : "#E3F2FD")
      : (dark ? "#1a1a2e" : "#fff");
    ctx.fillRect(x0, y, w, ROW_H);

    ctx.fillStyle = dark ? "#e0e0e0" : "#333";
    cx = x0;
    for (let i = 0; i < rows[r].length; i++) {
      const maxTextW = colWidths[i] - CELL_PAD * 2;
      const text = _truncText(ctx, rows[r][i], maxTextW);
      ctx.textAlign = "center";
      ctx.fillText(text, cx + colWidths[i] / 2, y + ROW_H / 2);
      cx += colWidths[i];
    }
    y += ROW_H;
  }

  // Outer border
  ctx.strokeStyle = lineColor;
  ctx.lineWidth = 1;
  const topY = y - totalH;
  ctx.strokeRect(x0, topY, w, totalH);

  // Column dividers
  cx = x0;
  for (let i = 0; i < colWidths.length - 1; i++) {
    cx += colWidths[i];
    ctx.beginPath();
    ctx.moveTo(cx, topY);
    ctx.lineTo(cx, topY + totalH);
    ctx.stroke();
  }
  // Header divider
  ctx.beginPath();
  ctx.moveTo(x0, topY + ROW_H);
  ctx.lineTo(x0 + w, topY + ROW_H);
  ctx.stroke();

  return y;
}

// Mirror of the border of ".chart-row canvas" and ".chart-pair canvas" in py-analyze-common's common.css, in CSS px.
const CHART_CANVAS_BORDER = 1;

// The CSS size of the box a chart's bitmap covers, the same at every devicePixelRatio. uPlot's bitmap covers the
// canvas's border box; the other charts size theirs from clientWidth / clientHeight, the box inside the border.
// The bitmap divided by devicePixelRatio is not that size at a fractional ratio: the border is one device pixel
// there, so the box inside it is higher, and the bitmap is cut to whole pixels.
function _exportSize(canvas) {
  const border = canvas.closest(".uplot") ? 0 : 2 * CHART_CANVAS_BORDER;
  return { w: canvas.offsetWidth - border, h: canvas.offsetHeight - border };
}

function captureImage(data) {
  const SCALE = 2;
  const W = 1100;
  const PAD = 24;

  // Build summary tables
  const tables = _buildSummaryTables(data);
  const TABLE_ROW_H = 26;
  var tablesH = 0;
  for (var ti = 0; ti < tables.length; ti++) {
    tablesH += TABLE_ROW_H * (1 + tables[ti].rows.length) + 12;
  }

  let totalH = PAD + 32 + tablesH; // title + tables

  // Estimated EQ section, drawn right after the Transfer Function chart
  const EQ_CAPTION_H = 22;
  const EQ_NOTE_H = 20;
  const eqTables = data.tracks && data.transfer_functions && data.transfer_functions.length > 0
    ? _buildEqTables(data.transfer_functions) : [];
  var eqH = 0;
  if (eqTables.length > 0) {
    eqH = 24;
    for (const spec of eqTables) {
      eqH += EQ_CAPTION_H + EQ_NOTE_H + 8;
      if (spec.header) eqH += TABLE_ROW_H * (1 + spec.rows.length);
    }
  }
  totalH += eqH;

  // Chart heights (each entry has canvas + title)
  const TITLE_H = 24;
  const chartSizes = [];
  for (const ref of chartCanvasRefs) {
    var c = ref.canvas;
    if (!c || !c.width) continue;
    const { w, h } = _exportSize(c);
    // A chart wider than the PNG's content is drawn smaller, and the PNG takes the height it is drawn at.
    const drawW = Math.min(w, W - PAD * 2);
    const drawH = h * (drawW / w);
    chartSizes.push({ canvas: c, drawW, drawH, title: ref.title });
    totalH += TITLE_H + drawH + 16;
  }
  totalH = Math.ceil(totalH + PAD);

  if (chartSizes.length === 0) {
    showError(window.i18n.t("err.charts_not_ready"));
    return null;
  }

  const comp = document.createElement("canvas");
  comp.width = W * SCALE;
  comp.height = totalH * SCALE;
  const ctx = comp.getContext("2d");
  ctx.scale(SCALE, SCALE);

  var dark = isDark();
  ctx.fillStyle = dark ? "#1a1a2e" : "#fff";
  ctx.fillRect(0, 0, W, totalH);

  let y = PAD;

  const title = data.label || (data.tracks ? window.i18n.t("result.comparison") : window.i18n.t("result.analysis"));
  // App version in top-right
  var ver = (data.meta && data.meta.version) || "";
  var verW = 0;
  if (ver) {
    ctx.fillStyle = dark ? "#555" : "#bbb";
    ctx.font = "11px " + CHART_FONT_FAMILY;
    ctx.textAlign = "right";
    ctx.fillText("analyze-spectrum v" + ver, W - PAD, y + 14);
    verW = ctx.measureText("analyze-spectrum v" + ver).width + 12;
  }
  // The title is centered, so it leaves the width of the version free on both sides.
  ctx.fillStyle = dark ? "#64b5f6" : "#1565C0";
  ctx.font = "bold 18px " + CHART_FONT_FAMILY;
  ctx.textAlign = "center";
  ctx.fillText(_truncText(ctx, title, W - (PAD + verW) * 2), W / 2, y + 18);
  y += 32;

  // Summary tables
  for (var ti = 0; ti < tables.length; ti++) {
    y = _drawTable(ctx, PAD, y, W - PAD * 2, tables[ti].header, tables[ti].rows, dark);
    y += 12;
  }

  for (const { canvas, drawW, drawH, title } of chartSizes) {
    // Draw chart title
    ctx.fillStyle = dark ? "#e0e0e0" : "#333";
    ctx.font = "bold 14px " + CHART_FONT_FAMILY;
    ctx.textAlign = "center";
    ctx.fillText(window.i18n.t(title), W / 2, y + 16);
    y += TITLE_H;

    const x = (W - drawW) / 2;
    ctx.drawImage(canvas, x, y, drawW, drawH);
    y += drawH + 16;

    if (title === "Transfer Function" && eqTables.length > 0) {
      ctx.fillStyle = dark ? "#e0e0e0" : "#333";
      ctx.font = "bold 14px " + CHART_FONT_FAMILY;
      ctx.textAlign = "center";
      ctx.fillText(window.i18n.t("Estimated EQ"), W / 2, y + 16);
      y += 24;
      for (const spec of eqTables) {
        ctx.fillStyle = dark ? "#e0e0e0" : "#333";
        ctx.font = "bold 13px " + CHART_FONT_FAMILY;
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        ctx.fillText(_truncText(ctx, spec.caption, W - PAD * 2), PAD, y + 16);
        y += EQ_CAPTION_H;
        if (spec.header) y = _drawTable(ctx, PAD, y, W - PAD * 2, spec.header, spec.rows, dark);
        ctx.fillStyle = dark ? "#aaa" : "#707070";
        ctx.font = "12px " + CHART_FONT_FAMILY;
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        ctx.fillText(spec.note, PAD, y + 15);
        y += EQ_NOTE_H + 8;
      }
      // Chart titles below are drawn with the baseline _drawTable leaves set.
      ctx.textBaseline = "middle";
    }
  }

  return comp.toDataURL("image/png");
}

async function saveImage(data) {
  if (_updateLocked) return;
  const filename = `spectrum_${_fileLabel(data, data.label || data.tracks?.[0]?.label || "eq")}.png`;
  try {
    const dataUrl = captureImage(_shownData(data));
    if (!dataUrl) return;
    statusEl.textContent = window.i18n.t("status.generating_image");
    _setStatusNormal();
    const nodeAtStart = statusEl.firstChild;
    const resp = await fetch(window.location.origin + "/save-image", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dataUrl, filename }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      showError(window.i18n.t("err.save_failed") + (err.error || ("HTTP " + resp.status)));
      return;
    }
    _showSaveOutcome(await resp.json(), nodeAtStart);
  } catch (err) {
    showError(window.i18n.t("err.save_failed") + err.message);
  }
}

// Drag & drop — use capture phase on window to intercept before WebView2
// native handling can navigate to the dropped file URL.
window.addEventListener("dragover", (e) => {
  e.preventDefault();
  e.stopImmediatePropagation();
  e.dataTransfer.dropEffect = "copy";
  document.body.classList.add("drag-over");
}, true);

window.addEventListener("dragenter", (e) => {
  e.preventDefault();
  e.stopImmediatePropagation();
}, true);

window.addEventListener("dragleave", (e) => {
  if (!e.relatedTarget) {
    document.body.classList.remove("drag-over");
  }
}, true);

window.addEventListener("drop", async (e) => {
  e.preventDefault();
  e.stopImmediatePropagation();
  document.body.classList.remove("drag-over");
  if (isBusy || _updateLocked) return;

  const files = Array.from(e.dataTransfer.files);
  if (!files.length) return;

  // Nothing can start or edit the queue until the files are in.
  setBusy(true, false);
  try {
    await _uploadDropped(files);
  } finally {
    setBusy(false);
  }
}, true);

async function _uploadDropped(files) {
  const MAX_UPLOAD_BYTES = 500 * 1024 * 1024;

  for (const file of files) {
    // Reject oversize files before uploading so the user sees the error
    // immediately instead of waiting for the server to stream-reject.
    if (file.size > MAX_UPLOAD_BYTES) {
      showError(window.i18n.t("err.file_too_large"));
      continue;
    }
    _setNamedStatus(statusEl, window.i18n.t("status.uploading"), file.name);
    _setStatusNormal();
    try {
      const resp = await fetch(window.location.origin + "/upload", {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Filename": encodeURIComponent(file.name),
        },
        body: file,
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        showError(err.error || `HTTP ${resp.status}`);
        continue;
      }
      const result = await resp.json();
      if (result.uploaded) {
        // The queue and the URL field together hold at most MAX_TRACKS sources.
        if (_effectiveTrackCount() >= MAX_TRACKS) {
          showError(window.i18n.t("err.max_tracks", { max: MAX_TRACKS }));
          break;
        }
        if (files.length === 1 && !urlInput.value.trim()) {
          _fillUrlInput(result.path);
          urlInput.focus();
        } else if (files.length === 1) {
          _tryAddTrack(urlInput.value.trim());
          _fillUrlInput(result.path);
          updateCompareUI();
          _maybeInvalidateResults();
          urlInput.focus();
        } else {
          compareSources.push(result.path);
          updateCompareUI();
          _maybeInvalidateResults();
        }
        _setNamedStatus(statusEl, window.i18n.t("status.file_loaded"), file.name);
      } else if (result.error) {
        showError(result.error);
        continue;
      }
    } catch (err) {
      showError(err.message);
      continue;
    }
  }
}

// Remembers the last showError message so language toggles can retranslate
// the "Error: " prefix and the Copy button label in place.
var _lastErrorMessage = null;

function showError(message) {
  _lastErrorMessage = message;
  _renderError(statusEl, message, _copyBtnWidth);
}

// In-app update: the settings button, the launch check, the confirm and the
// install come from analyze_common (served at /common/update.js).
var _updateLocked = false;

// Held while an accepted update downloads and installs: nothing that starts an
// analysis, edits the queue or saves a result stays usable, and the status keeps
// its spinner.
function _setUpdateLock(locked) {
  _updateLocked = locked;
  [urlInput, browseBtn, submitBtn, addBtn, loadBtn, clearBtn].forEach(function (control) { control.disabled = locked; });
  document.querySelectorAll(".track-btn, .save-btn").forEach(function (button) {
    if (!button.classList.contains("placeholder")) button.disabled = locked;
  });
  statusEl.classList.toggle("loading", locked);
  if (locked) statusEl.setAttribute("aria-busy", "true");
  else statusEl.removeAttribute("aria-busy");
}

if (window.analyzeUpdate) {
  window.analyzeUpdate.init({
    appName: "Spectrum Analyzer",
    isBusy: function () { return isBusy; },
    setBusy: _setUpdateLock,
    setStatus: function (text) {
      _setStatusNormal();
      statusEl.textContent = text;
    },
    showError: showError,
  });
}
