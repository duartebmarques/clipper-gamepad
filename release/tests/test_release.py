"""Unit tests of release/release.py: the packaging helpers (no git, no build)."""
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import release  # noqa: E402


class Helpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text="x", mode=0o644):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def test_pairs_refuse_a_line_without_dest(self):
        p = self.put("pairs.txt", "tools/a.py\n")
        with self.assertRaises(release.ReleaseError):
            release.read_pairs(p)

    def test_pairs_skip_comments_and_blanks(self):
        p = self.put("pairs.txt", "# note\n\ntools/a.py = a.py  # why\n")
        self.assertEqual(release.read_pairs(p), [("tools/a.py", "a.py")])

    def test_targz_same_input_same_bytes(self):
        a = self.put("src/one.txt", "1")
        b = self.put("src/two.txt", "2", mode=0o755)
        out1, out2 = os.path.join(self.d, "1.tgz"), os.path.join(self.d, "2.tgz")
        for out in (out1, out2):
            release.write_targz(out, "top", [("one.txt", a), ("sub/two.txt", b)], 1700000000)
        with open(out1, "rb") as f1, open(out2, "rb") as f2:
            self.assertEqual(f1.read(), f2.read())
        with tarfile.open(out1, "r:gz") as tf:
            self.assertEqual(tf.getnames(), ["top/one.txt", "top/sub/two.txt"])
            self.assertTrue(all(m.uid == 0 and m.uname == "" and m.mtime == 1700000000 for m in tf.getmembers()))
            self.assertEqual(tf.getmember("top/sub/two.txt").mode, 0o755)

    def test_zip_fixed_stamp(self):
        a = self.put("stage/clipper-gamepad/main.py", "print(1)")
        out = os.path.join(self.d, "z.zip")
        release.write_zip(out, [("clipper-gamepad/main.py", a)], 1700000000)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.namelist(), ["clipper-gamepad/main.py"])
            self.assertEqual(z.getinfo("clipper-gamepad/main.py").date_time, (2023, 11, 14, 22, 13, 20))

    def test_leftovers_are_refused(self):
        a = self.put("x.txt")
        out = os.path.join(self.d, "bad.zip")
        release.write_zip(out, [("clipper-gamepad/node_modules/x.js", a)], 1700000000)
        with self.assertRaises(release.ReleaseError):
            release.check_no_leftovers(out)

    def test_linux_members_glob_and_dest(self):
        src = os.path.join(self.d, "src")
        self.put("src/tools/gamepad.py")
        self.put("src/layouts/racing.json")
        self.put("src/layouts/other.json")
        self.put("src/layouts/README.md")
        orig = release.read_pairs
        release.read_pairs = lambda _p: [("tools/gamepad.py", "gamepad.py"), ("layouts/*.json", "layouts/")]
        try:
            got = [arc for arc, _ in release.linux_members(src)]
        finally:
            release.read_pairs = orig
        self.assertEqual(got, ["gamepad.py", "layouts/other.json", "layouts/racing.json"])


