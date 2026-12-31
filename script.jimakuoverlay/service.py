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
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "resources", "lib"))
from cues import parse, cue_index_at  # noqa: E402
import companion as companion_mod  # noqa: E402
import mdns as mdns_mod  # noqa: E402
import keymap_manager  # noqa: E402
import gloss as gloss_mod  # noqa: E402
import picker as picker_mod  # noqa: E402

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


# Gloss column metrics per text-size setting: Japanese font, rough
# full-width glyph width, Japanese row height. Furigana and gloss use
# font27 at every size; only the Japanese token scales.
GLOSS_METRICS = {0: ("font37", 34, 52), 1: ("font45", 42, 64),
                 2: ("font60", 56, 84)}
GLOSS_ACCENT = "0xFF33D6B5"
MAX_GLOSS_TOKENS = 24
# New label cells created per poll at most. Creating a full pool
# (24 cells, 96 controls) inside one poll iteration can stall the
# box; chunking spreads creation across a few polls instead.
MAX_NEW_CELLS_PER_RENDER = 6


class Overlay:
    """Labels added straight onto the fullscreen-video window
    (12005). A WindowDialog would take remote focus and freeze
    playback input until dismissed; controls on the video window
    do not. Plain mode is one centered label; gloss mode is a pool
    of token columns (furigana, Japanese, English gloss) reused
    across cues."""

    def __init__(self):
        self.window = xbmcgui.Window(12005)
        size = setting_int("font_size", 1)
        self.font, height = FONT_SIZES.get(size, FONT_SIZES[1])
        self.jp_font, self.jp_char, self.jp_height = GLOSS_METRICS.get(
            size, GLOSS_METRICS[1])
        self.shadow = setting_bool("drop_shadow", True)
        self.backing_opacity = max(
            0, min(100, setting_int("backing_opacity", 67)))
        self.gloss_above = setting_int("gloss_layout", 0) == 1
        self.furigana = setting_bool("gloss_furigana", True)
        # Position values: 0 top, 1 bottom (pre-0.5.0 meanings, kept
        # so saved settings survive), 2 center (default for new
        # installs).
        self.position = setting_int("position", 2)
        if self.position == 0:
            y = 28
        elif self.position == 1:
            y = 720 - 28 - height
        else:
            y = (720 - height) // 2
        self.plain_y = y
        self.plain_height = height
        self.panel = xbmcgui.ControlImage(
            64, y - 8, 1152, height + 16, "",
            colorDiffuse=gloss_mod.backing_color(self.backing_opacity)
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
        self._mode = "plain"
        self._cells = []  # pooled gloss column labels
        self._gloss_key = None
        self._highlight = None
        self._gloss_complete = True
        self._gloss_logged = False

    # -- visibility -------------------------------------------------
    def _apply_visibility(self):
        visible = self._visible
        self.panel.setVisible(visible and self.backing_opacity > 0)
        plain = visible and self._mode == "plain"
        self.shadow_label.setVisible(plain and self.shadow)
        self.label.setVisible(plain)
        for cell in self._cells:
            cell_visible = visible and self._mode == "gloss" and cell["used"]
            cell["furi"].setVisible(cell_visible and self.furigana)
            cell["shadow"].setVisible(cell_visible and self.shadow)
            cell["jp"].setVisible(cell_visible)
            cell["gloss"].setVisible(cell_visible)

    def _set_visible(self, visible):
        if visible == self._visible:
            return
        self._visible = visible
        self._apply_visibility()

    def show(self):
        self._shown = True
        if self._text or self._mode == "gloss":
            self._set_visible(True)

    def close(self):
        self._shown = False
        self._set_visible(False)

    def destroy(self):
        self.close()
        controls = [self.panel, self.shadow_label, self.label]
        for cell in self._cells:
            controls.extend([cell["furi"], cell["shadow"],
                             cell["jp"], cell["gloss"]])
        try:
            self.window.removeControls(controls)
        except Exception:
            pass

    # -- plain mode -------------------------------------------------
    def to_plain(self):
        """Drop gloss columns immediately, without touching the
        label pool. Used when gloss is toggled off so the change
        lands in the same poll instead of after a fetch or rebuild."""
        self._mode = "plain"
        self._gloss_key = None
        self._highlight = None
        for cell in self._cells:
            cell["used"] = False
        self.panel.setPosition(64, self.plain_y - 8)
        self.panel.setWidth(1152)
        self.panel.setHeight(self.plain_height + 16)
        self._apply_visibility()
        self._set_visible(bool(self._text) and self._shown)

    def set_text(self, text):
        if self._mode != "plain":
            self._mode = "plain"
            self._gloss_key = None
            self._highlight = None
            self.panel.setPosition(64, self.plain_y - 8)
            self.panel.setWidth(1152)
            self.panel.setHeight(self.plain_height + 16)
            self._apply_visibility()
        if text != self._text:
            self._text = text
            self.shadow_label.setLabel(
                text, font=self.font, textColor="0xFF000000"
            )
            self.label.setLabel(
                text, font=self.font, textColor="0xFFFFFFFF"
            )
        self._set_visible(bool(text) and self._shown)

    # -- gloss mode -------------------------------------------------
    def _cell(self, index):
        while len(self._cells) <= index:
            cell = {
                "furi": xbmcgui.ControlLabel(
                    0, 0, 10, 28, "", font="font27",
                    textColor="0xFFD8E6F2", alignment=0x00000002),
                "shadow": xbmcgui.ControlLabel(
                    0, 0, 10, self.jp_height, "", font=self.jp_font,
                    textColor="0xFF000000", alignment=0x00000002),
                "jp": xbmcgui.ControlLabel(
                    0, 0, 10, self.jp_height, "", font=self.jp_font,
                    textColor="0xFFFFFFFF", alignment=0x00000002),
                "gloss": xbmcgui.ControlLabel(
                    0, 0, 10, 30, "", font="font27",
                    textColor="0xFFBDD3E6", alignment=0x00000002),
                "used": False, "state": {},
            }
            self.window.addControls(
                [cell["furi"], cell["shadow"], cell["jp"], cell["gloss"]])
            for control in (cell["furi"], cell["shadow"],
                            cell["jp"], cell["gloss"]):
                control.setVisible(False)
            self._cells.append(cell)
        return self._cells[index]

    def _update(self, cell, part, x, y, width, text, font, color):
        state = (x, y, width, text, color)
        if cell["state"].get(part) == state:
            return
        cell["state"][part] = state
        control = cell[part]
        control.setPosition(x, y)
        control.setWidth(width)
        control.setLabel(text, font=font, textColor=color)

    def set_gloss(self, tokens, highlight):
        """Render token columns. `highlight` is the karaoke token
        index, or -1 for no highlight. Labels only change when
        their text, geometry, or color actually changes, so the
        poll loop does not force redraws."""
        tokens = tokens[:MAX_GLOSS_TOKENS]
        key = id(tokens)
        if (self._mode == "gloss" and key == self._gloss_key
                and self._gloss_complete):
            if highlight != self._highlight:
                self._recolor(tokens, highlight)
            self._set_visible(self._shown)
            return
        self._mode = "gloss"
        self._text = None
        self._gloss_key = key
        # Cap tokens to cells that exist plus a small chunk of new
        # ones; remaining tokens appear over the next polls as the
        # pool grows, instead of creating every control at once.
        cell_cap = len(self._cells) + MAX_NEW_CELLS_PER_RENDER
        self._gloss_complete = len(tokens) <= cell_cap
        tokens = tokens[:cell_cap]
        if not self._gloss_logged:
            self._gloss_logged = True
            log("first gloss render, %d tokens, pool %d cells"
                % (len(tokens), len(self._cells)))
        rows = gloss_mod.layout_rows(
            tokens, 1120, self.jp_char, 13, furigana=self.furigana)
        furi_h = 28 if self.furigana else 0
        row_h = furi_h + self.jp_height + 30
        block_h = row_h * len(rows) + 8 * max(0, len(rows) - 1)
        if self.position == 0:
            block_y = 20
        elif self.position == 1:
            block_y = 720 - 20 - block_h
        else:
            block_y = (720 - block_h) // 2
        self.panel.setPosition(64, block_y - 8)
        self.panel.setWidth(1152)
        self.panel.setHeight(block_h + 16)
        cell_index = 0
        for row_number, (row_width, cells) in enumerate(rows):
            row_x = 80 + (1120 - row_width) // 2
            row_y = block_y + row_number * (row_h + 8)
            if self.gloss_above:
                gloss_y, furi_y = row_y, row_y + 30
                jp_y = furi_y + furi_h
            else:
                furi_y, jp_y = row_y, row_y + furi_h
                gloss_y = jp_y + self.jp_height
            for token_index, x, width in cells:
                token = tokens[token_index]
                cell = self._cell(cell_index)
                cell["used"] = True
                cell["token_index"] = token_index
                cx = row_x + x
                surface = token.get("surface") or ""
                reading = token.get("reading") or ""
                furi_text = reading if reading != surface else ""
                jp_color = (GLOSS_ACCENT if token_index == highlight
                            else "0xFFFFFFFF")
                self._update(cell, "furi", cx, furi_y, int(width),
                             furi_text, "font27", "0xFFD8E6F2")
                self._update(cell, "shadow", cx + 3, jp_y + 3,
                             int(width), surface, self.jp_font,
                             "0xFF000000")
                self._update(cell, "jp", cx, jp_y, int(width),
                             surface, self.jp_font, jp_color)
                self._update(cell, "gloss", cx, gloss_y, int(width),
                             token.get("gloss") or "", "font27",
                             "0xFFBDD3E6")
                cell_index += 1
        for cell in self._cells[cell_index:]:
            cell["used"] = False
        self._highlight = highlight
        self._apply_visibility()
        self._set_visible(self._shown)

    def _recolor(self, tokens, highlight):
        for cell in self._cells:
            if not cell["used"]:
                continue
            token_index = cell.get("token_index")
            color = (GLOSS_ACCENT if token_index == highlight
                     else "0xFFFFFFFF")
            state = cell["state"].get("jp")
            if state and state[4] != color:
                x, y, width, text, _old = state
                self._update(cell, "jp", x, y, width, text,
                             self.jp_font, color)
        self._highlight = highlight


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
SHARED = {"cues": [], "revision": "", "path": None, "gloss": None}


# Word-gloss state. The fetch runs on a background thread so a slow
# or absent JimakuGloss app never stalls the playback poll loop;
# plain rendering continues until token data lands, and stays if
# the API is unreachable. One log line per failed attempt, retry on
# next file load, settings change, or the menu test action.
GLOSS = {"path": None, "lines": None, "generation": 0, "failed_for": None}


def gloss_settings():
    return (setting_bool("gloss_enabled", True),
            ADDON.getSetting("gloss_address").strip()
            or gloss_mod.DEFAULT_ADDRESS)


def start_gloss_fetch(path, cues):
    enabled, address = gloss_settings()
    GLOSS["generation"] += 1
    generation = GLOSS["generation"]
    GLOSS["path"] = path
    GLOSS["lines"] = None
    SHARED["gloss"] = None
    if not enabled or not path or not cues:
        return
    lines = [text.replace("\n", " ") for _start, _end, text in cues]
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    cache_dir = os.path.join(profile, "gloss_cache")
    try:
        stat = os.stat(xbmcvfs.translatePath(path))
        key = gloss_mod.cache_key(path, stat.st_size, stat.st_mtime)
    except OSError:
        key = gloss_mod.cache_key(path, len(lines), 0)

    def work():
        try:
            cached = gloss_mod.load_cache(cache_dir, key, len(lines))
            if cached is not None:
                result = cached
                log("gloss cache hit, %d cues" % len(result))
            else:
                result = gloss_mod.fetch_gloss(address, lines)
                gloss_mod.save_cache(cache_dir, key, result)
                log("gloss fetched, %d cues from %s"
                    % (len(result), address))
        except Exception as exc:
            if generation == GLOSS["generation"]:
                GLOSS["failed_for"] = path
                log("gloss API unreachable at %s, plain overlay "
                    "continues: %s" % (address, exc))
            return
        if generation != GLOSS["generation"]:
            return
        GLOSS["lines"] = result
        SHARED["gloss"] = result

    threading.Thread(target=work, daemon=True).start()


def active_cue(cues, when):
    """(index, start, end, text) of the cue covering `when`, with
    the same last-starting-wins overlap rule as cue_at, or None."""
    lo, hi = 0, len(cues)
    while lo < hi:
        mid = (lo + hi) // 2
        if cues[mid][0] <= when:
            lo = mid + 1
        else:
            hi = mid
    for idx in range(lo - 1, max(lo - 6, -1), -1):
        start, end, text = cues[idx]
        if start <= when < end:
            return idx, start, end, text
    return None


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
        name = picker_mod.prefixed_name(
            name,
            xbmc.getInfoLabel("VideoPlayer.TVShowTitle")
            or xbmc.getInfoLabel("VideoPlayer.Title"),
            xbmc.getInfoLabel("VideoPlayer.Season"),
            xbmc.getInfoLabel("VideoPlayer.Episode"))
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
        "get_gloss": lambda: (SHARED["revision"], SHARED["gloss"]),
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


def visual_config():
    """Settings that require rebuilding overlay labels. Gloss
    enable and address are deliberately absent: toggling gloss
    must never destroy and recreate the label pool mid-playback."""
    return (setting_int("font_size", 1), setting_int("position", 2),
            setting_bool("drop_shadow", True),
            setting_int("gloss_layout", 0),
            setting_bool("gloss_furigana", True),
            max(0, min(100, setting_int("backing_opacity", 67))))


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
    gloss_config = gloss_settings()
    current_visual = visual_config()
    gloss_retry = HOME.getProperty("JimakuOverlay.GlossRetry")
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
            new_gloss_config = gloss_settings()
            if new_gloss_config != gloss_config:
                was_enabled = gloss_config[0]
                gloss_config = new_gloss_config
                log("gloss settings changed, enabled=%s address=%s"
                    % (gloss_config[0], gloss_config[1]))
                if was_enabled and not gloss_config[0]:
                    # Toggle off lands immediately: cancel any fetch
                    # by generation, drop data, hide columns now.
                    GLOSS["generation"] += 1
                    GLOSS["lines"] = None
                    SHARED["gloss"] = None
                    overlay.to_plain()
                else:
                    start_gloss_fetch(loaded_path, cues)
            # Rebuild labels only when a visual setting actually
            # changed, so size, shadow, position, and backing apply
            # without a Kodi restart, while unrelated settings
            # changes leave the pool untouched.
            new_visual = visual_config()
            if new_visual != current_visual:
                current_visual = new_visual
                log("visual settings changed, rebuilding overlay")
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
            start_gloss_fetch(path, cues)
        retry = HOME.getProperty("JimakuOverlay.GlossRetry")
        if retry != gloss_retry:
            gloss_retry = retry
            start_gloss_fetch(loaded_path, cues)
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
            current = active_cue(cues, when)
            gloss_lines = GLOSS["lines"] if GLOSS["path"] == loaded_path else None
            if (current is not None and gloss_lines is not None
                    and current[0] < len(gloss_lines)
                    and gloss_lines[current[0]]):
                idx, start, end, _text = current
                tokens = gloss_lines[idx]
                if setting_bool("gloss_karaoke", True) and end > start:
                    highlight = gloss_mod.karaoke_index(
                        tokens, (when - start) / (end - start))
                else:
                    highlight = -1
                overlay.set_gloss(tokens, highlight)
            else:
                overlay.set_text(current[3] if current else "")
    if companion_server is not None:
        for part in companion_server:
            if part is not None:
                part.stop()
    if shown:
        overlay.close()
    log("service stopped")


if __name__ == "__main__":
    main()
