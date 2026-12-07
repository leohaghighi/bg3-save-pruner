import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bg3_save_pruner as bsp  # noqa: E402


def make_save(story, folder, mtime=1_700_000_000, lsv=True, size=10):
    path = os.path.join(story, folder)
    os.makedirs(path)
    base = folder.split("__", 1)[-1]
    if lsv:
        with open(os.path.join(path, base + ".lsv"), "wb") as f:
            f.write(b"x" * size)
        os.utime(os.path.join(path, base + ".lsv"), (mtime, mtime))
    with open(os.path.join(path, base + ".WebP"), "wb") as f:
        f.write(b"w" * 5)
    os.utime(path, (mtime, mtime))
    return path


def build_fixture(root):
    """Names copied from the user's screenshots (two characters, one profile)."""
    story = os.path.join(root, "Public", "Savegames", "Story")
    os.makedirs(story)
    names = []
    # draco: 10 quick saves, 3 autosaves, 8 manual with playtime, 1 custom-named manual
    for i, n in enumerate(range(740, 750)):
        names.append("draco-%d__QuickSave_%d" % (9000 + i, n))
    for i, n in enumerate((91, 92, 93)):
        names.append("draco-%d__AutoSave_%d" % (8000 + i, n))
    for i, label in enumerate(["Arcane Tower - 16h 56m", "Arcane Tower - 17h 28m", "Underdark - 19h 07m",
                               "Abandoned Refuge - 27h 01m", "Grymforge - 29h 07m", "Devils Den - 73h 34m",
                               "Sharess Caress - 72h 51m", "Campsite - 72h 20m"]):
        names.append("draco-%d__%s" % (7000 + i, label))
    names.append("draco-6000__DDD1243")
    # Leo: all with the SAME (copied) timestamp, like the screenshot
    names += ["Leo-01912420106__QuickSave_800", "Leo-2712420107__AutoSave_73", "Leo-12124121041__AutoSave_67",
              "Leo-0112321955__Abandoned Refuge - 15h 26m", "Leo-11212491040__Gauntlet of Shar - 58h 38m",
              "Leo-28112419102__Self-Same Trial - 56h 20m", "Leo-17312323836__Forest - 8h 14m",
              "Leo-24112320841__The Hollow - 6h 01m", "Leo-0112319827__The Hollow - 5h 06m"]
    for n in names:
        make_save(story, n, mtime=1_700_000_000)
    # junk that must never be touched
    os.makedirs(os.path.join(story, "random folder"))
    make_save(story, "draco-5555__Broken Save - 1h 00m", lsv=False)
    with open(os.path.join(story, "stray.txt"), "w") as f:
        f.write("hi")
    return story


