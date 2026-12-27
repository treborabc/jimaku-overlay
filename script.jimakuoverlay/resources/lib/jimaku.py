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


_SEASON_SUFFIXES = [
    # "Show S01", "Show S2", "Show S01E05"
    re.compile(r"\s+S\d{1,2}(?:E\d{1,3})?$", re.IGNORECASE),
    # "Show Season 2", "Show - Season 2", "Show: Part 2", "Show Cour 2"
    re.compile(r"\s*[-\u2013\u2014:]?\s*(?:Season|Part|Cour)\s+\d+$", re.IGNORECASE),
    # "Show 2nd Season"
    re.compile(r"\s+\d+(?:st|nd|rd|th)\s+Season$", re.IGNORECASE),
]


def clean_query(title):
    """Strip season/part suffixes Jimaku entries rarely carry.

    Conservative: only trailing suffixes, applied repeatedly so
    "Show Season 2 Part 2" reduces fully. Never returns empty when
    the input was not.
    """
    query = (title or "").strip()
    original = query
    changed = True
    while changed and query:
        changed = False
        for pattern in _SEASON_SUFFIXES:
            stripped = pattern.sub("", query).strip(" -\u2013\u2014:")
            if stripped and stripped != query:
                query = stripped
                changed = True
    return query or original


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
