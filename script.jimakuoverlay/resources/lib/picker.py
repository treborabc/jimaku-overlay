"""Labeled subtitle source listing. No Kodi imports, unit-testable.

Stream-addon caches use hash-like folder names and Kodi's file
browser shows no timestamps, so listing entries carry the date,
size, language hint, and first dialogue line instead.
"""
import os
import re
import time

EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt")
MAX_ENTRIES = 100
PREVIEW_BYTES = 65536
PREVIEW_CHARS = 60

_TAG = re.compile(r"<[^>]+>|\{[^}]*\}")
_KANA = re.compile(r"[぀-ヿ]")
_LANG_TOKENS = [
    ("ja", ("jpn", "japanese", "ja-jp", "[ja", ".ja.", "_ja_", "-ja-")),
    ("en", ("eng", "english", "en-us", "en-gb", "[en", ".en.", "_en_", "-en-")),
    ("es", ("spa", "spanish", "es-es", ".es.", "_es_")),
    ("pt", ("por", "portuguese", "pt-br", ".pt.", "_pt_")),
    ("fr", ("fra", "french", ".fr.", "_fr_")),
    ("de", ("deu", "german", ".de.", "_de_")),
]


def scan(root, limit=MAX_ENTRIES):
    """Subtitle files under root, newest first, capped.

    Returns dicts with path, rel (path under root), mtime, size.
    Stat only during the walk; previews read later, for listed
    entries only, so a large cache cannot stall the picker.
    """
    found = []
    if not root or not os.path.isdir(root):
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if not name.lower().endswith(EXTENSIONS):
                continue
            path = os.path.join(dirpath, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            found.append({
                "path": path,
                "rel": os.path.relpath(path, root),
                "mtime": st.st_mtime,
                "size": st.st_size,
            })
    found.sort(key=lambda e: e["mtime"], reverse=True)
    return found[:limit]


def _decode(data):
    for encoding in ("utf-8-sig", "cp932", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


def _clean_preview(text):
    text = _TAG.sub("", text)
    text = text.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    text = " ".join(text.split())
    if len(text) > PREVIEW_CHARS:
        text = text[:PREVIEW_CHARS - 1].rstrip() + "…"
    return text


def preview(path):
    """First dialogue line, capped read, empty string when unreadable."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(PREVIEW_BYTES)
    except OSError:
        return ""
    if b"\x00" in data[:4096]:
        return ""
    content = _decode(data)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".ass", ".ssa"):
        for raw in content.splitlines():
            line = raw.strip()
            if line.lower().startswith("dialogue:"):
                parts = line.split(",", 9)
                if len(parts) == 10:
                    text = _clean_preview(parts[9])
                    if text:
                        return text
        return ""
    lines = content.splitlines()
    for i, line in enumerate(lines):
        if "-->" in line:
            for following in lines[i + 1:]:
                text = _clean_preview(following)
                if text:
                    return text
                if not following.strip():
                    break
            return ""
    return ""


def language_hint(name, preview_text=""):
    """Short language code from filename tokens or kana in preview."""
    lowered = name.lower()
    for code, tokens in _LANG_TOKENS:
        if any(token in lowered for token in tokens):
            return code
    if preview_text and _KANA.search(preview_text):
        return "ja"
    return ""


def _size_label(size):
    if size < 1024:
        return "%dB" % size
    if size < 1024 * 1024:
        return "%.0fKB" % (size / 1024.0)
    return "%.1fMB" % (size / (1024.0 * 1024.0))


def entry_label(entry, with_preview=True):
    """One picker row: date, time, name, size, language, preview."""
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(entry["mtime"]))
    parts = [stamp, entry["rel"].replace(os.sep, "/"),
             _size_label(entry["size"])]
    text = preview(entry["path"]) if with_preview else ""
    hint = language_hint(entry["rel"], text)
    if hint:
        parts.append(hint)
    label = " · ".join(parts)
    if text:
        label += " · " + text
    return label


CR_CACHE_CANDIDATES = (
    "special://profile/addon_data/plugin.video.crunchyroll/cache_subtitles/",
    "special://masterprofile/addon_data/plugin.video.crunchyroll/cache_subtitles/",
)


def cache_copy_name(name, mtime, show="", season=None, episode=None):
    """Name for a cache file copied into the Jimaku downloads folder.

    Date and time prefix keeps copies sortable and distinct from
    the hash-named cache original, which stays untouched.
    """
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(mtime))
    return "%s_%s" % (stamp, prefixed_name(name, show, season, episode))


def _sanitize(text):
    text = re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-")
    return text[:60].strip("-")


def prefixed_name(name, show="", season=None, episode=None):
    """Download filename with show and episode prefix, spaceless.

    Bare name passes through when no show metadata exists or the
    name already carries the prefix, so existing files and repeat
    downloads keep stable names.
    """
    base = os.path.basename(name or "subtitle.srt")
    show_part = _sanitize(show)
    if not show_part:
        return base
    marker = ""
    try:
        season_num = int(season) if str(season).strip().isdigit() else None
    except (TypeError, ValueError):
        season_num = None
    try:
        episode_num = int(episode) if str(episode).strip().isdigit() else None
    except (TypeError, ValueError):
        episode_num = None
    if season_num is not None and episode_num is not None:
        marker = "S%02dE%02d" % (season_num, episode_num)
    elif episode_num is not None:
        marker = "E%02d" % episode_num
    prefix = show_part + ("_" + marker if marker else "")
    if base.startswith(prefix + "_") or base.startswith(show_part + "_"):
        return base
    return "%s_%s" % (prefix, base.replace(" ", "-"))
