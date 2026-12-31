"""Jimaku Overlay commands. Keybinds call:
  RunScript(script.jimakuoverlay,toggle)
  RunScript(script.jimakuoverlay,pick)
  RunScript(script.jimakuoverlay,delayplus)
  RunScript(script.jimakuoverlay,delayminus)
  RunScript(script.jimakuoverlay,restorekeymap)
  RunScript(script.jimakuoverlay,glosstest)
No argument opens a small menu.
"""
import os
import sys

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()
HOME = xbmcgui.Window(10000)


def notify(msg):
    xbmcgui.Dialog().notification("Jimaku Overlay", msg, xbmcgui.NOTIFICATION_INFO, 2000)


def restore_keymap():
    """Settings button: remove the optional keymap, restore stock binds.

    Kodi gives addons no uninstall hook, so this (or turning the
    install toggle off) is the way back before uninstalling.
    """
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import keymap_manager
    import xbmcvfs

    bundled = os.path.join(
        os.path.dirname(__file__), "resources", "keymaps", "jimaku-remote.xml"
    )
    keymaps_dir = xbmcvfs.translatePath("special://profile/keymaps/")
    state_path = os.path.join(
        xbmcvfs.translatePath(ADDON.getAddonInfo("profile")), "keymap_state.json"
    )
    try:
        result = keymap_manager.restore(bundled, keymaps_dir, state_path)
        if result["action"] == "unmanaged_different":
            if not xbmcgui.Dialog().yesno(
                "Jimaku Overlay",
                "jimaku-remote.xml differs from the bundled keymap and "
                "was not installed by the toggle. Remove it anyway?",
            ):
                return
            result = keymap_manager.restore(
                bundled, keymaps_dir, state_path, force=True
            )
    except Exception as exc:
        notify("Keymap restore failed: %s" % exc)
        return
    try:
        ADDON.setSettingBool("install_keymap", False)
    except Exception:
        pass
    if result.get("changed"):
        xbmc.executebuiltin("Action(reloadkeymaps)")
        if result.get("modified_backup"):
            notify(
                "Default keymap restored, edits kept in %s"
                % result["modified_backup"]
            )
        else:
            notify("Default keymap restored")
    else:
        notify("No Jimaku keymap installed")


def toggle():
    visible = HOME.getProperty("JimakuOverlay.Visible") == "1"
    HOME.setProperty("JimakuOverlay.Visible", "0" if visible else "1")
    if not HOME.getProperty("JimakuOverlay.File"):
        notify("No subtitle file picked yet")
    else:
        notify("Japanese overlay %s" % ("hidden" if visible else "shown"))


def _load_picked(path):
    HOME.setProperty("JimakuOverlay.File", path)
    HOME.setProperty("JimakuOverlay.Visible", "1")
    notify("Loaded %s" % path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])


def pick():
    """Source list first, then dated entries, newest first.

    Stream-addon cache folders carry hash-like names and Kodi's
    browser shows no timestamps, so each source lists entries with
    date, size, language hint, and first dialogue line. Empty
    sources stay listed with a no-files note so the layout is
    stable; selecting one says so and returns to the source list.
    """
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import picker
    import xbmcvfs

    profile = ADDON.getAddonInfo("profile")
    cr_root = ""
    for candidate in picker.CR_CACHE_CANDIDATES:
        translated = xbmcvfs.translatePath(candidate)
        if os.path.isdir(translated):
            cr_root = translated
            break
    folder_setting = ADDON.getSetting("subtitle_folder").strip()
    sources = [
        ("Jimaku downloads",
         xbmcvfs.translatePath(profile + "subs/")),
        ("Crunchyroll cache", cr_root),
        ("Subtitle folder",
         xbmcvfs.translatePath(folder_setting) if folder_setting else ""),
    ]
    scanned = [(label, picker.scan(root)) for label, root in sources]
    while True:
        choices = []
        for label, entries in scanned:
            if entries:
                choices.append("%s (%d)" % (label, len(entries)))
            else:
                choices.append("%s (no files)" % label)
        choices.append("Browse elsewhere")
        idx = xbmcgui.Dialog().select("Subtitle source", choices)
        if idx < 0:
            return
        if idx == len(choices) - 1:
            start = folder_setting or "special://home/"
            path = xbmcgui.Dialog().browse(
                1, "Pick Japanese subtitle file", "files",
                ".srt|.ass|.ssa|.vtt", False, False, start)
            if path:
                _load_picked(path)
            return
        label, entries = scanned[idx]
        if not entries:
            notify("No subtitle files in %s" % label)
            continue
        labels = [picker.entry_label(entry) for entry in entries]
        chosen = xbmcgui.Dialog().select(label, labels)
        if chosen < 0:
            continue
        entry = entries[chosen]
        if label == "Crunchyroll cache":
            # Copy out with a dated, prefixed name; cache folders
            # stay untouched and the copy survives cache expiry.
            import shutil

            dest_dir = xbmcvfs.translatePath(profile + "subs/")
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, picker.cache_copy_name(
                os.path.basename(entry["path"]), entry["mtime"],
                xbmc.getInfoLabel("VideoPlayer.TVShowTitle")
                or xbmc.getInfoLabel("VideoPlayer.Title"),
                xbmc.getInfoLabel("VideoPlayer.Season"),
                xbmc.getInfoLabel("VideoPlayer.Episode")))
            try:
                shutil.copyfile(entry["path"], dest)
                _load_picked(dest)
                return
            except OSError as exc:
                notify("Cache copy failed, loading original: %s" % exc)
        _load_picked(entry["path"])
        return