class AppImage(unittest.TestCase):
    """check_appimage on a small stand-in tree."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        self.appdir, self.src = os.path.join(self.d, "AppDir"), os.path.join(self.d, "src")
        self.app = os.path.join(self.appdir, "resources", "app")
        for rel in release.APPIMAGE_FILES:
            for base in (self.src, self.app):
                self.put(os.path.join(base, rel), rel)
        self.put(os.path.join(self.app, "desktop", "page.js"), "x")
        self.put(os.path.join(self.app, "package.json"), '{"version": "1.2.3"}')
        self.image = os.path.join(self.d, "a.AppImage")
        self.head(b"\x7fELF\x02\x01\x01\x00AI\x02")

    def put(self, p, text):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def head(self, data, mode=0o755):
        with open(self.image, "wb") as f:
            f.write(data)
        os.chmod(self.image, mode)

    def check(self):
        release.check_appimage(self.image, self.appdir, self.src, "1.2.3")

    def refused(self, why):
        with self.assertRaises(release.ReleaseError) as cm:
            self.check()
        self.assertIn(why, str(cm.exception))

    def test_a_good_one_passes(self):
        self.check()

    def test_not_an_appimage(self):
        self.head(b"\x7fELF\x02\x01\x01\x00\x00\x00\x00")
        self.refused("not an executable AppImage")
        self.head(b"\x7fELF\x02\x01\x01\x00AI\x02", 0o644)
        self.refused("not an executable AppImage")

    def test_another_backend_a_leftover_or_a_missing_file(self):
        self.put(os.path.join(self.app, "decky", "main.py"), "a fork")
        self.refused("decky/main.py is not the commit's")
        self.put(os.path.join(self.app, "decky", "main.py"), "decky/main.py")
        self.put(os.path.join(self.app, "tools", "__pycache__", "x.pyc"), "x")
        self.refused("x.pyc")
        os.remove(os.path.join(self.app, "tools", "__pycache__", "x.pyc"))
        os.remove(os.path.join(self.app, "desktop", "bridge.py"))
        self.refused("desktop/bridge.py")

    def test_another_version(self):
        self.put(os.path.join(self.app, "package.json"), '{"version": "1.2.4"}')
        self.refused("another version")


class Review2Fixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def dev(self):
        return mock.patch.object(release, "dev_identities",
                                 return_value=({"dev@example.invalid"}, {"Devname"}))

    def test_one_letter_author_name_is_no_deny_word(self):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "-C", self.d, "init", "-q"], check=True, env=env)
        for name, email in (("t", "short@example.invalid"), ("Devname", "dev@example.invalid")):
            who = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
                   "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
            subprocess.run(["git", "-C", self.d, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + os.devnull,
                            "commit", "-q", "--allow-empty", "-m", "c"], check=True, env={**env, **who})
        with mock.patch.object(release, "DENY_GENERIC", os.devnull):   # that list is not in the public tree
            patterns = [rx for _, rx in release.private_values(self.d)]

        def refused(data):
            return any(rx.search(data) for rx in patterns)

        self.assertFalse(refused(b"don't"))
        self.assertTrue(refused(b"by Devname."))
        self.assertTrue(refused(b"short@example.invalid"))   # the short name's e-mail stays refused

    def public_patterns(self):
        """Deny patterns of a source repository whose origin is a private sibling of the public one."""
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "Devname", "GIT_AUTHOR_EMAIL": "dev@example.invalid",
               "GIT_COMMITTER_NAME": "Devname", "GIT_COMMITTER_EMAIL": "dev@example.invalid"}
        for args in (["init", "-q"], ["remote", "add", "origin", "https://github.com/someowner/tool-private.git"],
                     ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + os.devnull,
                      "commit", "-q", "--allow-empty", "-m", "c"]):
            subprocess.run(["git", "-C", self.d, *args], check=True, env=env)
        for p in (mock.patch.object(release, "PUBLIC_URL", "https://github.com/someowner/tool"),
                  mock.patch.object(release, "DENY_GENERIC", os.devnull)):
            p.start()
            self.addCleanup(p.stop)
        return release.private_values(self.d)

    def test_the_public_address_and_paths_under_it_pass(self):
        patterns = self.public_patterns()
        for text in (b"https://github.com/someowner/tool", b"see https://github.com/someowner/tool.\n",
                     b"[Issues](https://github.com/someowner/tool/issues)",
                     b"https://github.com/someowner/tool/releases/tag/v1.0.0", b"<https://github.com/someowner/tool#a>"):
            with self.subTest(text=text):
                self.assertEqual(release.private_hits(patterns, text), [])

    def test_the_owner_elsewhere_and_the_source_repository_stay_refused(self):
        patterns = self.public_patterns()
        for text in (b"by someowner", b"github.com/someowner/tool", b"https://github.com/someowner",
                     b"https://github.com/someowner/other", b"https://github.com/someowner/tools",
                     b"https://github.com/someowner/tool.git", b"https://github.com/someowner/tool-private",
                     b"https://github.com/someowner/tool-private.git", b"clone tool-private",
                     b"https://github.com/someowner/tool/tree/tool-private",
                     b"https://github.com/someowner/tool and someowner"):
            with self.subTest(text=text):
                self.assertNotEqual(release.private_hits(patterns, text), [])

    def test_the_public_address_is_this_product(self):
        self.assertRegex(release.PUBLIC_URL, r"^https://github\.com/[^/]+/clipper-gamepad$")

    def test_version_must_be_the_whole_string(self):
        self.assertIsNotNone(release.VERSION_RE.fullmatch("1.2.3"))
        self.assertIsNone(release.VERSION_RE.fullmatch("\u0661.2.3"))
        with self.assertRaises(release.ReleaseError) as cm:       # build's own check, before any side effect
            release.build("1.2.3\n", self.d, self.d, None)
        self.assertIn("version must look like", str(cm.exception))

    def test_dev_author_is_refused_without_printing_it(self):
        with self.dev():
            with self.assertRaises(release.ReleaseError) as cm:
                release.check_author("Anyone", "DEV@example.invalid", False)
            self.assertNotIn("dev@example.invalid", str(cm.exception))
            with self.assertRaises(release.ReleaseError):
                release.check_author("Devname", "x@example.invalid", False)

    def test_dev_author_accepted_with_flag_and_other_authors_pass(self):
        with self.dev():
            release.check_author("Devname", "dev@example.invalid", True)
            release.check_author("Public", "p@example.invalid", False)

    def test_export_stops_before_writing_for_dev_author(self):
        dest = os.path.join(self.d, "new")
        with self.dev():
            with self.assertRaises(release.ReleaseError):
                release.export(dest, "Devname <dev@example.invalid>")
        self.assertFalse(os.path.exists(dest))

    def test_export_destination_that_is_a_file_is_one_fail_line(self):
        import contextlib, io
        f = os.path.join(self.d, "afile")
        open(f, "w").close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = release.main(["export", f, "--author", "A <a@example.invalid>"])
        self.assertEqual(rc, 1)
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertTrue(out.getvalue().startswith("release: FAIL "))

    def test_work_folder_guard(self):
        work = os.path.join(self.d, "work")
        os.makedirs(work)
        keep = os.path.join(work, "precious.txt")
        open(keep, "w").close()
        with self.assertRaises(release.ReleaseError):
            release.prepare_work(work)
        self.assertTrue(os.path.exists(keep))
        os.remove(keep)
        release.prepare_work(work)                      # empty folder: taken over
        self.assertTrue(os.path.exists(os.path.join(work, release.WORK_MARKER)))
        open(os.path.join(work, "old-run.txt"), "w").close()
        release.prepare_work(work)                      # folder with our marker: cleared
        self.assertEqual(os.listdir(work), [release.WORK_MARKER])


if __name__ == "__main__":
    unittest.main()
