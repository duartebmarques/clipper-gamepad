#!/usr/bin/env python3
"""Packages Clipper Gamepad release assets from a clean commit (stdlib only).

  release.py build <version> [--dist DIR] [--work DIR] [--node-modules DIR]
      Refuses a dirty tree. Unpacks git archive HEAD into a work folder, runs the
      checks there (unit tests, decky/build.sh, desktop/build.sh), then writes DIST/<version>/:
        clipper-gamepad-decky-<version>.zip    Steam Deck plugin (Decky install-from-ZIP)
        clipper-gamepad-linux-<version>.tar.gz  Linux command line (flat tools, layouts, udev)
        clipper-gamepad-<version>-x86_64.AppImage  Linux desktop window (desktop/build.sh)
        SHA256SUMS                              checksums of the three assets
        RELEASE-NOTES.md                        release/notes.md.in with the version filled in
      Same commit -> same bytes (fixed timestamps, sorted entries, no owner names).

Prints `release: OK ...` and exits 0, or `release: FAIL <why>` and exits 1.
"""
import argparse
import fnmatch
import glob
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
NAME = "clipper-gamepad"
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")   # use fullmatch: "1.2.3\n" must fail
WORK_MARKER = ".release-work"   # written into every --work folder this tool creates
# The one address in exported files that may name the repository owner: itself and paths under it, nothing that only
# begins like it (another repository, a suffix).
PUBLIC_URL = "https://github.com/duartebmarques/clipper-gamepad"
MIN_NAME = 3   # a shorter author name identifies nobody and matches ordinary text; e-mails are always checked

STAGED_IMPORT = r'''
import sys, types, logging, importlib.util
sys.modules["decky"] = types.SimpleNamespace(logger=logging.getLogger("x"))
spec = importlib.util.spec_from_file_location("m", sys.argv[1]); m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
assert m.gamepad.__file__.startswith(sys.argv[2]), m.gamepad.__file__
names = [e["name"] for e in m.list_layouts_sync()["layouts"]]
assert "racing" in names, names
print("release: unzipped plugin imports", m.gamepad.__file__, "layouts", names)
'''


class ReleaseError(Exception):
    pass


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if r.returncode:
        raise ReleaseError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def run(cmd, cwd, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env)
    if r.returncode:
        raise ReleaseError(f"check failed (exit {r.returncode}): {' '.join(cmd)}")


def entries(path, need_right):
    """Lines of `left=right` (or just `left` when need_right is False); `#` starts a comment."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            left, sep, right = line.partition("=")
            left, right = left.strip(), right.strip()
            if not left or (need_right and not (sep and right)):
                raise ReleaseError(f"{os.path.basename(path)}: bad line {line!r}")
            out.append((left, right or left))
    return out


def read_pairs(path):
    return entries(path, need_right=True)


def linux_members(src):
    """(path in archive, file on disk), sorted. A dest ending in '/' takes the matched file's name."""
    members = {}
    for source, dest in read_pairs(os.path.join(HERE, "linux-files.txt")):
        matches = sorted(m for m in glob.glob(os.path.join(src, source)) if os.path.isfile(m))
        if not matches:
            raise ReleaseError(f"linux-files.txt: nothing matches {source}")
        for m in matches:
            arc = dest + os.path.basename(m) if dest.endswith("/") else dest
            if arc in members:
                raise ReleaseError(f"linux-files.txt: {arc} listed twice")
            members[arc] = m
    return sorted(members.items())


def decky_members(stage):
    """(path in zip, file) for the staged plugin folder, without caches."""
    out = []
    base = os.path.dirname(stage)
    for root, dirs, files in os.walk(stage):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for f in files:
            if f.endswith(".pyc"):
                continue
            full = os.path.join(root, f)
            out.append((os.path.relpath(full, base).replace(os.sep, "/"), full))
    return sorted(out)


def file_mode(path):
    return 0o755 if os.stat(path).st_mode & 0o111 else 0o644


