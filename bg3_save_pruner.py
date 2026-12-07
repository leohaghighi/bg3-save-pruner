#!/usr/bin/env python3
"""BG3 Save Pruner: keep the newest N saves per character in Baldur's Gate 3, delete the rest.

Run it, and it opens a small page in your web browser (served only on your own
computer, 127.0.0.1). Pick how many manual / quick / auto saves to keep per
character, review exactly what would be deleted, then confirm.

Only the Python standard library is used. Python 3.8 or newer.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import stat
import sys
import threading
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "0.1.0"

KINDS = ("manual", "quick", "auto")
DEFAULT_KEEP = {"manual": 5, "quick": 5, "auto": 0}

# "<character>-<number>__<save name>", e.g. "draco-131262346__QuickSave_750"
_FOLDER_RE = re.compile(r"^(?P<character>.+?)-(?P<uid>\d+)__(?P<name>.+)$")
_QUICK_RE = re.compile(r"^QuickSave_(\d+)$", re.IGNORECASE)
_AUTO_RE = re.compile(r"^AutoSave_(\d+)$", re.IGNORECASE)
# Manual saves are named "<Location> - 27h 01m" by the game.
_PLAYTIME_RE = re.compile(r"\s-\s(?:(\d+)h\s*)?(\d{1,2})m\s*$")


# --------------------------------------------------------------------------
# Reading saves
# --------------------------------------------------------------------------

class ScanError(Exception):
    """The chosen folder can't be scanned (shown to the user as-is)."""


class PlanChanged(Exception):
    """The saves on disk no longer match what the user reviewed."""


@dataclass
class Save:
    folder: str
    path: str
    story_dir: str
    profile: str
    character: str
    kind: str  # manual | quick | auto | other
    name: str
    counter: "int | None"
    playtime_min: "int | None"
    mtime: float
    size: int
    has_lsv: bool
    action: str = "keep"  # keep | delete | protect
    reason: str = ""
    rank: "int | None" = None
    group_total: int = 0


