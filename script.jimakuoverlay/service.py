"""Jimaku Overlay service: draws the current JP cue as a UI label.

State lives in Home window properties so default.py (keybinds, menu)
and this service stay in sync without IPC:
  JimakuOverlay.File     path of the subtitle file to show
  JimakuOverlay.Visible  "1" or "0"
  JimakuOverlay.Delay    seconds, float, added to playback position

The remote keymap is optional and off by default. It is installed only
when the user turns the setting on, and turning it off restores the
previous keymap file or stock binds. See keymap_manager.
"""
import os
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
from cues import parse, cue_at, cue_index_at  # noqa: E402
import companion as companion_mod  # noqa: E402
import mdns as mdns_mod  # noqa: E402
import keymap_manager  # noqa: E402

ADDON = xbmcaddon.Addon()
HOME = xbmcgui.Window(10000)

# Estuary Arial fontset names. An invented name (font30) falls back to
# a smaller default, so only names the skin defines belong here.
FONT_SIZES = {0: ("font37", 100), 1: ("font45", 124), 2: ("font60", 164)}


def log(msg):
    xbmc.log("[JimakuOverlay] %s" % msg, xbmc.LOGINFO)


def notify(msg):
    xbmcgui.Dialog().notification(
        "Jimaku Overlay", msg, xbmcgui.NOTIFICATION_INFO, 4000
    )


def setting_bool(key, default=False):
    try:
        return ADDON.getSettingBool(key)
    except Exception:
        return default


def setting_int(key, default=0):
    try:
        return ADDON.getSettingInt(key)
    except Exception:
        return default


def keymap_paths():
    bundled = os.path.join(
        os.path.dirname(__file__), "resources", "keymaps", "jimaku-remote.xml"
    )
    keymaps_dir = xbmcvfs.translatePath("special://profile/keymaps/")
    state_path = os.path.join(
        xbmcvfs.translatePath(ADDON.getAddonInfo("profile")), "keymap_state.json"
    )
    return bundled, keymaps_dir, state_path


class Overlay:
    """Label added straight onto the fullscreen-video window (12005).
    A WindowDialog would take remote focus and freeze playback input
    until dismissed; controls on the video window do not."""

    def __init__(self):
        self.window = xbmcgui.Window(12005)
        self.font, height = FONT_SIZES.get(setting_int("font_size", 1), FONT_SIZES[1])
        self.shadow = setting_bool("drop_shadow", True)
        # Position values: 0 top, 1 bottom (pre-0.5.0 meanings, kept
        # so saved settings survive), 2 center (default for new
        # installs).
        position = setting_int("position", 2)
        if position == 0:
            y = 28
        elif position == 1:
            y = 720 - 28 - height
        else:
            y = (720 - height) // 2
        self.panel = xbmcgui.ControlImage(
            64, y - 8, 1152, height + 16, "", colorDiffuse="0xAA000000"
        )
        # Kodi's built-in label shadow is a faint one-pixel offset and
        # disappears against the backing panel, so the drop shadow is
        # a second black label offset behind the main one.
        self.shadow_label = xbmcgui.ControlLabel(
            83, y + 3, 1120, height, "",
            font=self.font, textColor="0xFF000000",
            alignment=0x00000002 | 0x00000004,
        )
        self.label = xbmcgui.ControlLabel(
            80, y, 1120, height, "",
            font=self.font, textColor="0xFFFFFFFF",
            alignment=0x00000002 | 0x00000004,
        )
        self.window.addControls([self.panel, self.shadow_label, self.label])
        self.panel.setVisible(False)
        self.shadow_label.setVisible(False)
        self.label.setVisible(False)
        self._text = None
        self._shown = False
        self._visible = False

    def _set_visible(self, visible):
        if visible == self._visible:
            return
        self._visible = visible
        self.panel.setVisible(visible)
        self.shadow_label.setVisible(visible and self.shadow)
        self.label.setVisible(visible)

    def show(self):
        self._shown = True
        if self._text:
            self._set_visible(True)

    def close(self):
        self._shown = False
        self._set_visible(False)

    def destroy(self):
        self.close()
        try:
            self.window.removeControls(
                [self.panel, self.shadow_label, self.label]
            )
        except Exception:
            pass

    def set_text(self, text):
        if text != self._text:
            self._text = text
            self.shadow_label.setLabel(
                text, font=self.font, textColor="0xFF000000"
            )
            self.label.setLabel(
                text, font=self.font, textColor="0xFFFFFFFF"
            )
        self._set_visible(bool(text) and self._shown)


def load_cues(path):
    try:
        with xbmcvfs.File(path) as fh:
            raw = fh.readBytes()
    except Exception as exc:
        log("cannot read %s: %s" % (path, exc))
        return []
    for enc in ("utf-8-sig", "utf-8", "cp932", "shift_jis"):
        try:
            content = raw.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        content = raw.decode("utf-8", errors="replace")
    cues = parse(content, path)
    log("loaded %d cues from %s" % (len(cues), path))
    return cues


