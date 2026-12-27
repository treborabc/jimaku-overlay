# Jimaku Overlay

Kodi addon: Japanese subtitle overlay over streamed video (e.g. Crunchyroll
via Smirgol's addon + InputStream). Native stream subs stay untouched;
downloaded JP subs (SRT/ASS) draw as a toggleable overlay, with built-in
Jimaku search/download and a subtitle-service entry in Kodi's subtitle menu.

The overlay is a UI label, not a Kodi subtitle stream, so Kodi's subtitle
settings do not apply to it. Text size (Medium, Large, or Extra large;
Large by default), drop shadow (on by default), and position (top,
center, or bottom; center by default) live in the addon settings.

Fetch from Jimaku searches with the detected show title first (with
its season, since Jimaku entries are often per-season), auto-selects a single matching entry and a single
subtitle file, and only asks for a name when nothing matches. A manual
search menu item keeps the keyboard-first path. After a file is chosen
it can load in the overlay, download to the configured subtitle
folder, or both; the behavior is a setting, asking by default.

Design by treborabc, code by Muse.

First run installs a bundled Japanese font as `arial.ttf` in Kodi's
media Fonts folder and switches the skin fontset to Arial based, because
Estuary's default font has no Japanese glyphs and the overlay would render
as blocks. That changes the whole Kodi UI font. A Kodi restart is needed
after the font first lands.

## Install

1. Download
   [repository.jimakuoverlay-1.0.1.zip](https://raw.githubusercontent.com/treborabc/jimaku-overlay/gh-pages/repository.jimakuoverlay/repository.jimakuoverlay-1.0.1.zip)
   and install it via Kodi Install from zip.
2. Install Jimaku Overlay from that repository. Updates then arrive
   automatically when Kodi checks for addon updates.
3. Set a Jimaku API key in the addon settings if you want built-in
   search/download. The key stays in Kodi settings on the device.

## Phone companion

Off by default. Turning on "Phone companion" in the addon settings
serves a page on the home network showing Japanese cues synced to
playback, for tap-to-look-up on a phone without pausing the show.
The page can freeze the cue list for lookup, open Jisho for a tapped
word, nudge subtitle delay, toggle the TV overlay, pause playback,
and search/download from Jimaku through the addon.

The addon menu shows a QR code, the short address
`http://jimaku-companion.local:8080/` (mDNS, raw IP as fallback), and
a 4-digit PIN. Scan the code, or type the address and PIN once; the
phone then stays signed in by cookie. The token and PIN are generated
on the device and should be treated like a password: anyone on the
network with either can use the page. PIN guesses are rate-limited.
Port 8080 is also Kodi's web interface port, so if that is enabled in
Kodi services settings, change one of the two ports.

### Translation on the companion page

The page has a Translate toggle (remembered on the phone). When it
is on, an English line appears under each Japanese cue. To keep
quota spend near what is actually being checked, only the current
cue and the next two are translated while following playback;
freezing for lookup translates the frozen cue and the visible
window around it (three before, two after) at the moment of
freezing, and nothing further while frozen. Japanese text stays
tap-to-look-up as before.

Translation runs through a web service chosen in the addon
settings, and cue text is sent to that service; nothing is sent
while the toggle is off. Results are cached on the Kodi device
(`translate_cache.json` in the addon profile, capped at 5,000
entries), so rewatching an episode does not spend quota twice.

- **MyMemory** (default, no account): free but limited to roughly
  5,000 characters a day, or roughly 50,000 with an email address
  set in the addon settings (the address is sent to MyMemory with
  each request). A full episode can exceed the anonymous limit.
- **DeepL** (optional): set your own API key in the addon settings.
  Free-plan keys ending in `:fx` are routed to the free host
  automatically. Whatever quota your DeepL plan has is what
  applies; check DeepL for current plan terms.

When a limit is hit, the page says so and keeps showing Japanese;
cached cues keep their English.

## Optional remote keymap

Installing the addon changes no controls. The addon settings have an
"Install remote keymap" toggle, off by default. Turning it on installs
`jimaku-remote.xml` into `userdata/keymaps` (backing up a differing file
of that name first) with these fullscreen-playback binds:

- OK: play/pause directly, no seek bar or OSD
- Down tap: OSD; Down long-press: toggle Japanese overlay
- Up tap: disabled (kills the stock 10-minute skip); Up long-press:
  toggle native subtitles
- Left/Right long-press: overlay delay -/+ 0.25s
- Menu tap: OSD; Menu long-press: fetch Japanese subs from Jimaku
- Back long-press: Kodi Settings

Turning the toggle off, or using "Restore default keymap" in settings,
removes the installed file, restores any backed-up prior file, and reloads
keymaps. Hand edits made after install are kept as a `.modified` backup.

Kodi gives addons no uninstall hook, so restore the default keymap before
uninstalling or disabling the addon, or delete
`userdata/keymaps/jimaku-remote.xml` by hand afterwards.

## Updating (maintainer)

1. Bump version in `script.jimakuoverlay/addon.xml`.
2. Run `python3 make_release.py` from the repo root. It rebuilds the
   addon zip in the datadir layout and regenerates `addons.xml` and
   `addons.xml.md5`.
3. Commit and push to `main`. GitHub Actions fetches the bundled
   font, rebuilds the zip and index, and publishes them to the
   `gh-pages` branch, which is what the repository addon points at.
   Kodi picks the update up on its next update check (Settings >
   Add-ons > Update official add-ons / auto-update setting).

The font file and built zips are not committed to `main`; the build
fetches M PLUS 1p from google/fonts at a pinned commit and bundles
its OFL license alongside it.
