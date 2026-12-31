"""Subtitle-service entry point: appears in Kodi's subtitle download menu.

Search returns Jimaku files; choosing one downloads it and loads it into
the overlay instead of Kodi's subtitle engine, so it shows alongside the
native stream subtitles.
"""
import os
import sys
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
import jimaku  # noqa: E402
import picker  # noqa: E402

ADDON = xbmcaddon.Addon()
HOME = xbmcgui.Window(10000)
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1


def params():
    raw = sys.argv[2].lstrip("?") if len(sys.argv) > 2 else ""
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}


def cache_items():
    """Newest Crunchyroll cache subtitle files as service items.

    Addon code can read other addon folders, so stream subs the
    Crunchyroll addon already downloaded list here with date
    labels despite hash-like cache folder names. Selecting one
    copies it into the Jimaku downloads folder and loads the copy
    into the overlay; cache folders stay untouched.
    """
    for candidate in picker.CR_CACHE_CANDIDATES:
        root = xbmcvfs.translatePath(candidate)
        if os.path.isdir(root):
            break
    else:
        return []
    items = []
    for entry in picker.scan(root, limit=25):
        li = xbmcgui.ListItem(
            label=picker.entry_label(entry), label2="Crunchyroll cache")
        li.setArt({"icon": "ja", "thumb": "ja"})
        li.setProperty("sync", "false")
        li.setProperty("hearing_imp", "false")
        url = "plugin://script.jimakuoverlay/?" + urllib.parse.urlencode(
            {"action": "cacheload", "path": entry["path"],
             "mtime": entry["mtime"]})
        items.append((url, li, False))
    return items


def search(p):
    api_key = ADDON.getSetting("api_key").strip()
    cached = cache_items()
    if not api_key:
        if cached:
            xbmcplugin.addDirectoryItems(HANDLE, cached)
        else:
            xbmcgui.Dialog().notification("Jimaku Overlay", "Set Jimaku API key in addon settings")
        xbmcplugin.endOfDirectory(HANDLE)
        return
    # Kodi's manualsearch already asked the user for a name: use it
    # as-is. The silent path gets the detected title plus season,
    # since Jimaku entries are often per-season.
    if p.get("searchstring"):
        query = p["searchstring"]
    else:
        query = jimaku.with_season(
            p.get("tvshow") or p.get("title") or "", p.get("season"))
    episode = p.get("episode")
    try:
        entries = jimaku.search(api_key, query)
    except Exception as exc:
        xbmc.log("[JimakuOverlay] search failed: %s" % exc, xbmc.LOGERROR)
        if cached:
            xbmcplugin.addDirectoryItems(HANDLE, cached)
        xbmcplugin.endOfDirectory(HANDLE)
        return
    items = list(cached)
    # One matching entry: list its files only. Several: Kodi's list
    # is the picker, so show files from the top few as before.
    for entry in entries[:1] if jimaku.pick_single(entries) else entries[:5]:
        try:
            ep = int(episode) if episode and str(episode).isdigit() else None
            file_list = jimaku.files(api_key, entry["id"], ep)
            if not file_list and ep:
                file_list = jimaku.files(api_key, entry["id"])
        except Exception:
            continue
        for f in jimaku.subtitle_files(file_list):
            name = f.get("name", "")
            li = xbmcgui.ListItem(label=name, label2=jimaku.entry_label(entry))
            li.setArt({"icon": "ja", "thumb": "ja"})
            li.setProperty("sync", "false")
            li.setProperty("hearing_imp", "false")
            li.setProperty("language", "ja")
            url = "plugin://script.jimakuoverlay/?" + urllib.parse.urlencode(
                {"action": "download", "url": f.get("url", ""), "name": name}
            )
            items.append((url, li, False))
    xbmcplugin.addDirectoryItems(HANDLE, items[:75])
    xbmcplugin.endOfDirectory(HANDLE)


def cacheload(p):
    """Copy a Crunchyroll cache file out and load the copy."""
    import shutil

    path = p.get("path", "")
    try:
        mtime = float(p.get("mtime") or os.path.getmtime(path))
    except (TypeError, ValueError, OSError):
        mtime = 0
    name = picker.cache_copy_name(
        os.path.basename(path), mtime,
        xbmc.getInfoLabel("VideoPlayer.TVShowTitle")
        or xbmc.getInfoLabel("VideoPlayer.Title"),
        xbmc.getInfoLabel("VideoPlayer.Season"),
        xbmc.getInfoLabel("VideoPlayer.Episode"))
    dest_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile") + "subs/")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, name)
    try:
        shutil.copyfile(path, dest)
    except OSError as exc:
        xbmcgui.Dialog().notification(
            "Jimaku Overlay", "Cache copy failed: %s" % exc)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    HOME.setProperty("JimakuOverlay.File", dest)
    HOME.setProperty("JimakuOverlay.Visible", "1")
    xbmcgui.Dialog().notification("Jimaku Overlay", "Loaded %s" % name)
    xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


def download(p):
    name = picker.prefixed_name(
        p.get("name", "subtitle.srt").rsplit("/", 1)[-1],
        xbmc.getInfoLabel("VideoPlayer.TVShowTitle")
        or xbmc.getInfoLabel("VideoPlayer.Title"),
        xbmc.getInfoLabel("VideoPlayer.Season"),
        xbmc.getInfoLabel("VideoPlayer.Episode"))
    try:
        data = jimaku.download(p.get("url", ""))
    except Exception as exc:
        xbmcgui.Dialog().notification("Jimaku Overlay", "Download failed: %s" % exc)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    dest_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile") + "subs/")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, name)
    with open(dest, "wb") as fh:
        fh.write(data)
    # Keep a copy in the configured subtitle folder when one is set;
    # loading into the overlay happens either way, no extra clicks.
    folder = ADDON.getSetting("subtitle_folder").strip()
    if folder:
        try:
            folder = xbmcvfs.translatePath(folder)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(data)
        except Exception as exc:
            xbmc.log("[JimakuOverlay] subtitle folder copy failed: %s" % exc,
                     xbmc.LOGERROR)
    HOME.setProperty("JimakuOverlay.File", dest)
    HOME.setProperty("JimakuOverlay.Visible", "1")
    xbmcgui.Dialog().notification("Jimaku Overlay", "Loaded %s" % name)
    xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == "__main__":
    p = params()
    action = p.get("action", "")
    if action in ("search", "manualsearch"):
        search(p)
    elif action == "download":
        download(p)
    elif action == "cacheload":
        cacheload(p)
    else:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