def apply_keymap_setting(enabled):
    """Act on a keymap toggle transition. Off only restores when this
    addon manages the installed file, so an upgrade with the setting
    at its default off leaves an existing keymap copy untouched."""
    bundled, keymaps_dir, state_path = keymap_paths()
    try:
        if enabled:
            result = keymap_manager.install(bundled, keymaps_dir, state_path)
            if result.get("changed"):
                xbmc.executebuiltin("Action(reloadkeymaps)")
                notify("Remote keymap installed")
            log("keymap install: %s" % result)
        else:
            if keymap_manager.load_state(state_path) is None:
                return
            result = keymap_manager.restore(bundled, keymaps_dir, state_path)
            if result.get("changed"):
                xbmc.executebuiltin("Action(reloadkeymaps)")
                if result.get("modified_backup"):
                    notify(
                        "Default keymap restored, edits kept in %s"
                        % result["modified_backup"]
                    )
                else:
                    notify("Default keymap restored")
            log("keymap restore: %s" % result)
    except Exception as exc:
        log("keymap setting failed: %s" % exc)
        notify("Keymap change failed, see log")


def install_font():
    """Estuary's default font has no Japanese glyphs, so overlay text
    renders as blocks. Ship a lightweight JP font as arial.ttf in
    Kodi's media/Fonts and switch the skin fontset to Arial based,
    which maps the same font names onto it."""
    src = os.path.join(os.path.dirname(__file__), "resources", "fonts", "MPLUS1p-Regular.ttf")
    dest_dir = xbmcvfs.translatePath("special://home/media/Fonts/")
    dest = os.path.join(dest_dir, "arial.ttf")
    try:
        with open(src, "rb") as fh:
            bundled = fh.read()
        current = None
        if os.path.exists(dest):
            with open(dest, "rb") as fh:
                current = fh.read()
        if current != bundled:
            os.makedirs(dest_dir, exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(bundled)
            log("JP font installed to %s" % dest)
            xbmcgui.Dialog().notification(
                "Jimaku Overlay", "Japanese font installed, restart Kodi", xbmcgui.NOTIFICATION_INFO, 5000
            )
        import json as _json
        xbmc.executeJSONRPC(_json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "Settings.SetSettingValue",
            "params": {"setting": "lookandfeel.font", "value": "Arial"},
        }))
    except Exception as exc:
        log("font install failed: %s" % exc)


# Shared with the phone companion thread. The service loop is the
# only writer; the HTTP handlers only read these and set HOME
# properties, which the loop already watches.
SHARED = {"cues": [], "revision": "", "path": None}


def companion_callbacks(player):
    def get_state():
        try:
            delay = float(HOME.getProperty("JimakuOverlay.Delay") or 0)
        except ValueError:
            delay = 0.0
        playing = player.isPlayingVideo()
        try:
            when = player.getTime() if playing else 0
            total = player.getTotalTime() if playing else 0
        except Exception:
            when, total = 0, 0
        path = SHARED["path"] or ""
        return {
            "playing": playing,
            "paused": xbmc.getCondVisibility("Player.Paused"),
            "time": when,
            "total": total,
            "delay": delay,
            "visible": HOME.getProperty("JimakuOverlay.Visible") == "1",
            "file": path.rsplit("/", 1)[-1] if path else "",
            "revision": SHARED["revision"],
            "cue_index": cue_index_at(SHARED["cues"], when + delay),
            "show": xbmc.getInfoLabel("VideoPlayer.TVShowTitle"),
            "title": xbmc.getInfoLabel("VideoPlayer.Title"),
            "episode": xbmc.getInfoLabel("VideoPlayer.Episode"),
            "season": xbmc.getInfoLabel("VideoPlayer.Season"),
        }

    def adjust_delay(delta):
        try:
            delay = float(HOME.getProperty("JimakuOverlay.Delay") or 0)
        except ValueError:
            delay = 0.0
        HOME.setProperty("JimakuOverlay.Delay", str(round(delay + delta, 2)))

    def load_downloaded(name, data):
        dest_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile") + "subs/")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, name)
        with open(dest, "wb") as fh:
            fh.write(data)
        folder = ADDON.getSetting("subtitle_folder").strip()
        if folder:
            try:
                folder = xbmcvfs.translatePath(folder)
                os.makedirs(folder, exist_ok=True)
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(data)
            except Exception as exc:
                log("subtitle folder copy failed: %s" % exc)
        HOME.setProperty("JimakuOverlay.File", dest)
        HOME.setProperty("JimakuOverlay.Visible", "1")
        notify("Loaded %s" % name)
        return dest

    return {
        "get_state": get_state,
        "get_cues": lambda: (SHARED["revision"], SHARED["cues"]),
        "adjust_delay": adjust_delay,
        "set_visible": lambda v: HOME.setProperty(
            "JimakuOverlay.Visible", "1" if v else "0"),
        "toggle_pause": lambda: player.pause(),
        "load_downloaded": load_downloaded,
        "api_key": lambda: ADDON.getSetting("api_key").strip(),
        "translate_config": lambda: {
            "provider": "deepl" if setting_int("translate_provider", 0) == 1
                        else "mymemory",
            "email": ADDON.getSetting("mymemory_email").strip(),
            "deepl_key": ADDON.getSetting("deepl_api_key").strip(),
        },
    }