class ParseTests(unittest.TestCase):
    def test_kinds_and_playtime(self):
        p = bsp.parse_folder_name("draco-131262346__QuickSave_750")
        self.assertEqual((p["character"], p["kind"], p["counter"]), ("draco", "quick", 750))
        p = bsp.parse_folder_name("draco-35312622423__AutoSave_91")
        self.assertEqual((p["kind"], p["counter"]), ("auto", 91))
        p = bsp.parse_folder_name("draco-1131261135__Abandoned Refuge - 27h 01m")
        self.assertEqual((p["kind"], p["playtime_min"]), ("manual", 27 * 60 + 1))
        p = bsp.parse_folder_name("Leo-28112419102__Self-Same Trial - 56h 20m")
        self.assertEqual((p["character"], p["playtime_min"]), ("Leo", 56 * 60 + 20))
        p = bsp.parse_folder_name("Leo-13112321947__DDD1243")
        self.assertEqual((p["kind"], p["playtime_min"]), ("manual", None))

    def test_dashed_character_and_odd_names(self):
        p = bsp.parse_folder_name("Mary-Jane-123__QuickSave_5")
        self.assertEqual(p["character"], "Mary-Jane")
        self.assertIsNone(bsp.parse_folder_name("random folder"))
        p = bsp.parse_folder_name("X-1__Camp - 45m")
        self.assertEqual(p["playtime_min"], 45)
        p = bsp.parse_folder_name("X-1__Camp - 1h 75m")
        self.assertIsNone(p["playtime_min"])

    def test_format_playtime(self):
        self.assertEqual(bsp.format_playtime(27 * 60 + 1), "27h 01m")
        self.assertEqual(bsp.format_playtime(None), "")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.story = build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, keep):
        _dirs, saves = bsp.read_saves(self.root)
        bsp.make_plan(saves, keep)
        return saves

    def names(self, saves, character, kind, action):
        return sorted(s.name for s in saves if s.character == character and s.kind == kind and s.action == action)

    def test_keeps_newest_quick_by_number(self):
        saves = self.plan({"manual": 5, "quick": 5, "auto": 0})
        self.assertEqual(self.names(saves, "draco", "quick", "keep"),
                         ["QuickSave_745", "QuickSave_746", "QuickSave_747", "QuickSave_748", "QuickSave_749"])
        self.assertEqual(len(self.names(saves, "draco", "quick", "delete")), 5)

    def test_keeps_newest_manual_by_playtime_not_date(self):
        saves = self.plan({"manual": 3, "quick": 5, "auto": 0})
        self.assertEqual(self.names(saves, "draco", "manual", "keep"),
                         ["Campsite - 72h 20m", "Devils Den - 73h 34m", "Sharess Caress - 72h 51m"])
        # Leo's saves all share one timestamp; playtime still decides
        self.assertEqual(self.names(saves, "Leo", "manual", "keep"),
                         sorted(["Gauntlet of Shar - 58h 38m", "Self-Same Trial - 56h 20m", "Abandoned Refuge - 15h 26m"]))

    def test_groups_are_per_character(self):
        saves = self.plan({"manual": 1, "quick": 1, "auto": 1})
        self.assertEqual(self.names(saves, "Leo", "quick", "keep"), ["QuickSave_800"])
        self.assertEqual(self.names(saves, "draco", "auto", "keep"), ["AutoSave_93"])
        self.assertEqual(self.names(saves, "Leo", "auto", "keep"), ["AutoSave_73"])

    def test_autosaves_default_zero_deletes_all(self):
        saves = self.plan(bsp.DEFAULT_KEEP)
        self.assertEqual(len(self.names(saves, "draco", "auto", "delete")), 3)
        self.assertEqual(len(self.names(saves, "Leo", "auto", "delete")), 2)

    def test_protected_never_deleted(self):
        saves = self.plan({"manual": 0, "quick": 0, "auto": 0})
        protected = {s.folder for s in saves if s.action == "protect"}
        self.assertIn("random folder", protected)
        self.assertIn("draco-5555__Broken Save - 1h 00m", protected)  # no .lsv inside
        self.assertIn("draco-6000__DDD1243", protected)  # manual save with no playtime
        self.assertTrue(all(s.action == "delete" for s in saves if s.action != "protect"))

    def test_keep_more_than_exist(self):
        saves = self.plan({"manual": 99, "quick": 99, "auto": 99})
        self.assertFalse([s for s in saves if s.action == "delete"])

    def test_bad_keep_values_are_clamped(self):
        self.assertEqual(bsp.normalise_keep({"manual": -3, "quick": "x", "auto": None}),
                         {"manual": 0, "quick": 5, "auto": 0})


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.story = build_fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_matches_plan_and_leaves_rest(self):
        keep = {"manual": 5, "quick": 5, "auto": 0}
        report = bsp.build_report(self.root, keep)
        expected = report["totals"]["delete"]
        before = set(os.listdir(self.story))
        res = bsp.delete_planned(self.root, keep, expected)
        self.assertEqual(res["deleted"], expected)
        self.assertEqual(res["errors"], [])
        after = set(os.listdir(self.story))
        self.assertEqual(len(before) - len(after), expected)
        self.assertIn("random folder", after)
        self.assertIn("stray.txt", after)
        again = bsp.build_report(self.root, keep)
        self.assertEqual(again["totals"]["delete"], 0)
        # draco keeps exactly 5 quick saves
        quick = [s for s in again["saves"] if s["character"] == "draco" and s["kind"] == "quick"]
        self.assertEqual(len(quick), 5)

    def test_refuses_if_plan_changed(self):
        keep = {"manual": 5, "quick": 5, "auto": 0}
        with self.assertRaises(bsp.PlanChanged):
            bsp.delete_planned(self.root, keep, 1)
        self.assertTrue(os.path.isdir(os.path.join(self.story, "draco-9000__QuickSave_740")))

    def test_multiple_profiles_scanned_from_playerprofiles(self):
        other = os.path.join(self.root, "Second", "Savegames", "Story")
        os.makedirs(other)
        make_save(other, "Zed-1__QuickSave_1")
        make_save(other, "Zed-2__QuickSave_2")
        report = bsp.build_report(self.root, {"manual": 5, "quick": 1, "auto": 0})
        profiles = {g["profile"] for g in report["groups"]}
        self.assertEqual(profiles, {"Public", "Second"})
        zed = [s for s in report["saves"] if s["character"] == "Zed"]
        self.assertEqual({s["name"]: s["action"] for s in zed}, {"QuickSave_1": "delete", "QuickSave_2": "keep"})

    def test_root_variants(self):
        self.assertEqual(len(bsp.find_story_dirs(self.root)), 1)
        self.assertEqual(len(bsp.find_story_dirs(os.path.join(self.root, "Public"))), 1)
        self.assertEqual(len(bsp.find_story_dirs(self.story)), 1)
        with self.assertRaises(bsp.ScanError):
            bsp.find_story_dirs(os.path.join(self.root, "nope"))
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        with self.assertRaises(bsp.ScanError):
            bsp.find_story_dirs(empty)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinked_folder_is_not_followed(self):
        outside = tempfile.mkdtemp()
        try:
            with open(os.path.join(outside, "precious.txt"), "w") as f:
                f.write("keep me")
            os.symlink(outside, os.path.join(self.story, "evil-1__QuickSave_1"))
            bsp.delete_planned(self.root, {"manual": 0, "quick": 0, "auto": 0},
                               bsp.build_report(self.root, {"manual": 0, "quick": 0, "auto": 0})["totals"]["delete"])
            self.assertTrue(os.path.exists(os.path.join(outside, "precious.txt")))
        finally:
            import shutil
            shutil.rmtree(outside, ignore_errors=True)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.story = build_fixture(cls.tmp.name)
        cls.server = bsp.make_server(0, cls.tmp.name)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def post(self, path, body, token=None, host=None, ctype="application/json"):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", ctype)
        req.add_header("X-Token", self.server.token if token is None else token)
        if host:
            req.remove_header("Host")
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_page_served(self):
        with urllib.request.urlopen(self.base + "/") as r:
            html = r.read().decode()
        self.assertIn("BG3 Save Pruner", html)

    def test_bad_token_and_host_and_type(self):
        self.assertEqual(self.post("/api/scan", {"root": self.tmp.name}, token="nope")[0], 403)
        self.assertEqual(self.post("/api/scan", {"root": self.tmp.name}, host="evil.example")[0], 403)
        self.assertEqual(self.post("/api/scan", {"root": self.tmp.name}, ctype="text/plain")[0], 415)

    def test_scan_and_errors(self):
        status, data = self.post("/api/info", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["default_keep"], {"manual": 5, "quick": 5, "auto": 0})
        status, data = self.post("/api/scan", {"root": self.tmp.name, "keep": {"manual": 5, "quick": 5, "auto": 0}})
        self.assertEqual(status, 200)
        self.assertEqual(data["totals"]["total"], len(data["saves"]))
        status, data = self.post("/api/scan", {"root": os.path.join(self.tmp.name, "missing")})
        self.assertEqual(status, 400)
        self.assertIn("doesn't exist", data["error"])

    def test_delete_wrong_count_is_refused(self):
        status, data = self.post("/api/delete", {"root": self.tmp.name, "keep": {"manual": 5, "quick": 5, "auto": 0},
                                                 "expected_count": 1})
        self.assertEqual(status, 409)


if __name__ == "__main__":
    unittest.main()
