"""Jimaku API client. API key goes in the Authorization header raw,
no Bearer prefix, per jimaku.cc API docs. Downloads need no auth."""
import json
import re
import urllib.parse
import urllib.request

BASE = "https://jimaku.cc"
UA = "JimakuOverlay/0.2 (Kodi addon)"


def _get(path, api_key=None, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if api_key:
        req.add_header("Authorization", api_key)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def search(api_key, query):
    data = json.loads(_get("/api/entries/search", api_key, {"query": query, "anime": "true"}))
    return data if isinstance(data, list) else []


def files(api_key, entry_id, episode=None):
    params = {}
    if episode:
        params["episode"] = episode
    data = json.loads(_get("/api/entries/%s/files" % entry_id, api_key, params))
    return data if isinstance(data, list) else []


def download(url):
    if url.startswith("/"):
        url = BASE + url
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def entry_label(entry):
    name = entry.get("name") or entry.get("english_name") or entry.get("japanese_name") or "?"
    other = entry.get("japanese_name") or entry.get("english_name")
    if other and other != name:
        return "%s (%s)" % (name, other)
    return name


_SEASON_MARKER = re.compile(
    r"(?:\bSeason\s+\d+\b|\b\d+(?:st|nd|rd|th)\s+Season\b|\bS\d{1,2}(?:E\d{1,3})?\b)",
    re.IGNORECASE)


def with_season(title, season):
    """Title with its season marker, for per-season Jimaku entries.

    Appends " Season N" only when season >= 2 and the title carries
    no season marker yet. Season 0/1/empty and titles already marked
    (Season N, Nth Season, S0N) pass through unchanged. Part/Cour
    in the title is kept as-is.
    """
    query = (title or "").strip()
    try:
        season = int(season)
    except (TypeError, ValueError):
        return query
    if not query or season < 2 or _SEASON_MARKER.search(query):
        return query
    return "%s Season %d" % (query, season)


def pick_single(items):
    """The item when there is exactly one, else None (ask the user)."""
    return items[0] if items and len(items) == 1 else None


def subtitle_files(file_list):
    """Subtitle files from a Jimaku file list, Japanese-tagged first."""
    subs = [f for f in file_list
            if f.get("name", "").lower().endswith((".srt", ".ass", ".ssa"))]
    subs.sort(key=lambda f: (
        0 if "jpn" in f["name"].lower() or "[ja" in f["name"].lower() else 1,
        f["name"].lower()))
    return subs
