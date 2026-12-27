"""Japanese-to-English cue translation for the phone companion.

Two providers, chosen in addon settings:
  mymemory  no key needed. Free tier is character-limited per day;
            an optional email address raises the limit. Requests are
            capped at 500 bytes, so long cues are split at sentence
            boundaries. Errors can arrive as HTTP 200 with the real
            status in the JSON body, quota included.
  deepl     optional user API key. Keys ending in ":fx" belong to
            the free-plan host, others to the pro host. All uncached
            texts go in one batched request.

Cue text is sent to whichever service the user picked; nothing is
sent anywhere until the companion page's Translate toggle is on.
Results cache on disk in the addon profile so rewatching an episode
does not spend quota twice.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "JimakuOverlay/0.6 (Kodi addon)"
MYMEMORY_URL = "https://api.mymemory.translated.net/get"
MYMEMORY_MAX_BYTES = 500
CACHE_MAX_ENTRIES = 5000
QUOTA_MSG = ("MyMemory daily limit reached; add an email address or "
             "a DeepL key in addon settings")


class TranslateError(Exception):
    def __init__(self, message, quota=False):
        super().__init__(message)
        self.quota = quota


def _open(req, timeout=20):
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def split_for_mymemory(text, max_bytes=MYMEMORY_MAX_BYTES):
    """Chunks of at most max_bytes UTF-8 bytes, split at sentence
    boundaries where possible so translation quality holds up."""
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]
    parts = re.split(r"(?<=[。！？!?…])\s*", text)
    chunks, current = [], ""
    for part in parts:
        if not part:
            continue
        candidate = (current + " " + part).strip() if current else part
        if len(candidate.encode("utf-8")) <= max_bytes:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        # A single sentence over the cap: hard-split on characters.
        while len(part.encode("utf-8")) > max_bytes:
            cut = part
            while len(cut.encode("utf-8")) > max_bytes:
                cut = cut[:-1]
            chunks.append(cut)
            part = part[len(cut):]
        current = part
    if current:
        chunks.append(current)
    return chunks


def _mymemory_one(text, email, opener):
    params = {"q": text, "langpair": "ja|en"}
    if email:
        params["de"] = email
    url = MYMEMORY_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        raw = opener(req)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise TranslateError(QUOTA_MSG, quota=True)
        raise TranslateError("MyMemory request failed (HTTP %d)" % exc.code)
    except Exception as exc:
        raise TranslateError("MyMemory unreachable: %s" % exc)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise TranslateError("MyMemory returned an unreadable response")
    status = str(data.get("responseStatus", ""))
    details = str(data.get("responseDetails") or "")
    translated = ((data.get("responseData") or {}).get("translatedText") or "")
    if data.get("quotaFinished") or "QUOTA" in details.upper() \
            or "QUOTA" in translated.upper():
        raise TranslateError(QUOTA_MSG, quota=True)
    if status not in ("200", ""):
        raise TranslateError(
            "MyMemory error %s%s" % (status, ": " + details if details else ""))
    if not translated:
        raise TranslateError("MyMemory returned no translation")
    return translated


def mymemory_translate(text, email="", opener=_open):
    chunks = split_for_mymemory(text)
    return " ".join(_mymemory_one(chunk, email, opener) for chunk in chunks)


def deepl_host(api_key):
    return "api-free.deepl.com" if (api_key or "").strip().endswith(":fx") \
        else "api.deepl.com"


def deepl_translate(texts, api_key, opener=_open):
    """One batched request for all texts. Returns a list aligned
    with the input."""
    key = (api_key or "").strip()
    if not key:
        raise TranslateError("DeepL API key not set in addon settings")
    body = urllib.parse.urlencode(
        [("text", t) for t in texts] +
        [("source_lang", "JA"), ("target_lang", "EN")]).encode("utf-8")
    req = urllib.request.Request(
        "https://%s/v2/translate" % deepl_host(key), data=body,
        headers={"User-Agent": UA,
                 "Authorization": "DeepL-Auth-Key " + key,
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        raw = opener(req)
    except urllib.error.HTTPError as exc:
        if exc.code == 456:
            raise TranslateError("DeepL quota for this billing period reached",
                                 quota=True)
        if exc.code in (401, 403):
            raise TranslateError("DeepL rejected the API key (HTTP %d)" % exc.code)
        raise TranslateError("DeepL request failed (HTTP %d)" % exc.code)
    except Exception as exc:
        raise TranslateError("DeepL unreachable: %s" % exc)
    try:
        data = json.loads(raw.decode("utf-8"))
        results = [entry.get("text", "") for entry in data["translations"]]
    except Exception:
        raise TranslateError("DeepL returned an unreadable response")
    if len(results) != len(texts):
        raise TranslateError("DeepL returned %d translations for %d texts"
                             % (len(results), len(texts)))
    return results


def translate_uncached(texts, provider, email="", deepl_key="",
                       opener=_open, delay=0.15, sleep=time.sleep):
    """Translate a list of distinct texts. Returns (results, error)
    where results aligns with texts and failed entries are None.
    MyMemory goes one at a time and stops at the first failure,
    returning what finished; DeepL is a single batch, all or
    nothing."""
    if provider == "deepl":
        try:
            return deepl_translate(texts, deepl_key, opener), None
        except TranslateError as exc:
            return [None] * len(texts), str(exc)
    results, error = [], None
    for i, text in enumerate(texts):
        if error is not None:
            results.append(None)
            continue
        if i and delay:
            sleep(delay)
        try:
            results.append(mymemory_translate(text, email, opener))
        except TranslateError as exc:
            results.append(None)
            error = str(exc)
    return results, error


class TranslationCache:
    """JSON file in the addon profile: sha256(provider + text) ->
    [epoch, translation]. Capped, oldest entries evicted first."""

    def __init__(self, profile_dir, max_entries=CACHE_MAX_ENTRIES):
        self.path = os.path.join(profile_dir, "translate_cache.json") \
            if profile_dir else None
        self.max_entries = max_entries
        self.entries = {}
        if self.path:
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    self.entries = {
                        k: v for k, v in data.items()
                        if isinstance(v, list) and len(v) == 2}
            except (OSError, ValueError):
                self.entries = {}

    @staticmethod
    def key(provider, text):
        return hashlib.sha256(
            (provider + "\x00" + text).encode("utf-8")).hexdigest()

    def get(self, provider, text):
        entry = self.entries.get(self.key(provider, text))
        return entry[1] if entry else None

    def put(self, provider, text, translation):
        self.entries[self.key(provider, text)] = [time.time(), translation]

    def save(self):
        if not self.path:
            return
        if len(self.entries) > self.max_entries:
            keep = sorted(self.entries.items(),
                          key=lambda kv: kv[1][0])[-self.max_entries:]
            self.entries = dict(keep)
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.entries, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass


def translate_texts(texts, provider, cache, email="", deepl_key="",
                    opener=_open, delay=0.15, sleep=time.sleep):
    """Cache-aware entry point. Returns {translations, provider,
    error?}; translations aligns with texts, None where a text
    could not be translated."""
    provider = "deepl" if provider == "deepl" else "mymemory"
    results = [None] * len(texts)
    todo, todo_slots = [], {}
    for i, text in enumerate(texts):
        text = (text or "").strip()
        if not text:
            results[i] = ""
            continue
        cached = cache.get(provider, text) if cache else None
        if cached is not None:
            results[i] = cached
        elif text in todo_slots:
            todo_slots[text].append(i)
        else:
            todo_slots[text] = [i]
            todo.append(text)
    error = None
    if todo:
        fresh, error = translate_uncached(
            todo, provider, email=email, deepl_key=deepl_key,
            opener=opener, delay=delay, sleep=sleep)
        changed = False
        for text, translation in zip(todo, fresh):
            if translation is None:
                continue
            for slot in todo_slots[text]:
                results[slot] = translation
            if cache:
                cache.put(provider, text, translation)
                changed = True
        if changed and cache:
            cache.save()
    out = {"translations": results, "provider": provider}
    if error:
        out["error"] = error
    return out