def start_companion(player):
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    token = companion_mod.load_or_create_token(profile)
    HOME.setProperty("JimakuOverlay.CompanionToken", token)
    pin = companion_mod.load_or_create_pin(profile)
    HOME.setProperty("JimakuOverlay.CompanionPin", pin)
    port = setting_int("companion_port", 8080) or 8080
    HOME.setProperty("JimakuOverlay.CompanionPort", str(port))
    server = companion_mod.Companion(
        port, token, companion_callbacks(player), log, pin=pin,
        profile_dir=profile)
    server.start()
    responder = None
    try:
        responder = mdns_mod.Responder(
            lambda: xbmc.getInfoLabel("Network.IPAddress"), port, log)
        responder.start()
    except Exception as exc:
        # mDNS is a convenience; the IP address still works.
        log("mDNS responder failed, IP address only: %s" % exc)
        responder = None
    return (server, responder)


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.settings_changed = False

    def onSettingsChanged(self):
        self.settings_changed = True


def main():
    install_font()
    monitor = Monitor()
    player = xbmc.Player()
    overlay = Overlay()
    overlay.set_text("")
    shown = False
    cues = []
    loaded_path = None
    keymap_enabled = setting_bool("install_keymap", False)
    if keymap_enabled:
        # The user turned this on at some point, possibly while the
        # addon was disabled. Ensure the file is actually installed.
        # The default-off path deliberately touches nothing.
        apply_keymap_setting(True)
    if not HOME.getProperty("JimakuOverlay.Visible"):
        HOME.setProperty("JimakuOverlay.Visible", "0" if setting_bool("start_hidden") else "1")
    companion_server = None
    last_when = None
    last_update_check = 0
    companion_enabled = setting_bool("companion_enabled", False)
    if companion_enabled:
        try:
            companion_server = start_companion(player)
        except Exception as exc:
            log("phone companion failed to start: %s" % exc)
            notify("Phone companion failed, see log")
    log("service started")
    while not monitor.abortRequested():
        if monitor.waitForAbort(0.1):
            break
        if monitor.settings_changed:
            monitor.settings_changed = False
            new_companion_enabled = setting_bool("companion_enabled", False)
            if new_companion_enabled != companion_enabled:
                companion_enabled = new_companion_enabled
                try:
                    if companion_enabled and companion_server is None:
                        companion_server = start_companion(player)
                        notify("Phone companion on, see addon menu for address")
                    elif not companion_enabled and companion_server is not None:
                        for part in companion_server:
                            if part is not None:
                                part.stop()
                        companion_server = None
                except Exception as exc:
                    log("phone companion toggle failed: %s" % exc)
                    notify("Phone companion failed, see log")
            new_keymap_enabled = setting_bool("install_keymap", False)
            if new_keymap_enabled != keymap_enabled:
                keymap_enabled = new_keymap_enabled
                apply_keymap_setting(keymap_enabled)
            # Rebuild the label so size, shadow, and position apply
            # without a Kodi restart.
            text = overlay._text
            was_shown = shown
            overlay.destroy()
            overlay = Overlay()
            overlay._shown = was_shown
            if text:
                overlay.set_text(text)
        path = HOME.getProperty("JimakuOverlay.File")
        if path != loaded_path:
            loaded_path = path
            last_when = None
            cues = load_cues(path) if path else []
            SHARED["cues"] = cues
            SHARED["path"] = path
            SHARED["revision"] = "%s|%d" % (path or "", len(cues))
        # Kodi only checks repositories about once a day on its own.
        # Trigger its forced check on startup and every six hours
        # while idle, so updates land without a manual check. Never
        # during playback: an update restarts this service.
        if (setting_bool("auto_update_check", True)
                and time.time() - last_update_check > 6 * 3600
                and not player.isPlayingVideo()):
            last_update_check = time.time()
            log("triggering Kodi addon repository update check")
            xbmc.executebuiltin("UpdateAddonRepos")
        visible = HOME.getProperty("JimakuOverlay.Visible") == "1"
        playing = player.isPlayingVideo()
        fullscreen = xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")
        want = bool(visible and playing and fullscreen and cues)
        if want and not shown:
            overlay.show()
            shown = True
        elif not want and shown:
            overlay.close()
            shown = False
        if shown:
            try:
                delay = float(HOME.getProperty("JimakuOverlay.Delay") or 0)
            except ValueError:
                delay = 0.0
            try:
                when = player.getTime() + delay
            except Exception:
                when = 0
            # Streamed playback time can jitter backward across a cue
            # boundary, flashing the previous cue. Ignore small
            # backward steps; a real seek back is larger than this.
            if last_when is not None and 0 < last_when - when < 1.0:
                when = last_when
            last_when = when
            overlay.set_text(cue_at(cues, when))
    if companion_server is not None:
        for part in companion_server:
            if part is not None:
                part.stop()
    if shown:
        overlay.close()
    log("service stopped")


if __name__ == "__main__":
    main()