def nudge(step):
    try:
        delay = float(HOME.getProperty("JimakuOverlay.Delay") or 0)
    except ValueError:
        delay = 0.0
    delay = round(delay + step, 2)
    HOME.setProperty("JimakuOverlay.Delay", str(delay))
    notify("Overlay delay %+.2fs" % delay)


def _search_entries(jimaku, api_key, show, manual, season=None):
    """Entries for the detected show, asking only when needed.

    Silent search first; the keyboard opens only for a manual search
    or when the silent search finds nothing. Returns (entries, query)
    or (None, query) when the user backed out or the search failed.
    """
    query = jimaku.with_season(show, season)
    entries = None
    if query and not manual:
        try:
            entries = jimaku.search(api_key, query)
        except Exception as exc:
            notify("Jimaku search failed: %s" % exc)
            return None, query
    if entries:
        return entries, query
    # Zero results (or manual): confirm/edit the name, then re-search.
    kb = xbmc.Keyboard(show, "Jimaku search")
    kb.doModal()
    if not kb.isConfirmed() or not kb.getText().strip():
        return None, query
    query = kb.getText().strip()  # typed text as-is
    try:
        entries = jimaku.search(api_key, query)
    except Exception as exc:
        notify("Jimaku search failed: %s" % exc)
        return None, query
    return entries, query


def _save_and_load(name, data):
    """Apply the fetch-action setting: load, download, both, or ask.

    With no subtitle folder configured there is nowhere to download
    to, so load only and say so instead of asking.
    """
    import xbmcvfs

    folder = ADDON.getSetting("subtitle_folder").strip()
    try:
        action = ADDON.getSettingInt("fetch_action")
    except Exception:
        action = 0
    if not folder:
        action = 1
        notify("Loaded (set a subtitle folder to also download)")
    elif action == 0:
        idx = xbmcgui.Dialog().select(
            "Subtitle file",
            ["Load in overlay", "Download to subtitle folder", "Both"],
        )
        if idx < 0:
            return
        action = idx + 1
    dest = None
    if action in (2, 3):
        folder_path = xbmcvfs.translatePath(folder)
        os.makedirs(folder_path, exist_ok=True)
        dest = os.path.join(folder_path, name)
        with open(dest, "wb") as fh:
            fh.write(data)
    if action in (1, 3):
        if dest is None:
            dest_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile") + "subs/")
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, name)
            with open(dest, "wb") as fh:
                fh.write(data)
        HOME.setProperty("JimakuOverlay.File", dest)
        HOME.setProperty("JimakuOverlay.Visible", "1")
        notify("Loaded %s" % name)
    else:
        notify("Downloaded %s" % name)


def fetch(manual=False):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import jimaku

    api_key = ADDON.getSetting("api_key").strip()
    if not api_key:
        notify("Set Jimaku API key in addon settings")
        ADDON.openSettings()
        return
    show = xbmc.getInfoLabel("VideoPlayer.TVShowTitle") or xbmc.getInfoLabel("VideoPlayer.Title")
    episode = xbmc.getInfoLabel("VideoPlayer.Episode")
    season = xbmc.getInfoLabel("VideoPlayer.Season")
    entries, query = _search_entries(jimaku, api_key, show, manual, season)
    if entries is None:
        return
    if not entries:
        notify("No Jimaku entries for %s" % query)
        return
    entry = jimaku.pick_single(entries)
    if entry is None:
        idx = xbmcgui.Dialog().select(
            "Jimaku entry", [jimaku.entry_label(e) for e in entries[:25]])
        if idx < 0:
            return
        entry = entries[idx]
    try:
        ep = int(episode) if episode and episode.isdigit() else None
        file_list = jimaku.files(api_key, entry["id"], ep)
        if not file_list and ep:
            file_list = jimaku.files(api_key, entry["id"])
    except Exception as exc:
        notify("Jimaku file list failed: %s" % exc)
        return
    subs = jimaku.subtitle_files(file_list)
    if not subs:
        notify("No subtitle files in that entry")
        return
    chosen = jimaku.pick_single(subs)
    if chosen is None:
        idx = xbmcgui.Dialog().select("Subtitle file", [f["name"] for f in subs[:50]])
        if idx < 0:
            return
        chosen = subs[idx]
    try:
        data = jimaku.download(chosen["url"])
    except Exception as exc:
        notify("Download failed: %s" % exc)
        return
    import picker

    _save_and_load(
        picker.prefixed_name(
            chosen["name"].rsplit("/", 1)[-1], show, season, episode),
        data)