def format_playtime(minutes):
    if minutes is None:
        return ""
    return "%dh %02dm" % (minutes // 60, minutes % 60)


def parse_folder_name(folder):
    """Split a save folder name into its parts, or return None if it isn't one."""
    m = _FOLDER_RE.match(folder)
    if not m:
        return None
    name = m.group("name")
    counter = None
    playtime = None
    q = _QUICK_RE.match(name)
    a = _AUTO_RE.match(name)
    if q:
        kind, counter = "quick", int(q.group(1))
    elif a:
        kind, counter = "auto", int(a.group(1))
    else:
        kind = "manual"
        pm = _PLAYTIME_RE.search(name)
        if pm and int(pm.group(2)) < 60:
            playtime = int(pm.group(1) or 0) * 60 + int(pm.group(2))
    return {
        "character": m.group("character"),
        "uid": m.group("uid"),
        "name": name,
        "kind": kind,
        "counter": counter,
        "playtime_min": playtime,
    }


def default_root():
    """Where BG3 keeps its profiles on Windows (or '' if that can't be worked out)."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return os.path.join(local, "Larian Studios", "Baldur's Gate 3", "PlayerProfiles")
    return ""


def find_story_dirs(path):
    """Return [(profile_name, story_dir)] for a PlayerProfiles, profile or Story folder."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise ScanError("That folder doesn't exist: %s" % path)
    base = os.path.basename(path).lower()
    parent = os.path.basename(os.path.dirname(path)).lower()
    if base == "story" and parent == "savegames":
        return [(os.path.basename(os.path.dirname(os.path.dirname(path))), path)]
    direct = os.path.join(path, "Savegames", "Story")
    if os.path.isdir(direct):
        return [(os.path.basename(path), direct)]
    found = []
    for child in sorted(os.listdir(path), key=str.lower):
        story = os.path.join(path, child, "Savegames", "Story")
        if os.path.isdir(story):
            found.append((child, story))
    if not found:
        raise ScanError(
            "No Savegames\\Story folder found in %s. Choose the PlayerProfiles folder, "
            "a profile folder (e.g. Public) or a Story folder." % path
        )
    return found


def _inspect_folder(path):
    size = 0
    has_lsv = False
    lsv_mtime = None
    for dirpath, _dirs, files in os.walk(path):
        for fname in files:
            try:
                st = os.stat(os.path.join(dirpath, fname))
            except OSError:
                continue
            size += st.st_size
            if fname.lower().endswith(".lsv"):
                has_lsv = True
                lsv_mtime = st.st_mtime if lsv_mtime is None else max(lsv_mtime, st.st_mtime)
    try:
        folder_mtime = os.stat(path).st_mtime
    except OSError:
        folder_mtime = 0.0
    return size, has_lsv, (lsv_mtime if lsv_mtime is not None else folder_mtime)


def read_saves(path):
    """Scan every save folder found under `path`. Returns (story_dirs, saves)."""
    story_dirs = find_story_dirs(path)
    saves = []
    for profile, story in story_dirs:
        for entry in sorted(os.scandir(story), key=lambda e: e.name.lower()):
            if not entry.is_dir(follow_symlinks=False):
                continue
            size, has_lsv, mtime = _inspect_folder(entry.path)
            info = parse_folder_name(entry.name)
            if info is None:
                saves.append(Save(entry.name, entry.path, story, profile, "(unrecognised)",
                                  "other", entry.name, None, None, mtime, size, has_lsv))
            else:
                saves.append(Save(entry.name, entry.path, story, profile, info["character"],
                                  info["kind"], info["name"], info["counter"],
                                  info["playtime_min"], mtime, size, has_lsv))
    return story_dirs, saves


# --------------------------------------------------------------------------
# Deciding what to keep
# --------------------------------------------------------------------------

def normalise_keep(keep):
    out = dict(DEFAULT_KEEP)
    for kind in KINDS:
        try:
            out[kind] = max(0, int((keep or {}).get(kind, out[kind])))
        except (TypeError, ValueError):
            pass
    return out


def _recency(save):
    primary = save.playtime_min if save.kind == "manual" else save.counter
    return (primary, save.mtime)


def make_plan(saves, keep):
    """Mark every save keep / delete / protect, in place.

    Saves are grouped per (profile, character, type). Within a group the newest
    `keep[type]` are kept: manual saves are ordered by the playtime in their
    name, quick and auto saves by their save number. Anything the tool can't
    judge safely is protected and never deleted.
    """
    keep = normalise_keep(keep)
    groups = {}
    for s in saves:
        s.action, s.reason, s.rank, s.group_total = "keep", "", None, 0
        if s.kind == "other":
            s.action, s.reason = "protect", "Folder name not recognised, left alone"
        elif not s.has_lsv:
            s.action, s.reason = "protect", "No .lsv file inside, left alone"
        elif s.kind == "manual" and s.playtime_min is None:
            s.action = "protect"
            s.reason = "Manual save with no playtime in its name, can't tell how new it is, left alone"
        else:
            groups.setdefault((s.story_dir, s.character, s.kind), []).append(s)
    for (_story, _char, kind), members in groups.items():
        members.sort(key=_recency, reverse=True)
        limit = keep[kind]
        for i, s in enumerate(members, start=1):
            s.rank, s.group_total = i, len(members)
            if i <= limit:
                s.action, s.reason = "keep", "Newest #%d of %d" % (i, len(members))
            else:
                s.action = "delete"
                s.reason = "#%d of %d, only the newest %d kept" % (i, len(members), limit)
    return saves


def build_report(root, keep):
    """Scan + plan, as plain data for the web page."""
    story_dirs, saves = read_saves(root)
    keep = normalise_keep(keep)
    make_plan(saves, keep)
    order = {"manual": 0, "quick": 1, "auto": 2, "other": 3}
    saves.sort(key=lambda s: (s.profile.lower(), s.character.lower(), order[s.kind],
                              -(s.playtime_min if s.playtime_min is not None else -1),
                              -(s.counter if s.counter is not None else -1), -s.mtime))
    groups = {}
    for s in saves:
        g = groups.setdefault((s.profile, s.character), {
            "profile": s.profile, "character": s.character,
            "protect": 0, **{k: {"total": 0, "keep": 0, "delete": 0} for k in KINDS}})
        if s.action == "protect":
            g["protect"] += 1
        if s.kind in KINDS and s.action in ("keep", "delete"):
            g[s.kind]["total"] += 1
            g[s.kind][s.action] += 1
    totals = {
        "total": len(saves),
        "keep": sum(1 for s in saves if s.action == "keep"),
        "delete": sum(1 for s in saves if s.action == "delete"),
        "protect": sum(1 for s in saves if s.action == "protect"),
        "total_bytes": sum(s.size for s in saves),
        "delete_bytes": sum(s.size for s in saves if s.action == "delete"),
    }
    return {
        "root": os.path.abspath(os.path.expanduser(root)),
        "story_dirs": [{"profile": p, "path": d} for p, d in story_dirs],
        "keep": keep,
        "totals": totals,
        "groups": list(groups.values()),
        "saves": [{
            "folder": s.folder, "profile": s.profile, "character": s.character,
            "kind": s.kind, "name": s.name, "counter": s.counter,
            "playtime_min": s.playtime_min, "playtime": format_playtime(s.playtime_min),
            "mtime": s.mtime, "size": s.size, "action": s.action,
            "reason": s.reason, "rank": s.rank, "group_total": s.group_total,
        } for s in saves],
    }


# --------------------------------------------------------------------------
# Deleting
# --------------------------------------------------------------------------

def _on_rm_error(func, path, _exc_info):
    # Windows refuses to delete read-only files; clear the flag and retry once.
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        raise


def _remove_save_folder(save):
    """Delete one save folder, after re-checking it really is a BG3 save folder."""
    if os.path.islink(save.path):
        raise OSError("refusing to delete a link")
    real_story = os.path.normcase(os.path.realpath(save.story_dir))
    real_path = os.path.normcase(os.path.realpath(save.path))
    if os.path.dirname(real_path) != real_story:
        raise OSError("folder is not directly inside the Story folder")
    if (os.path.basename(real_story).lower() != "story"
            or os.path.basename(os.path.dirname(real_story)).lower() != "savegames"):
        raise OSError("not inside Savegames\\Story")
    if parse_folder_name(save.folder) is None:
        raise OSError("name does not look like a save folder")
    shutil.rmtree(save.path, onerror=_on_rm_error)


_delete_lock = threading.Lock()


def delete_planned(root, keep, expected_count):
    """Delete exactly what the plan marks as 'delete'. Refuses if the count differs."""
    with _delete_lock:
        _story_dirs, saves = read_saves(root)
        make_plan(saves, keep)
        todo = [s for s in saves if s.action == "delete"]
        if expected_count != len(todo):
            raise PlanChanged(
                "The saves on disk changed since you scanned (%d to delete now, you reviewed %d). "
                "Nothing was deleted. Scan again and review." % (len(todo), expected_count))
        deleted, freed, errors = 0, 0, []
        for s in todo:
            try:
                _remove_save_folder(s)
                deleted += 1
                freed += s.size
            except OSError as exc:
                errors.append({"folder": s.folder, "error": str(exc)})
        return {"deleted": deleted, "freed_bytes": freed, "errors": errors}


# --------------------------------------------------------------------------
# Local web server
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "BG3SavePruner/" + __version__

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # -- helpers
    def _host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def _send(self, status, body, content_type):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj), "application/json; charset=utf-8")

    # -- routes
    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "Bad host"})
        route = self.path.split("?", 1)[0]
        if route == "/":
            return self._send(200, INDEX_HTML, "text/html; charset=utf-8")
        if route == "/favicon.ico":  # no icon; answer quietly so the browser console stays clean
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(404, {"error": "Not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._json(403, {"error": "Bad host"})
        if not secrets.compare_digest(self.headers.get("X-Token", ""), self.server.token):
            return self._json(403, {"error": "Bad token. Open the page using the link the program printed."})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._json(415, {"error": "JSON only"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1_000_000:
                return self._json(413, {"error": "Request too large"})
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "Bad request"})

        route = self.path.split("?", 1)[0]
        try:
            if route == "/api/info":
                root = self.server.default_root
                return self._json(200, {"version": __version__, "default_root": root,
                                        "default_keep": DEFAULT_KEEP,
                                        "root_exists": bool(root) and os.path.isdir(root)})
            if route == "/api/scan":
                return self._json(200, build_report(str(body.get("root", "")), body.get("keep")))
            if route == "/api/delete":
                result = delete_planned(str(body.get("root", "")), body.get("keep"),
                                        int(body.get("expected_count", -1)))
                return self._json(200, result)
            if route == "/api/quit":
                self._json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
        except (ScanError, PlanChanged) as exc:
            return self._json(409 if isinstance(exc, PlanChanged) else 400, {"error": str(exc)})
        except (OSError, ValueError, TypeError) as exc:
            return self._json(500, {"error": "Something went wrong: %s" % exc})
        self._json(404, {"error": "Not found"})


def make_server(port=0, root=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.token = secrets.token_urlsafe(24)
    server.default_root = root if root is not None else default_root()
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Keep the newest N Baldur's Gate 3 saves per character.")
    parser.add_argument("--root", help="Saves folder to start with (PlayerProfiles, a profile, or Savegames\\Story).")
    parser.add_argument("--port", type=int, default=0, help="Port to use (default: any free port).")
    parser.add_argument("--no-browser", action="store_true", help="Don't open the browser automatically.")
    parser.add_argument("--version", action="version", version="BG3 Save Pruner " + __version__)
    args = parser.parse_args(argv)

    server = make_server(args.port, args.root)
    url = "http://127.0.0.1:%d/?t=%s" % (server.server_address[1], server.token)
    print("BG3 Save Pruner %s" % __version__)
    print("Open this page in your browser if it doesn't open by itself:")
    print("  " + url)
    print("Close this window (or press Ctrl+C) when you are done.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BG3 Save Pruner</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f5f3ef; --panel: #ffffff; --text: #1f1c18; --muted: #6a645b; --line: #e2ddd4;
    --accent: #8a5a12; --accent-bg: #f6ead2;
    --del: #b3261e; --del-bg: #fbe6e4; --keep: #1e7a46; --keep-bg: #e0f3e8;
    --prot: #9a6a00; --prot-bg: #fbf0d4; --input: #fff;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #17140f; --panel: #211d17; --text: #efe9de; --muted: #a39a8b; --line: #3a342a;
      --accent: #e6b85c; --accent-bg: #3a2f17;
      --del: #ff8f86; --del-bg: #43211e; --keep: #7fd6a2; --keep-bg: #1d3427;
      --prot: #f1c76a; --prot-bg: #3d3014; --input: #2a251d;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text);
         font: 15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  .top { display: flex; align-items: center; justify-content: space-between; gap: 12px;
         max-width: 1100px; margin: 0 auto; padding: 22px 20px 6px; }
  h1 { margin: 0; font-size: 24px; letter-spacing: .2px; }
  h2 { margin: 0 0 8px; font-size: 16px; }
  h3 { margin: 22px 0 8px; font-size: 14px; color: var(--muted); text-transform: uppercase; letter-spacing: .6px; }
  .sub { margin: 2px 0 0; color: var(--muted); }
  main { max-width: 1100px; margin: 0 auto; padding: 8px 20px 60px; display: grid; gap: 14px; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 16px 18px; }
  .row { display: flex; gap: 10px; }
  input[type=text] { flex: 1; min-width: 0; }
  input, select, button { font: inherit; color: inherit; }
  input[type=text], input[type=search], input[type=number], select {
    background: var(--input); border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; }
  input:focus-visible, select:focus-visible, button:focus-visible, summary:focus-visible {
    outline: 2px solid var(--accent); outline-offset: 2px; }
  button { border: 1px solid var(--line); background: var(--panel); border-radius: 8px;
           padding: 8px 14px; cursor: pointer; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  @media (prefers-color-scheme: dark) { button.primary { color: #17140f; } }
  button.danger { background: var(--del); border-color: var(--del); color: #fff; font-weight: 600; }
  @media (prefers-color-scheme: dark) { button.danger { color: #1a0a08; } }
  button:disabled { opacity: .45; cursor: not-allowed; }
  .hint { margin: 8px 0 0; color: var(--muted); font-size: 13px; }
  .error { margin: 10px 0 0; color: var(--del); background: var(--del-bg); padding: 8px 10px; border-radius: 8px; }
  code { background: var(--accent-bg); padding: 1px 5px; border-radius: 4px; font-size: 12.5px; }
  .keeps { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 6px; }
  .keeps label { display: grid; gap: 4px; font-weight: 600; font-size: 13px; }
  .keeps input { width: 130px; font-weight: 400; font-size: 15px; }
  details { margin-top: 12px; color: var(--muted); font-size: 13px; }
  summary { cursor: pointer; color: var(--text); }
  details ul { margin: 6px 0 0; padding-left: 20px; }
  .stats { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
  .stat { border: 1px solid var(--line); border-radius: 10px; padding: 8px 14px; min-width: 130px; }
  .stat b { display: block; font-size: 22px; line-height: 1.2; font-variant-numeric: tabular-nums; }
  .stat span { font-size: 12px; color: var(--muted); }
  .stat.del b { color: var(--del); } .stat.keep b { color: var(--keep); } .stat.prot b { color: var(--prot); }
  .actions { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
  #msg { margin-top: 12px; }
  .ok { color: var(--keep); background: var(--keep-bg); padding: 8px 10px; border-radius: 8px; }
  table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  td.wrap { white-space: normal; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .5px; }
  th.sortable { cursor: pointer; user-select: none; }
  th.sortable:hover { color: var(--text); }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .tablewrap { max-height: 560px; overflow: auto; border: 1px solid var(--line); border-radius: 10px; }
  .tablewrap thead th { position: sticky; top: 0; background: var(--panel); z-index: 1; }
  .badge { display: inline-block; padding: 1px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .badge.delete { background: var(--del-bg); color: var(--del); }
  .badge.keep { background: var(--keep-bg); color: var(--keep); }
  .badge.protect { background: var(--prot-bg); color: var(--prot); }
  .filters { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
  .filters input[type=search] { min-width: 200px; }
  .muted { color: var(--muted); }
  dialog { border: 1px solid var(--line); border-radius: 14px; background: var(--panel); color: var(--text);
           max-width: 480px; padding: 22px; }
  dialog::backdrop { background: rgba(0,0,0,.55); }
  dialog h2 { margin-top: 0; }
  dialog label.check { display: flex; gap: 8px; align-items: flex-start; margin: 14px 0; }
  .dialog-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px; }
</style>
</head>
<body>
<header class="top">
  <div>
    <h1>BG3 Save Pruner</h1>
    <p class="sub">Keep the newest saves for each character and clear out the rest.</p>
  </div>
  <button id="quit" type="button">Quit</button>
</header>

<main>
  <section class="card">
    <h2>1. Saves folder</h2>
    <div class="row">
      <input id="root" type="text" spellcheck="false" aria-label="Saves folder">
      <button id="scan" class="primary" type="button">Scan</button>
    </div>
    <p class="hint">This can be the <code>PlayerProfiles</code> folder (all profiles at once), a single profile folder such as <code>Public</code>, or a <code>Savegames\Story</code> folder.</p>
    <p id="scan-error" class="error" hidden></p>
  </section>

  <section class="card">
    <h2>2. How many to keep</h2>
    <p class="hint" style="margin-top:0">Counted separately for every character. Newest are kept, everything older is marked for deletion.</p>
    <div class="keeps">
      <label>Manual saves<input id="k-manual" type="number" min="0" value="5"></label>
      <label>Quick saves<input id="k-quick" type="number" min="0" value="5"></label>
      <label>Autosaves<input id="k-auto" type="number" min="0" value="0"></label>
    </div>
    <details>
      <summary>How "newest" is decided</summary>
      <ul>
        <li><b>Manual saves</b> carry the playtime in their name (for example <code>Arcane Tower - 16h 56m</code>), so they are ordered by playtime. A manual save with no playtime in its name can't be ranked, so it is left alone.</li>
        <li><b>Quick saves and autosaves</b> have no playtime in their name. They are ordered by their number (<code>QuickSave_752</code> is newer than <code>QuickSave_751</code>).</li>
        <li>Folder dates are not used for ranking, because copying or restoring saves resets them.</li>
        <li>Anything the tool does not recognise is never touched.</li>
      </ul>
    </details>
  </section>

  <section class="card" id="review" hidden>
    <h2>3. Review and delete</h2>
    <div class="stats" id="stats"></div>
    <div class="actions">
      <button id="delete" class="danger" type="button" disabled>Delete saves…</button>
      <span class="muted" id="delete-note">Nothing is deleted until you confirm.</span>
    </div>
    <div id="msg" role="status" aria-live="polite"></div>

    <h3>Per character</h3>
    <div class="tablewrap" style="max-height:none"><table id="groups"></table></div>

    <h3>All saves</h3>
    <div class="filters">
      <select id="f-char" aria-label="Filter by character"></select>
      <select id="f-kind" aria-label="Filter by type">
        <option value="">All types</option><option value="manual">Manual</option>
        <option value="quick">Quick</option><option value="auto">Auto</option><option value="other">Other</option>
      </select>
      <select id="f-action" aria-label="Filter by action">
        <option value="">Keep + delete + left alone</option><option value="delete">Will be deleted</option>
        <option value="keep">Will be kept</option><option value="protect">Left alone</option>
      </select>
      <input id="f-text" type="search" placeholder="Search save names" aria-label="Search save names">
    </div>
    <div class="tablewrap"><table id="saves"></table></div>
    <p class="hint" id="row-note"></p>
  </section>
</main>

<dialog id="confirm" aria-labelledby="confirm-title">
  <h2 id="confirm-title">Delete these saves?</h2>
  <p id="confirm-text"></p>
  <label class="check"><input type="checkbox" id="confirm-check"><span>I understand this is permanent (not the Recycle Bin) and BG3 is closed.</span></label>
  <div class="dialog-actions">
    <button id="confirm-cancel" type="button">Cancel</button>
    <button id="confirm-go" class="danger" type="button" disabled>Delete</button>
  </div>
</dialog>

<script>
"use strict";
const token = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
const KIND_LABEL = { manual: "Manual", quick: "Quick", auto: "Auto", other: "Other" };
const KIND_ORDER = { manual: 0, quick: 1, auto: 2, other: 3 };
const ACTION_LABEL = { delete: "Delete", keep: "Keep", protect: "Left alone" };
const ACTION_ORDER = { delete: 0, protect: 1, keep: 2 };
const MAX_ROWS = 2500;

const COLUMNS = [
  { key: "action", label: "Action", val: (s) => ACTION_ORDER[s.action], desc: false },
  { key: "character", label: "Character", val: (s) => s.character.toLowerCase(), desc: false },
  { key: "kind", label: "Type", val: (s) => KIND_ORDER[s.kind], desc: false },
  { key: "name", label: "Save", val: (s) => s.name.toLowerCase(), desc: false },
  { key: "playtime", label: "Playtime", val: (s) => s.playtime_min, desc: true, num: true },
  { key: "counter", label: "Save #", val: (s) => s.counter, desc: true, num: true },
  { key: "mtime", label: "Modified", val: (s) => s.mtime, desc: true, num: true },
  { key: "size", label: "Size", val: (s) => s.size, desc: true, num: true },
];

let report = null;
let sort = null; // { key, dir } or null for the default order from the server
let scanSeq = 0;
let debounce = null;

function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  if (props) for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v);
  }
  for (const kid of kids) if (kid != null) e.append(kid);
  return e;
}

function fmtSize(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = bytes, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return (i === 0 ? v.toFixed(0) : v.toFixed(v >= 100 ? 0 : 1)) + " " + units[i];
}
const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");

async function api(path, body) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Token": token },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await r.json(); } catch (e) { data = { error: "Unexpected reply from the program." }; }
  if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}

function settings() {
  const num = (id) => { const v = parseInt($(id).value, 10); return Number.isFinite(v) && v >= 0 ? v : 0; };
  return { root: $("root").value.trim(), keep: { manual: num("k-manual"), quick: num("k-quick"), auto: num("k-auto") } };
}

function showError(msg) {
  const box = $("scan-error");
  box.textContent = msg || "";
  box.hidden = !msg;
}

async function scan() {
  const seq = ++scanSeq;
  const s = settings();
  if (!s.root) { showError("Enter the saves folder first."); return; }
  $("scan").disabled = true;
  $("scan").textContent = "Scanning…";
  try {
    const data = await api("/api/scan", s);
    if (seq !== scanSeq) return; // a newer scan replaced this one
    report = data;
    showError("");
    render();
  } catch (e) {
    if (seq !== scanSeq) return;
    report = null;
    $("review").hidden = true;
    showError(e.message);
  } finally {
    if (seq === scanSeq) { $("scan").disabled = false; $("scan").textContent = "Scan"; }
  }
}

function render() {
  $("review").hidden = false;
  renderStats();
  renderGroups();
  renderFilters();
  renderSaves();
}

function stat(cls, value, label) {
  return el("div", { class: "stat " + cls }, el("b", { text: value }), el("span", { text: label }));
}

function renderStats() {
  const t = report.totals;
  const stats = $("stats");
  stats.replaceChildren(
    stat("", String(t.total), "saves found (" + fmtSize(t.total_bytes) + ")"),
    stat("keep", String(t.keep), "will be kept"),
    stat("prot", String(t.protect), "left alone"),
    stat("del", String(t.delete), "will be deleted"),
    stat("del", fmtSize(t.delete_bytes), "space freed"),
  );
  const btn = $("delete");
  btn.disabled = t.delete === 0;
  btn.textContent = t.delete === 0 ? "Nothing to delete" : "Delete " + plural(t.delete, "save") + "…";
}

function renderGroups() {
  const table = $("groups");
  const head = el("tr", null,
    ...["Character", "Profile", "Manual (kept / found)", "Quick (kept / found)", "Auto (kept / found)", "Left alone"]
      .map((h, i) => el("th", { text: h, class: i >= 2 ? "num" : "" })));
  const rows = report.groups.map((g) => el("tr", null,
    el("td", { text: g.character }),
    el("td", { text: g.profile, class: "muted" }),
    ...["manual", "quick", "auto"].map((k) =>
      el("td", { class: "num", text: g[k].keep + " / " + g[k].total })),
    el("td", { class: "num", text: String(g.protect) })));
  table.replaceChildren(el("thead", null, head), el("tbody", null, ...rows));
}

function renderFilters() {
  const sel = $("f-char");
  const current = sel.value;
  const chars = [...new Set(report.saves.map((s) => s.character))].sort((a, b) => a.localeCompare(b));
  sel.replaceChildren(el("option", { value: "", text: "All characters" }),
    ...chars.map((c) => el("option", { value: c, text: c })));
  sel.value = chars.includes(current) ? current : "";
}

function visibleSaves() {
  const c = $("f-char").value, k = $("f-kind").value, a = $("f-action").value;
  const q = $("f-text").value.trim().toLowerCase();
  let list = report.saves.filter((s) =>
    (!c || s.character === c) && (!k || s.kind === k) && (!a || s.action === a) &&
    (!q || s.name.toLowerCase().includes(q)));
  if (sort) {
    const col = COLUMNS.find((x) => x.key === sort.key);
    list = list.map((s, i) => [s, i]).sort((x, y) => {
      const a1 = col.val(x[0]), b1 = col.val(y[0]);
      if (a1 == null && b1 == null) return x[1] - y[1];
      if (a1 == null) return 1;       // empty values always last
      if (b1 == null) return -1;
      if (a1 < b1) return -sort.dir;
      if (a1 > b1) return sort.dir;
      return x[1] - y[1];
    }).map((p) => p[0]);
  }
  return list;
}

function renderSaves() {
  const table = $("saves");
  const head = el("tr", null, ...COLUMNS.map((col) => {
    const active = sort && sort.key === col.key;
    const arrow = active ? (sort.dir === 1 ? " ▲" : " ▼") : "";
    const th = el("th", { class: "sortable" + (col.num ? " num" : ""), text: col.label + arrow,
                          tabindex: "0", role: "button", "aria-sort": active ? (sort.dir === 1 ? "ascending" : "descending") : "none" });
    const go = () => {
      if (sort && sort.key === col.key) sort = { key: col.key, dir: -sort.dir };
      else sort = { key: col.key, dir: col.desc ? -1 : 1 };
      renderSaves();
    };
    th.addEventListener("click", go);
    th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
    return th;
  }));
  const list = visibleSaves();
  const shown = list.slice(0, MAX_ROWS);
  const rows = shown.map((s) => el("tr", { title: s.reason },
    el("td", null, el("span", { class: "badge " + s.action, text: ACTION_LABEL[s.action] })),
    el("td", { text: s.character }),
    el("td", { text: KIND_LABEL[s.kind] }),
    el("td", { text: s.name }),
    el("td", { class: "num", text: s.playtime || "-" }),
    el("td", { class: "num", text: s.counter != null ? String(s.counter) : "-" }),
    el("td", { class: "num", text: new Date(s.mtime * 1000).toLocaleString() }),
    el("td", { class: "num", text: fmtSize(s.size) })));
  table.replaceChildren(el("thead", null, head), el("tbody", null, ...rows));
  $("row-note").textContent = list.length > MAX_ROWS
    ? "Showing the first " + MAX_ROWS + " of " + list.length + " rows. Use the filters to narrow it down."
    : "Showing " + plural(list.length, "row") + ". Hover a row to see why it is kept or deleted. Click a column title to sort.";
}

// ---- deleting
function openConfirm() {
  const t = report.totals;
  $("confirm-text").textContent = "This will permanently delete " + plural(t.delete, "save folder") +
    " (" + fmtSize(t.delete_bytes) + ") and keep " + t.keep + ". Saves marked \"Left alone\" are not touched.";
  $("confirm-check").checked = false;
  $("confirm-go").disabled = true;
  $("confirm").showModal();
}

async function doDelete() {
  const s = settings();
  const expected = report.totals.delete;
  $("confirm").close();
  $("delete").disabled = true;
  $("msg").replaceChildren(el("p", { class: "muted", text: "Deleting…" }));
  try {
    const res = await api("/api/delete", { root: s.root, keep: s.keep, expected_count: expected });
    const box = el("div", { class: "ok", text: "Deleted " + plural(res.deleted, "save") + ", freed " + fmtSize(res.freed_bytes) + "." });
    const parts = [box];
    if (res.errors.length) {
      parts.push(el("p", { class: "error", text: plural(res.errors.length, "folder") + " could not be deleted (is BG3 still running?): " +
        res.errors.slice(0, 5).map((e) => e.folder + " (" + e.error + ")").join("; ") }));
    }
    $("msg").replaceChildren(...parts);
  } catch (e) {
    $("msg").replaceChildren(el("p", { class: "error", text: e.message }));
  }
  await scan();
}

// ---- wiring
$("scan").addEventListener("click", scan);
$("root").addEventListener("keydown", (e) => { if (e.key === "Enter") scan(); });
for (const id of ["k-manual", "k-quick", "k-auto"]) {
  $(id).addEventListener("input", () => { clearTimeout(debounce); debounce = setTimeout(() => { if (report) scan(); }, 300); });
}
for (const id of ["f-char", "f-kind", "f-action"]) $(id).addEventListener("change", () => report && renderSaves());
$("f-text").addEventListener("input", () => report && renderSaves());
$("delete").addEventListener("click", openConfirm);
$("confirm-cancel").addEventListener("click", () => $("confirm").close());
$("confirm-check").addEventListener("change", (e) => { $("confirm-go").disabled = !e.target.checked; });
$("confirm-go").addEventListener("click", doDelete);
$("quit").addEventListener("click", async () => {
  try { await api("/api/quit"); } catch (e) { /* already gone */ }
  document.body.replaceChildren(el("main", null, el("section", { class: "card" },
    el("h2", { text: "BG3 Save Pruner has stopped." }), el("p", { text: "You can close this tab." }))));
});

(async function init() {
  try {
    const info = await api("/api/info");
    $("k-manual").value = info.default_keep.manual;
    $("k-quick").value = info.default_keep.quick;
    $("k-auto").value = info.default_keep.auto;
    $("root").value = info.default_root || "";
    if (info.root_exists) scan();
    else showError(info.default_root
      ? "The usual BG3 folder wasn't found on this computer. Type or paste the path to your saves folder above."
      : "Type or paste the path to your BG3 saves folder above.");
  } catch (e) {
    showError("Can't talk to the program. Open the page using the link it printed (it ends with ?t=…). " + e.message);
  }
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
