"""Jimaku API client. API key goes in the Authorization header raw,
no Bearer prefix, per jimaku.cc API docs. Downloads need no auth."""
import json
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
