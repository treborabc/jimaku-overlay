# Jimaku Overlay

- Kodi addon: Japanese subtitle overlay over streamed video, e.g. Crunchyroll via Smirgol's addon + InputStream
- Native stream subs stay untouched; downloaded JP subs (SRT/ASS) draw as a toggleable overlay
- Built-in [Jimaku](https://jimaku.cc) search/download, plus a subtitle-service entry in Kodi's subtitle menu
- Design by treborabc, code by Muse

## Install

- Download [repository.jimakuoverlay-1.0.1.zip](repository.jimakuoverlay-1.0.1.zip) and install it via Kodi Install from zip
- Install Jimaku Overlay from that repository; updates then arrive automatically when Kodi checks for addon updates
- The addon triggers Kodi's repository update check on startup and every six hours while nothing is playing (setting, on by default), instead of waiting for Kodi's roughly daily check; whether updates install automatically still follows Kodi's own addon update setting
- Set a Jimaku API key in the addon settings for built-in search/download; the key stays in Kodi settings on the device

## Overlay

- The overlay is a UI label, not a Kodi subtitle stream, so Kodi's subtitle settings do not apply to it
- Text size (Medium, Large, or Extra large; Large by default), drop shadow (on by default), and position (top, center, or bottom; center by default) live in the addon settings
- Backing panel opacity is a setting (67 percent by default, None removes the panel); text stays fully opaque at every setting, only the panel changes
- Fetch from Jimaku searches with the detected show title first, with its season, since Jimaku entries are often per-season
- A single matching entry and a single subtitle file auto-select; a name is only asked for when nothing matches
- A manual search menu item keeps the keyboard-first path
- After a file is chosen it can load in the overlay, download to the configured subtitle folder, or both; the behavior is a setting, asking by default
- Downloads get show and episode prefixed filenames when playback metadata is available, so files stay identifiable in a folder listing
- Pick subtitle file opens a source list first: Jimaku downloads, Crunchyroll cache, the configured subtitle folder, or browse elsewhere
- Each source lists subtitle files newest first with date and time, size, language hint, and the first dialogue line, since stream-addon cache folders carry hash-like names and Kodi's browser shows no timestamps
- Loading a Crunchyroll cache file copies it into the Jimaku downloads folder with a dated, prefixed name first, so the copy survives cache expiry and cache folders stay untouched
- The subtitle-service entry in Kodi's subtitle menu also lists the newest Crunchyroll cache files with date labels above Jimaku results, even with no Jimaku API key set

## First run

- Installs a bundled Japanese font as `arial.ttf` in Kodi's media Fonts folder and switches the skin fontset to Arial based, because Estuary's default font has no Japanese glyphs and the overlay would render as blocks
- That changes the whole Kodi UI font
- A Kodi restart is needed after the font first lands

## Word gloss columns

- With the JimakuGloss app running, each Japanese cue can render as word columns: furigana over kanji, the Japanese word, and an English dictionary gloss under it (or above it, a setting)
- The app does Sudachi tokenization with base-form normalization plus JMdict dictionary lookup, so conjugated forms gloss by dictionary form and particles get role labels instead of dictionary noise
- On by default; the addon sends the loaded subtitle file to the app once, caches the result on the Kodi device, and reuses the cache on rewatch
- Address setting defaults to `127.0.0.1:8917` for the app on the same device; set the phone address and port when the app runs on a phone on the home network, and cue text goes to that address only
- When the app is unreachable, plain cue rendering continues and nothing breaks; the addon menu has a connection test that also retries the fetch
- Toggling word gloss off hides the columns immediately and plain cues continue; toggling on fetches in the background
- Karaoke highlight estimates the spoken word by spreading cue duration across words by reading length; subtitle files time whole cues, not words, so the highlight is an approximation and can drift on long cues
- Column widths are estimated from character counts, since Kodi gives addons no text measurement; long cues wrap to a second row and very long cues truncate columns
- The phone companion page shows the same gloss columns for the current cue when gloss data is present

## Phone companion

- Off by default; turning on "Phone companion" in the addon settings serves a page on the home network showing Japanese cues synced to playback, for tap-to-look-up on a phone without pausing the show
- The page can freeze the cue list for lookup, open Jisho for a tapped word, nudge subtitle delay, toggle the TV overlay, pause playback, and search/download from Jimaku through the addon
- The addon menu shows a QR code, the short address `http://jimaku-companion.local:8080/` (mDNS, raw IP as fallback), and a 4-digit PIN; scan the code, or type the address and PIN once, and the phone then stays signed in by cookie
- The token and PIN are generated on the device and should be treated like a password: anyone on the network with either can use the page; PIN guesses are rate-limited
- Port 8080 is also Kodi's web interface port, so if that is enabled in Kodi services settings, change one of the two ports

### Translation on the companion page

- A Translate toggle, remembered on the phone, adds an English line under each Japanese cue
- Only the current cue and the next two are translated while following playback; freezing for lookup translates the frozen cue and the visible window around it (three before, two after) at the moment of freezing, and nothing further while frozen
- Japanese text stays tap-to-look-up as before
- Translation runs through a web service chosen in the addon settings, and cue text is sent to that service; nothing is sent while the toggle is off
- Results are cached on the Kodi device (`translate_cache.json` in the addon profile, capped at 5,000 entries), so rewatching an episode does not spend quota twice
- [MyMemory](https://mymemory.translated.net) (default, no account): free but limited to roughly 5,000 characters a day, or roughly 50,000 with an email address set in the addon settings (the address is sent to MyMemory with each request); a full episode can exceed the anonymous limit
- [DeepL](https://www.deepl.com) (optional): set your own API key in the addon settings; free-plan keys ending in `:fx` are routed to the free host automatically, and whatever quota your DeepL plan has is what applies
- When a limit is hit, the page says so and keeps showing Japanese; cached cues keep their English

## Optional remote keymap

- Installing the addon changes no controls
- The addon settings have an "Install remote keymap" toggle, off by default; turning it on installs `jimaku-remote.xml` into `userdata/keymaps` (backing up a differing file of that name first) with these fullscreen-playback binds:
  - OK: play/pause directly, no seek bar or OSD
  - Down tap: OSD; Down long-press: toggle Japanese overlay
  - Up tap: disabled (kills the stock 10-minute skip); Up long-press: toggle native subtitles
  - Left/Right long-press: overlay delay -/+ 0.25s
  - Menu tap: OSD; Menu long-press: fetch Japanese subs from Jimaku
  - Back long-press: Kodi Settings
- Turning the toggle off, or using "Restore default keymap" in settings, removes the installed file, restores any backed-up prior file, and reloads keymaps; hand edits made after install are kept as a `.modified` backup
- Kodi gives addons no uninstall hook, so restore the default keymap before uninstalling or disabling the addon, or delete `userdata/keymaps/jimaku-remote.xml` by hand afterwards

## Updating (maintainer)

- Bump version in `script.jimakuoverlay/addon.xml`
- Run `python3 make_release.py` from the repo root; it rebuilds the addon and repository zips in the datadir layout and regenerates `addons.xml` and `addons.xml.md5`
- Commit and push to `main`; GitHub Actions fetches the bundled font, rebuilds the zips and index, and publishes them to the `gh-pages` branch, which is what the repository addon points at
- Kodi picks the update up on its next update check (Settings > Add-ons > Update official add-ons / auto-update setting)
- The font file and built zips are not committed to `main`, apart from the repository zip in the root for manual install; the build fetches M PLUS 1p from google/fonts at a pinned commit and bundles its OFL license alongside it
- When the repository addon version bumps, replace the root repository zip and the Install link above with the new version
