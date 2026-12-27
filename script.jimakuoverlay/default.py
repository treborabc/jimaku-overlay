"""Jimaku Overlay commands. Keybinds call:
  RunScript(script.jimakuoverlay,toggle)
  RunScript(script.jimakuoverlay,pick)
  RunScript(script.jimakuoverlay,delayplus)
  RunScript(script.jimakuoverlay,delayminus)
  RunScript(script.jimakuoverlay,restorekeymap)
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


def pick():
    start = ADDON.getSetting("subtitle_folder") or "special://home/"
    path = xbmcgui.Dialog().browse(
        1, "Pick Japanese subtitle file", "files", ".srt|.ass|.ssa", False, False, start
    )
    if path:
        HOME.setProperty("JimakuOverlay.File", path)
        HOME.setProperty("JimakuOverlay.Visible", "1")
        notify("Loaded %s" % path.rsplit("/", 1)[-1])


def nudge(step):
    try:
        delay = float(HOME.getProperty("JimakuOverlay.Delay") or 0)
    except ValueError:
        delay = 0.0
    delay = round(delay + step, 2)
    HOME.setProperty("JimakuOverlay.Delay", str(delay))
    notify("Overlay delay %+.2fs" % delay)


def fetch():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
    import jimaku
    import xbmcvfs
    api_key = ADDON.getSetting("api_key").strip()
    if not api_key:
        notify("Set Jimaku API key in addon settings")
        ADDON.openSettings()
        return
    show = xbmc.getInfoLabel("VideoPlayer.TVShowTitle") or xbmc.getInfoLabel("VideoPlayer.Title")
    episode = xbmc.getInfoLabel("VideoPlayer.Episode")
    kb = xbmc.Keyboard(show, "Jimaku search")
    kb.doModal()
    if not kb.isConfirmed() or not kb.getText().strip():
        return
    query = kb.getText().strip()
    try:
        entries = jimaku.search(api_key, query)
    except Exception as exc:
        notify("Jimaku search failed: %s" % exc)
        return
    if not entries:
        notify("No Jimaku entries for %s" % query)
        return
    idx = xbmcgui.Dialog().select("Jimaku entry", [jimaku.entry_label(e) for e in entries[:25]])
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
    subs = [f for f in file_list if f.get("name", "").lower().endswith((".srt", ".ass", ".ssa"))]
    if not subs:
        notify("No subtitle files in that entry")
        return
    # Japanese-tagged first, then by name.
    subs.sort(key=lambda f: (0 if "jpn" in f["name"].lower() or "[ja" in f["name"].lower() else 1, f["name"].lower()))
    idx = xbmcgui.Dialog().select("Subtitle file", [f["name"] for f in subs[:50]])
    if idx < 0:
        return
    chosen = subs[idx]
    try:
        data = jimaku.download(chosen["url"])
    except Exception as exc:
        notify("Download failed: %s" % exc)
        return
    dest_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile") + "subs/")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, chosen["name"].rsplit("/", 1)[-1])
    with open(dest, "wb") as fh:
        fh.write(data)
    HOME.setProperty("JimakuOverlay.File", dest)
    HOME.setProperty("JimakuOverlay.Visible", "1")
    notify("Loaded %s" % chosen["name"])


def companion_address():
    token = HOME.getProperty("JimakuOverlay.CompanionToken")
    port = HOME.getProperty("JimakuOverlay.CompanionPort") or "8080"
    if not token:
        xbmcgui.Dialog().ok(
            "Jimaku Overlay",
            "Phone companion is off. Turn it on in addon settings, "
            "then open this menu again for the address.",
        )
        return
    ip = xbmc.getInfoLabel("Network.IPAddress")
    xbmcgui.Dialog().ok(
        "Jimaku Overlay",
        "Open this on your phone (same Wi-Fi):\n\n"
        "http://jimaku-companion.local:%s/?t=%s\n\n"
        "If the name does not resolve, use the IP:\n"
        "http://%s:%s/?t=%s" % (port, token, ip, port, token),
    )


def menu():
    choices = [
        "Toggle Japanese overlay",
        "Fetch from Jimaku",
        "Pick subtitle file",
        "Delay +0.25s",
        "Delay -0.25s",
        "Reset delay",
        "Phone companion address",
        "Settings",
    ]
    idx = xbmcgui.Dialog().select("Jimaku Overlay", choices)
    if idx == 0:
        toggle()
    elif idx == 1:
        fetch()
    elif idx == 2:
        pick()
    elif idx == 3:
        nudge(0.25)
    elif idx == 4:
        nudge(-0.25)
    elif idx == 5:
        HOME.setProperty("JimakuOverlay.Delay", "0")
        notify("Overlay delay reset")
    elif idx == 6:
        companion_address()
    elif idx == 7:
        ADDON.openSettings()


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "toggle":
        toggle()
    elif arg == "settings":
        ADDON.openSettings()
    elif arg == "fetch":
        fetch()
    elif arg == "pick":
        pick()
    elif arg == "delayplus":
        nudge(0.25)
    elif arg == "delayminus":
        nudge(-0.25)
    elif arg == "companion":
        companion_address()
    elif arg == "restorekeymap":
        restore_keymap()
    else:
        menu()
