"""Client and layout math for the JimakuGloss word-gloss API.

No Kodi imports, so batching, caching, column layout, and karaoke
timing stay unit-testable outside Kodi. The app runs on the same box
(localhost) or on a phone on the home network; either way it is a
plain HTTP JSON service:

  GET  /health          -> {"ok": true, "glossEntries": N}
  POST /gloss {lines}   -> {"lines": [[token, ...], ...]}

Each token carries surface, reading (hiragana), dictionaryForm,
normalizedForm, pos, conjugationType, conjugationForm, gloss,
glossReading, and oov.
"""
import hashlib
import json
import os
import urllib.request

DEFAULT_ADDRESS = "127.0.0.1:8917"
BATCH_LINES = 100
CACHE_FILES = 20

# Small kana that combine with the previous kana into one mora.
_SMALL_KANA = set("ゃゅょャュョぁぃぅぇぉァィゥェォゎヮ")
_PUNCT = set("。、！？!?・…‥「」『』（）()【】〈〉《》“”‘’.,:;：；")


def normalize_address(address):
    """Accept host, host:port, or a full http URL; return base URL."""
    text = (address or "").strip().rstrip("/")
    if not text:
        text = DEFAULT_ADDRESS
    if "://" not in text:
        text = "http://" + text
    return text


def _request(address, path, payload=None, timeout=5):
    url = normalize_address(address) + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def health(address, timeout=3):
    """Return the /health dict, or raise on any failure."""
    result = _request(address, "/health", timeout=timeout)
    if not result.get("ok"):
        raise ValueError("gloss API health check not ok: %r" % (result,))
    return result


def fetch_gloss(address, lines, batch=BATCH_LINES, timeout=5):
    """Gloss every line, in batches. Returns a list aligned with
    `lines`, each entry a list of token dicts. Raises on failure so
    the caller can fall back to plain rendering."""
    out = []
    for start in range(0, len(lines), batch):
        chunk = lines[start:start + batch]
        result = _request(address, "/gloss", {"lines": chunk},
                          timeout=timeout)
        got = result.get("lines")
        if not isinstance(got, list) or len(got) != len(chunk):
            raise ValueError("gloss API returned %r lines for %d sent"
                             % (len(got) if isinstance(got, list) else got,
                                len(chunk)))
        out.extend(got)
    return out


def cache_key(path, size, mtime):
    """Stable cache identity for one subtitle file version."""
    raw = "%s|%s|%s" % (path, size, int(mtime))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def cache_path(cache_dir, key):
    return os.path.join(cache_dir, "gloss-%s.json" % key)


def load_cache(cache_dir, key, expected_lines):
    """Cached token lines, or None when absent, stale, or corrupt."""
    try:
        with open(cache_path(cache_dir, key), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    lines = data.get("lines") if isinstance(data, dict) else None
    if not isinstance(lines, list) or len(lines) != expected_lines:
        return None
    return lines


def save_cache(cache_dir, key, lines):
    """Atomic cache write, then prune to the newest CACHE_FILES."""
    os.makedirs(cache_dir, exist_ok=True)
    dest = cache_path(cache_dir, key)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"lines": lines}, fh, ensure_ascii=False)
    os.replace(tmp, dest)
    try:
        entries = [os.path.join(cache_dir, name)
                   for name in os.listdir(cache_dir)
                   if name.startswith("gloss-") and name.endswith(".json")]
        entries.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for stale in entries[CACHE_FILES:]:
            os.remove(stale)
    except OSError:
        pass


def mora_count(token):
    """Rough spoken length of a token, for karaoke interpolation.

    Counts kana in the reading, with small combining kana folded
    into the previous mora. Falls back to surface length when the
    reading is missing. Punctuation weighs almost nothing.
    """
    surface = token.get("surface") or ""
    if surface and all(ch in _PUNCT for ch in surface):
        return 0.2
    reading = token.get("reading") or ""
    if reading:
        count = sum(1 for ch in reading if ch not in _SMALL_KANA)
        return max(1, count)
    return max(1, len(surface))


def karaoke_index(tokens, fraction):
    """Token index at a 0..1 fraction through the cue, weighted by
    mora count. -1 for an empty token list."""
    if not tokens:
        return -1
    if fraction <= 0:
        return 0
    if fraction >= 1:
        return len(tokens) - 1
    weights = [mora_count(t) for t in tokens]
    total = sum(weights)
    target = fraction * total
    acc = 0.0
    for idx, weight in enumerate(weights):
        acc += weight
        if target < acc:
            return idx
    return len(tokens) - 1


def column_width(token, jp_char, gloss_char, furigana=True):
    """Estimated pixel width of one token column.

    Kodi gives addon code no text measurement, so widths come from
    character counts: Japanese glyphs are full-width and predictable,
    English gloss characters average narrower, furigana is set small.
    """
    surface = token.get("surface") or ""
    width = max(1, len(surface)) * jp_char
    if furigana:
        reading = token.get("reading") or ""
        if reading and reading != surface:
            width = max(width, len(reading) * jp_char * 0.55)
    gloss = token.get("gloss") or ""
    if gloss:
        width = max(width, len(gloss) * gloss_char)
    return width


def layout_rows(tokens, max_width, jp_char, gloss_char, gap=14,
                max_per_row=12, max_rows=2, furigana=True):
    """Wrap tokens into rows of columns.

    Returns a list of (row_width, [(token_index, x, width), ...])
    with x relative to the row start. Tokens past max_rows are
    dropped from display; the plain cue text remains available on
    the companion page.
    """
    rows = []
    row = []
    row_width = 0
    for idx, token in enumerate(tokens):
        width = column_width(token, jp_char, gloss_char, furigana)
        added = width if not row else row_width + gap + width
        if row and (added > max_width or len(row) >= max_per_row):
            rows.append(row)
            if len(rows) >= max_rows:
                return _place(rows, gap)
            row = []
            row_width = 0
            added = width
        row.append((idx, width))
        row_width = added
    if row and len(rows) < max_rows:
        rows.append(row)
    return _place(rows, gap)


def _place(rows, gap):
    placed = []
    for row in rows:
        total = sum(w for _, w in row) + gap * (len(row) - 1)
        x = 0
        cells = []
        for idx, width in row:
            cells.append((idx, x, width))
            x += width + gap
        placed.append((total, cells))
    return placed


def backing_color(opacity_percent):
    """ARGB color string for the backing panel only.

    Opacity is clamped to 0..100 so a corrupt or out-of-range
    setting can never produce a malformed color. Text colors are
    separate constants with full FF alpha and never pass through
    here, so backing transparency cannot fade the glyphs.
    """
    try:
        pct = int(opacity_percent)
    except (TypeError, ValueError):
        pct = 67
    pct = max(0, min(100, pct))
    alpha = round(pct * 255 / 100)
    return "0x%02X000000" % alpha