class CompanionDialog(xbmcgui.WindowDialog):
    """Static address dialog: QR code, short URL, and PIN.

    A Dialog().ok text box scrolls long URLs past reading speed;
    fixed labels and a scannable code do not.
    """

    def __init__(self, qr_path, short_url, pin, ip_url):
        super().__init__()
        self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, "",
                                              colorDiffuse="0xE6000000"))
        self.addControl(xbmcgui.ControlLabel(
            340, 60, 600, 40, "Phone companion", font="font45",
            textColor="0xFFFFFFFF", alignment=0x00000002))
        self.addControl(xbmcgui.ControlImage(490, 120, 300, 300, qr_path))
        lines = [
            "Scan the code, or open:",
            short_url,
            "PIN: %s" % pin if pin else "",
            "If the name does not resolve: %s" % ip_url,
            "Back to close",
        ]
        y = 440
        for line in lines:
            if not line:
                continue
            self.addControl(xbmcgui.ControlLabel(
                140, y, 1000, 36, line, font="font37",
                textColor="0xFFFFFFFF", alignment=0x00000002))
            y += 42

    def onAction(self, action):
        if action.getId() in (9, 10, 92):  # back / previous menu
            self.close()


def companion_address():
    token = HOME.getProperty("JimakuOverlay.CompanionToken")
    pin = HOME.getProperty("JimakuOverlay.CompanionPin")
    port = HOME.getProperty("JimakuOverlay.CompanionPort") or "8080"
    if not token:
        xbmcgui.Dialog().ok(
            "Jimaku Overlay",
            "Phone companion is off. Turn it on in addon settings, "
            "then open this menu again for the address.",
        )
        return
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import qr
    import xbmcvfs

    ip = xbmc.getInfoLabel("Network.IPAddress")
    full_url = "http://jimaku-companion.local:%s/?t=%s" % (port, token)
    short_url = "http://jimaku-companion.local:%s/" % port
    ip_url = "http://%s:%s/" % (ip, port)
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    os.makedirs(profile, exist_ok=True)
    qr_path = os.path.join(profile, "companion_qr.png")
    try:
        qr.write_png(qr.encode(full_url), qr_path, scale=10)
    except Exception:
        # QR is a convenience; short URL + PIN still work.
        qr_path = ""
    CompanionDialog(qr_path, short_url, pin, ip_url).doModal()


def gloss_test():
    """Menu action: check the JimakuGloss app API and, on success,
    tell the service to retry the gloss fetch for the loaded file."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import gloss as gloss_mod
    import time

    address = ADDON.getSetting("gloss_address").strip() or gloss_mod.DEFAULT_ADDRESS
    try:
        result = gloss_mod.health(address, timeout=3)
    except Exception as exc:
        notify("Gloss app not reachable at %s" % address)
        xbmc.log("[JimakuOverlay] gloss test failed at %s: %s"
                 % (address, exc), xbmc.LOGINFO)
        return
    HOME.setProperty("JimakuOverlay.GlossRetry", str(time.time()))
    notify("Gloss app OK, %s entries" % result.get("glossEntries", "?"))


def gloss_toggle():
    try:
        enabled = ADDON.getSettingBool("gloss_enabled")
    except Exception:
        enabled = True
    xbmc.log("[JimakuOverlay] gloss toggle requested, turning %s"
             % ("off" if enabled else "on"), xbmc.LOGINFO)
    ADDON.setSettingBool("gloss_enabled", not enabled)
    notify("Word gloss %s" % ("off" if enabled else "on"))


def menu():
    choices = [
        "Toggle Japanese overlay",
        "Fetch from Jimaku",
        "Fetch from Jimaku (manual search)",
        "Pick subtitle file",
        "Delay +0.25s",
        "Delay -0.25s",
        "Reset delay",
        "Phone companion address",
        "Toggle word gloss",
        "Test gloss app connection",
        "Check for addon updates",
        "Settings",
    ]
    idx = xbmcgui.Dialog().select("Jimaku Overlay", choices)
    if idx == 0:
        toggle()
    elif idx == 1:
        fetch()
    elif idx == 2:
        fetch(manual=True)
    elif idx == 3:
        pick()
    elif idx == 4:
        nudge(0.25)
    elif idx == 5:
        nudge(-0.25)
    elif idx == 6:
        HOME.setProperty("JimakuOverlay.Delay", "0")
        notify("Overlay delay reset")
    elif idx == 7:
        companion_address()
    elif idx == 8:
        gloss_toggle()
    elif idx == 9:
        gloss_test()
    elif idx == 10:
        xbmc.executebuiltin("UpdateAddonRepos")
        notify("Checking addon repositories for updates")
    elif idx == 11:
        ADDON.openSettings()


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "toggle":
        toggle()
    elif arg == "settings":
        ADDON.openSettings()
    elif arg == "fetch":
        fetch()
    elif arg == "fetchmanual":
        fetch(manual=True)
    elif arg == "pick":
        pick()
    elif arg == "delayplus":
        nudge(0.25)
    elif arg == "delayminus":
        nudge(-0.25)
    elif arg == "companion":
        companion_address()
    elif arg == "glosstest":
        gloss_test()
    elif arg == "restorekeymap":
        restore_keymap()
    else:
        menu()
