#!/usr/bin/env python3
"""Build the Kodi repository artifacts.

Reads versions from both addon.xml files, zips the addon and the
repository addon into the datadir layout Kodi expects
(<addon-id>/<addon-id>-<version>.zip), and regenerates addons.xml
plus its md5 with both addons listed, so the repository addon can
update itself through the repository. The generated addons.xml is a
build artifact published to gh-pages by Actions; it is gitignored on
main so a stale copy cannot sit in the source tree.
"""
import hashlib
import os
import re
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))


def read_addon(folder):
    with open(os.path.join(ROOT, folder, "addon.xml"), encoding="utf-8") as fh:
        xml = fh.read()
    match = re.search(r'<addon[^>]*version="([^"]+)"', xml)
    if not match:
        raise SystemExit("no version in %s/addon.xml" % folder)
    body = xml.split("\n", 1)[1] if xml.startswith("<?xml") else xml
    return match.group(1), body.strip()


def build_zip(folder, version):
    addon_dir = os.path.join(ROOT, folder)
    for name in os.listdir(addon_dir):
        if name.startswith(folder + "-") and name.endswith(".zip"):
            os.remove(os.path.join(addon_dir, name))
    zip_path = os.path.join(addon_dir, "%s-%s.zip" % (folder, version))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(addon_dir):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                if full == zip_path:
                    continue
                zf.write(full, os.path.relpath(full, ROOT))
    print("built", os.path.relpath(zip_path, ROOT))
    return zip_path


def main():
    version, body = read_addon("script.jimakuoverlay")
    repo_version, repo_body = read_addon("repository.jimakuoverlay")
    build_zip("script.jimakuoverlay", version)
    repo_zip = build_zip("repository.jimakuoverlay", repo_version)

    # Stage the repository zip where the datadir layout expects it.
    # The workflow copies addons.xml, the checksum, and the script zip
    # into dist/ itself and does not wipe dist/, so this survives.
    dist_repo = os.path.join(ROOT, "dist", "repository.jimakuoverlay")
    os.makedirs(dist_repo, exist_ok=True)
    staged = os.path.join(
        dist_repo, "repository.jimakuoverlay-%s.zip" % repo_version)
    with open(repo_zip, "rb") as src, open(staged, "wb") as dst:
        dst.write(src.read())
    print("staged", os.path.relpath(staged, ROOT))

    addons = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
              "<addons>\n" + body + "\n" + repo_body + "\n</addons>\n")
    with open(os.path.join(ROOT, "addons.xml"), "w", encoding="utf-8") as fh:
        fh.write(addons)
    digest = hashlib.md5(addons.encode("utf-8")).hexdigest()
    with open(os.path.join(ROOT, "addons.xml.md5"), "w", encoding="utf-8") as fh:
        fh.write(digest)
    print("addons.xml version", version,
          "repository", repo_version, "md5", digest)


if __name__ == "__main__":
    main()
