#!/usr/bin/env python3
"""Build the Kodi repository artifacts from script.jimakuoverlay/.

Reads the version from addon.xml, zips the addon into
script.jimakuoverlay/script.jimakuoverlay-<version>.zip (the datadir
layout Kodi expects), regenerates addons.xml and addons.xml.md5.
Run from the repo root, then commit and push.
"""
import hashlib
import os
import re
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = os.path.join(ROOT, "script.jimakuoverlay")


def main():
    with open(os.path.join(ADDON_DIR, "addon.xml"), encoding="utf-8") as fh:
        addon_xml = fh.read()
    match = re.search(r'<addon[^>]*version="([^"]+)"', addon_xml)
    if not match:
        raise SystemExit("no version in addon.xml")
    version = match.group(1)

    for name in os.listdir(ADDON_DIR):
        if name.startswith("script.jimakuoverlay-") and name.endswith(".zip"):
            os.remove(os.path.join(ADDON_DIR, name))
    zip_path = os.path.join(
        ADDON_DIR, "script.jimakuoverlay-%s.zip" % version)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(ADDON_DIR):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                if full == zip_path:
                    continue
                arc = os.path.relpath(full, ROOT)
                zf.write(full, arc)
    print("built", os.path.relpath(zip_path, ROOT))

    body = addon_xml.split("\n", 1)[1] if addon_xml.startswith("<?xml") else addon_xml
    addons = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
              "<addons>\n" + body.strip() + "\n</addons>\n")
    with open(os.path.join(ROOT, "addons.xml"), "w", encoding="utf-8") as fh:
        fh.write(addons)
    digest = hashlib.md5(addons.encode("utf-8")).hexdigest()
    with open(os.path.join(ROOT, "addons.xml.md5"), "w", encoding="utf-8") as fh:
        fh.write(digest)
    print("addons.xml version", version, "md5", digest)


if __name__ == "__main__":
    main()
