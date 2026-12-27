"""Optional keymap install / restore. No Kodi imports, unit-testable.

The bundled keymap is never installed unless the user turns the
"Install remote keymap" setting on. Installing backs up a differing
pre-existing jimaku-remote.xml; restoring removes the installed file
and puts the backup back. Hand edits made after install are preserved
as a .modified backup instead of being deleted.
"""
import hashlib
import json
import os
import shutil

KEYMAP_NAME = "jimaku-remote.xml"
BACKUP_NAME = "jimaku-remote.xml.pre-jimaku"
MODIFIED_NAME = "jimaku-remote.xml.modified"


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def _unique_path(path):
    if not os.path.exists(path):
        return path
    n = 1
    while os.path.exists("%s-%d" % (path, n)):
        n += 1
    return "%s-%d" % (path, n)


def load_state(state_path):
    try:
        with open(state_path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
        return state if isinstance(state, dict) else None
    except (OSError, ValueError):
        return None


def _save_state(state_path, state):
    parent = os.path.dirname(state_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)


def _clear_state(state_path):
    try:
        os.remove(state_path)
    except OSError:
        pass


def install(bundled_path, keymaps_dir, state_path):
    """Install the bundled keymap. Returns a result dict.

    Idempotent: a destination already matching the bundled file is
    adopted as managed without a backup, so turning the setting off
    afterwards removes it and restores stock binds.
    """
    bundled = _read(bundled_path)
    dest = os.path.join(keymaps_dir, KEYMAP_NAME)
    state = load_state(state_path)
    had_prior = bool(state and state.get("had_prior"))
    backup = state.get("backup") if state else None

    if os.path.exists(dest) and _read(dest) == bundled:
        _save_state(state_path, {
            "managed": True,
            "installed_sha256": _sha256(bundled),
            "had_prior": had_prior,
            "backup": backup,
        })
        return {"action": "already_installed", "changed": False}

    if os.path.exists(dest):
        backup_path = _unique_path(os.path.join(keymaps_dir, BACKUP_NAME))
        shutil.copyfile(dest, backup_path)
        had_prior = True
        backup = os.path.basename(backup_path)
    else:
        os.makedirs(keymaps_dir, exist_ok=True)
        if not state:
            had_prior = False
            backup = None

    with open(dest, "wb") as fh:
        fh.write(bundled)
    _save_state(state_path, {
        "managed": True,
        "installed_sha256": _sha256(bundled),
        "had_prior": had_prior,
        "backup": backup,
    })
    return {"action": "installed", "changed": True, "backup": backup}


def restore(bundled_path, keymaps_dir, state_path, force=False):
    """Remove the managed keymap and restore any backed-up prior file.

    Without a state file (keymap installed by a pre-0.3.7 build, or by
    hand) only a destination identical to the bundled file is removed;
    a differing file is left alone unless force is set.
    """
    dest = os.path.join(keymaps_dir, KEYMAP_NAME)
    state = load_state(state_path)
    modified_backup = None

    if not os.path.exists(dest):
        if state and state.get("had_prior") and state.get("backup"):
            backup_path = os.path.join(keymaps_dir, state["backup"])
            if os.path.exists(backup_path):
                shutil.move(backup_path, dest)
                _clear_state(state_path)
                return {"action": "restored_prior", "changed": True}
        _clear_state(state_path)
        return {"action": "already_default", "changed": False}

    current = _read(dest)
    if state:
        installed_hash = state.get("installed_sha256")
        if installed_hash and _sha256(current) != installed_hash:
            modified_path = _unique_path(os.path.join(keymaps_dir, MODIFIED_NAME))
            shutil.copyfile(dest, modified_path)
            modified_backup = os.path.basename(modified_path)
    else:
        try:
            bundled = _read(bundled_path)
        except OSError:
            bundled = None
        if current != bundled and not force:
            return {"action": "unmanaged_different", "changed": False}

    os.remove(dest)
    restored_prior = False
    if state and state.get("had_prior") and state.get("backup"):
        backup_path = os.path.join(keymaps_dir, state["backup"])
        if os.path.exists(backup_path):
            shutil.move(backup_path, dest)
            restored_prior = True
    _clear_state(state_path)
    return {
        "action": "restored_prior" if restored_prior else "restored_default",
        "changed": True,
        "modified_backup": modified_backup,
    }