def write_zip(out_path, members, mtime):
    stamp = time.gmtime(mtime)[:6]
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for arc, path in members:
            info = zipfile.ZipInfo(arc, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = file_mode(path) << 16
            with open(path, "rb") as f:
                z.writestr(info, f.read())


def write_targz(out_path, top, members, mtime):
    with open(out_path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            for arc, path in members:
                with open(path, "rb") as f:
                    data = f.read()
                info = tarfile.TarInfo(f"{top}/{arc}")
                info.size = len(data)
                info.mtime = mtime
                info.mode = file_mode(path)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                tf.addfile(info, io.BytesIO(data))


def names_in(archive):
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            return z.namelist()
    with tarfile.open(archive, "r:gz") as tf:
        return tf.getnames()


def check_no_leftovers(archive):
    bad = [n for n in names_in(archive) if {"node_modules", "__pycache__"} & set(n.split("/"))]
    if bad:
        raise ReleaseError(f"{os.path.basename(archive)} holds build leftovers: {bad[:3]}")


# What the AppImage holds of this repo under resources/app/, at the same paths; page.js and package.json are built.
APPIMAGE_FILES = ["decky/main.py", "desktop/bridge.py", "desktop/index.html", "desktop/main.js", "desktop/preload.js",
                  "layouts/racing.json", "layouts/standard.json", "tools/bragi_proto.py", "tools/gamepad.py",
                  "tools/osplat.py", "tools/osplat_linux.py", "udev/70-clipper.rules", "LICENSE"]


def check_appimage(image, appdir, src, version):
    """The AppImage is an executable file with the AppImage type 2 mark; its program files are the commit's own, and
    nothing else is among them."""
    with open(image, "rb") as f:
        head = f.read(11)
    if head[:4] != b"\x7fELF" or head[8:11] != b"AI\x02" or not os.stat(image).st_mode & 0o111:
        raise ReleaseError(f"{os.path.basename(image)} is not an executable AppImage")
    app = os.path.join(appdir, "resources", "app")
    got = {os.path.relpath(os.path.join(r, f), app).replace(os.sep, "/") for r, _d, fs in os.walk(app) for f in fs}
    if got != {*APPIMAGE_FILES, "desktop/page.js", "package.json"}:
        raise ReleaseError(f"the AppImage's program files differ from the list: "
                           f"{sorted(got ^ {*APPIMAGE_FILES, 'desktop/page.js', 'package.json'})}")
    for rel in APPIMAGE_FILES:
        with open(os.path.join(app, rel), "rb") as a, open(os.path.join(src, rel), "rb") as b:
            if a.read() != b.read():
                raise ReleaseError(f"the AppImage's {rel} is not the commit's")
    with open(os.path.join(app, "package.json"), encoding="utf-8") as f:
        if json.load(f)["version"] != version:
            raise ReleaseError("the AppImage has another version")


def prepare_work(work):
    """Empty the --work folder for this run. Only a folder this tool made (marker) or an empty one is taken over."""
    if os.path.lexists(work):
        if not os.path.isdir(work):
            raise ReleaseError("--work is not a folder")
        if os.listdir(work) and WORK_MARKER not in os.listdir(work):
            raise ReleaseError("--work is not empty and was not made by release.py; choose an empty folder")
        shutil.rmtree(work)
    os.makedirs(work)
    with open(os.path.join(work, WORK_MARKER), "w", encoding="utf-8") as f:
        f.write("release.py work folder: safe to delete\n")


def build(version, dist, work, node_modules):
    if not VERSION_RE.fullmatch(version):
        raise ReleaseError(f"version must look like 1.2.3, got {version!r}")
    if shutil.which("node") is None:
        raise ReleaseError("node not found: put ~/.local/bin on PATH (decky/build.sh needs Node.js)")
    if shutil.which("mksquashfs") is None:
        raise ReleaseError("mksquashfs not found: install squashfs-tools (desktop/build.sh packs the AppImage with it)")
    if git(REPO, "status", "--porcelain"):
        raise ReleaseError("the tree is not clean: commit or stash first")
    commit = git(REPO, "rev-parse", "HEAD")
    mtime = int(git(REPO, "log", "-1", "--format=%ct", "HEAD"))

    # Clean source: exactly the committed tree, nothing from the working folder.
    prepare_work(work)
    src = os.path.join(work, "src")
    os.makedirs(src)
    data = subprocess.run(["git", "-C", REPO, "archive", "--format=tar", commit],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(src, filter="data")

    tool_v = subprocess.run([sys.executable, "-I", os.path.join(src, "tools", "gamepad.py"), "--version"],
                            capture_output=True, text=True).stdout.split()[-1:]
    with open(os.path.join(src, "decky", "package.json"), encoding="utf-8") as f:
        pkg_v = json.load(f)["version"]
    if tool_v != [version] or pkg_v != version:
        raise ReleaseError(f"version mismatch: asked {version}, gamepad.py says {tool_v or '?'}, "
                           f"decky/package.json says {pkg_v}")

    # The Node modules are big and identical to the lockfile: copy them instead of downloading again.
    nm = node_modules or os.path.join(REPO, "decky", "node_modules")
    if os.path.isdir(nm):
        shutil.copytree(nm, os.path.join(src, "decky", "node_modules"), symlinks=True)

    run([sys.executable, "-m", "unittest", "discover", "-s", "tools", "-p", "test_*.py"], cwd=src)
    # CI=1: pnpm must not stop for a yes/no question (it would wait on a terminal, or pick the default).
    run(["bash", "decky/build.sh"], cwd=src, env={**os.environ, "CI": "1"})
    stage = os.path.join(src, "decky", "out", NAME)
    if not os.path.isdir(stage):
        raise ReleaseError("decky/build.sh left no staged plugin folder")

    # build.sh zips with the current time in it; re-zip here so the same commit gives the same bytes.
    assets = os.path.join(work, "assets")
    os.makedirs(assets)
    decky_name = f"{NAME}-decky-{version}.zip"
    linux_name = f"{NAME}-linux-{version}.tar.gz"
    decky_zip = os.path.join(assets, decky_name)
    write_zip(decky_zip, decky_members(stage), mtime)

    # The unzipped plugin must import with no repo tools/ next to it.
    unz = os.path.join(work, "unzipped")
    with zipfile.ZipFile(decky_zip) as z:
        z.extractall(unz)
    settings = os.path.join(work, "settings")
    os.makedirs(settings)
    run([sys.executable, "-I", "-c", STAGED_IMPORT, os.path.join(unz, NAME, "main.py"),
         os.path.join(unz, NAME, "py_modules") + os.sep],
        cwd=work, env={**os.environ, "DECKY_PLUGIN_SETTINGS_DIR": settings})

    # The desktop window: fixed times inside, so the same commit gives the same bytes here too.
    run(["bash", "desktop/build.sh"], cwd=src, env={**os.environ, "SOURCE_DATE_EPOCH": str(mtime)})
    appimage_name = f"{NAME}-{version}-x86_64.AppImage"
    appimage = os.path.join(assets, appimage_name)
    shutil.copy2(os.path.join(src, "desktop", "out", appimage_name), appimage)
    check_appimage(appimage, os.path.join(src, "desktop", "out", "AppDir"), src, version)

    linux_top = f"{NAME}-linux-{version}"
    linux_archive = os.path.join(assets, linux_name)
    write_targz(linux_archive, linux_top, linux_members(src), mtime)
    unpacked = os.path.join(work, "unpacked-linux")
    with tarfile.open(linux_archive, "r:gz") as tf:
        tf.extractall(unpacked, filter="data")
    run([sys.executable, "-I", os.path.join(unpacked, linux_top, "gamepad.py"), "--version"], cwd=work)

    for asset in (decky_zip, linux_archive):
        check_no_leftovers(asset)

    with open(os.path.join(HERE, "notes.md.in"), encoding="utf-8") as f:
        notes = f.read().replace("@VERSION@", version)
    if "@VERSION@" in notes:
        raise ReleaseError("release notes still hold a placeholder")

    out = os.path.join(dist, version)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    sums = []
    for name in (decky_name, linux_name, appimage_name):
        shutil.copy2(os.path.join(assets, name), out)
        with open(os.path.join(out, name), "rb") as f:
            sums.append(f"{hashlib.sha256(f.read()).hexdigest()}  {name}\n")
    with open(os.path.join(out, "SHA256SUMS"), "w", encoding="utf-8") as f:
        f.writelines(sums)
    with open(os.path.join(out, "RELEASE-NOTES.md"), "w", encoding="utf-8") as f:
        f.write(notes)
    shutil.rmtree(work, ignore_errors=True)

    print(f"release: OK {version} from commit {commit[:12]} -> {out}")
    for name in sorted(os.listdir(out)):
        print(f"  {os.path.getsize(os.path.join(out, name)):>9} {name}")


PUBLIC_LIST = os.path.join(HERE, "public-files.txt")
HELD_LIST = os.path.join(HERE, "held-back.txt")
DENY_GENERIC = os.path.join(HERE, "deny-generic.txt")


def tracked(repo):
    """(path, mode, blob) of every file committed at HEAD."""
    rows = []
    for line in git(repo, "ls-tree", "-r", "HEAD").splitlines():
        meta, path = line.split("\t", 1)
        mode, kind, sha = meta.split()
        if kind == "blob":
            rows.append((path, mode, sha))
    return rows


def refused_reason(path):
    if path.startswith(("agent/", ".claude/")) or path == "CLAUDE.md":
        return "private folder"
    if path.endswith(".bin") and not path.startswith("tools/testdata/"):
        return "binary dump outside tools/testdata"
    if re.search(r"\.(log|pcap|pcapng|png|jpe?g|ppm)$", path):
        return "log, capture or picture"
    return None


def select(rows, pairs):
    """dest -> (source path, mode, blob). Each dest once; a rename needs exactly one match."""
    chosen = {}
    for src, dst in pairs:
        hits = [r for r in rows if fnmatch.fnmatchcase(r[0], src)]
        if not hits:
            raise ReleaseError(f"public-files.txt: nothing tracked matches {src}")
        if dst != src and len(hits) != 1:
            raise ReleaseError(f"public-files.txt: rename {src}={dst} must match one file")
        for path, mode, sha in hits:
            dest = dst if dst != src else path
            if dest in chosen and chosen[dest][0] != path:
                raise ReleaseError(f"public-files.txt: two files would become {dest}")
            chosen[dest] = (path, mode, sha)
    return chosen


def dev_identities(repo):
    """(e-mails in lower case, names) of every author in the source history."""
    emails = {x.strip().lower() for x in git(repo, "log", "--all", "--format=%ae").splitlines() if x.strip()}
    names = {x.strip() for x in git(repo, "log", "--all", "--format=%an").splitlines() if x.strip()}
    return emails, names


def check_author(name, email, allow_dev_author):
    """Refuse the development identity as the public author unless the user passes --allow-dev-author."""
    emails, names = dev_identities(REPO)
    if not allow_dev_author and (email.lower() in emails or name in names):
        raise ReleaseError("the author matches the development identity (value not printed); choose another "
                           "author, or pass --allow-dev-author to accept it")


def private_values(repo):
    """(kind, regex) for values that must not reach the export. Derived now from the source checkout, never stored."""
    vals = []
    emails, names = dev_identities(repo)
    for e in sorted(emails):
        vals.append(("author e-mail of the source history", re.compile(re.escape(e.encode()), re.I)))
    for n in sorted(n for n in names if len(n) >= MIN_NAME):
        vals.append(("author name of the source history",
                     re.compile(rb"(?<![A-Za-z])" + re.escape(n.encode()) + rb"(?![A-Za-z])")))
    r = subprocess.run(["git", "-C", repo, "remote", "get-url", "origin"], capture_output=True, text=True)
    url = r.stdout.strip()
    if url:
        vals.append(("repository address", re.compile(re.escape(url.encode()), re.I)))
        owner = re.search(r"[:/]([^/:]+)/[^/]+?(\.git)?$", url)
        if owner:
            vals.append(("repository owner", re.compile(rb"(?<![A-Za-z0-9])" + re.escape(owner.group(1).encode())
                                                        + rb"(?![A-Za-z0-9])", re.I)))
        repo_name = re.search(r"([^/:]+?)(\.git)?/?$", url).group(1)
        if repo_name != PUBLIC_URL.rsplit("/", 1)[1]:     # the source repository is another one than the public one
            vals.append(("source repository name", re.compile(re.escape(repo_name.encode()), re.I)))
    home = os.path.expanduser("~")
    if home and home != "/":
        vals.append(("home folder", re.compile(re.escape(home.encode()))))
    with open(DENY_GENERIC, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                vals.append((f"generic pattern {line}", re.compile(line.encode())))
    return vals


def private_hits(patterns, data):
    """(line number, kind) of every private value in a file's bytes; the public address is not one."""
    allowed = re.escape(PUBLIC_URL.encode()) + rb"(?![A-Za-z0-9_-]|\.[A-Za-z0-9_-])"
    data = re.sub(allowed, b"<public address>", data)
    return [(data.count(b"\n", 0, m.start()) + 1, kind) for kind, rx in patterns for m in rx.finditer(data)]


def parse_author(text):
    m = re.fullmatch(r"(.+?) <([^<>\s@]+@[^<>\s]+)>", text.strip())
    if not m:
        raise ReleaseError('--author must look like "Name <email>"')
    return m.group(1).strip(), m.group(2)


def export(dest, author_text, allow_dev_author=False):
    name, email = parse_author(author_text)
    dest = os.path.abspath(dest)
    if os.path.lexists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
        raise ReleaseError("the destination must be a new or empty folder")
    check_author(name, email, allow_dev_author)
    if git(REPO, "status", "--porcelain"):
        raise ReleaseError("the tree is not clean: commit or stash first")

    chosen = select(tracked(REPO), entries(PUBLIC_LIST, need_right=False))
    held = dict(entries(HELD_LIST, need_right=True))
    files = {}
    for dst, (path, mode, sha) in sorted(chosen.items()):
        if path in held:
            print(f"export: held back {path}: {held[path]}")
            continue
        why = refused_reason(path) or refused_reason(dst)
        if why:
            raise ReleaseError(f"export refused: {path} is a {why}")
        files[dst] = (path, mode, sha)

    patterns = private_values(REPO)
    short = sum(len(n) < MIN_NAME for n in dev_identities(REPO)[1])
    if short:
        print(f"export: {short} author name(s) shorter than {MIN_NAME} characters not checked in the files")
    found = []
    blobs = {}
    for dst, (path, mode, sha) in files.items():
        data = subprocess.run(["git", "-C", REPO, "cat-file", "blob", sha], capture_output=True, check=True).stdout
        blobs[dst] = data
        for kind, rx in patterns:
            if rx.search(dst.encode()):
                found.append(f"{dst} (name) {kind}")
        found.extend(f"{dst}:{line_no} {kind}" for line_no, kind in private_hits(patterns, data))
    if found:
        raise ReleaseError("export refused: private or identifying text in the files (values not printed):\n  "
                           + "\n  ".join(found[:20]) + (f"\n  ... {len(found)} in all" if len(found) > 20 else ""))

    os.makedirs(dest, exist_ok=True)
    for dst, (path, mode, sha) in files.items():
        target = os.path.join(dest, dst)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as f:
            f.write(blobs[dst])
        os.chmod(target, 0o755 if mode == "100755" else 0o644)

    # The user's global and system git config (signing, hooks, templates) must not change the result:
    # ignore both files, and turn signing and hooks off for this commit as well.
    who = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email,
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env = {**os.environ, **who}
    subprocess.run(["git", "-C", dest, "init", "-q", "-b", "main"], check=True, env=env)
    subprocess.run(["git", "-C", dest, "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", dest, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + os.devnull,
                    "commit", "-q", "-m", "Initial release tree"], check=True, env=env)
    tracked_now = set(git(dest, "ls-files").splitlines())
    if tracked_now != set(files):
        raise ReleaseError("export: the new tree does not hold exactly the listed files")
    commits = git(dest, "log", "--format=%an <%ae>").splitlines()
    print(f"export: OK {len(files)} files in {dest}; {len(commits)} commit by {name} <{email}>; not pushed")


def main(argv):
    ap = argparse.ArgumentParser(description="Package Clipper Gamepad release assets from HEAD, or export the public tree.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="package the release assets of HEAD")
    b.add_argument("version")
    b.add_argument("--dist", help="folder that gets <version>/ (default: REPO/dist)")
    b.add_argument("--work", help="scratch folder (default: REPO/dist/.work)")
    b.add_argument("--node-modules", help="decky/node_modules to copy in (default: REPO/decky/node_modules)")
    x = sub.add_parser("export", help="write the public tree (one commit, fresh history) into an empty folder")
    x.add_argument("dest")
    x.add_argument("--author", required=True, help='the public author, "Name <email>"')
    x.add_argument("--allow-dev-author", action="store_true",
                   help="accept an author that matches the development identity")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "build":
            dist = os.path.abspath(args.dist or os.path.join(REPO, "dist"))
            work = os.path.abspath(args.work or os.path.join(dist, ".work"))
            nm = os.path.abspath(args.node_modules) if args.node_modules else None
            build(args.version, dist, work, nm)
        else:
            export(args.dest, args.author, args.allow_dev_author)
    except (ReleaseError, OSError) as e:
        print(f"release: FAIL {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
