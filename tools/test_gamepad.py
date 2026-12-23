import json, os, re, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bragi_proto as bp
import gamepad
import osplat_linux

ROOT = gamepad.ROOT
BK = os.path.join(ROOT, "agent", "research", "backup-2026-12-12")
RACING4 = '{"w": "rt", "s": "lt", "a": "ls_left", "d": "ls_right"}'
# The layout device test E1 applied to profile 3 (tools/testdata/test-typing.json; not a user layout).
TEST_TYPING = ('{"lshift": "key:lshift", "lctrl": "key:lctrl", "a": "key:a", "s": "key:s", '
               '"capslock": "key:capslock", "b": "key:a"}')
# The layout first verified on the device, written out by hand.
LAYOUT_PY_REMAPS = ["6e070500000000000900", "6e070500000000000800", "6e070500000000001000", "6e070500000000001100"]
LAYOUT_PY_AMAP = ("75000000" "1a010000c46d410000000000" "16010000c56d410000000000"
                  "04010000c66d410000000000" "07010000c76d410000000000")


def need_bk():
    # The device backup is the user's own keyboard profile: kept out of the public tree, so its tests skip there.
    if not os.path.isdir(BK):
        raise unittest.SkipTest("needs the developer's device profile backup (not in the public tree)")


def backup(n):
    need_bk()
    with open(os.path.join(BK, f"{n}.bin"), "rb") as f:
        return f.read()


class Packets(unittest.TestCase):
    def test_packet_layout(self):
        p = bp.packet(3, 0x02, [0x6e, 0])
        self.assertEqual(len(p), 64)
        self.assertEqual(p[:6], bytes([0, 1, 3, 2, 0x6e, 0]))

    def test_too_long(self):
        with self.assertRaises(ValueError):
            bp.packet(0, 6, bytes(61))


class LayoutParsing(unittest.TestCase):
    def test_racing4(self):
        self.assertEqual(gamepad.parse_layout(RACING4), [(26, (5, 9)), (22, (5, 8)), (4, (5, 16)), (7, (5, 17))])

    def test_default_file(self):
        lay = gamepad.load_layout(gamepad.DEFAULT_LAYOUT)
        self.assertEqual(len(lay), 28)
        self.assertIn((26, (5, 9)), lay)       # w -> rt
        self.assertIn((40, (5, 0)), lay)       # enter -> a
        self.assertIn((41, (5, 5)), lay)       # esc -> start
        targets, index = gamepad.remap_targets(lay)
        # S2: keys sending the same control share one file (space and enter both send a)
        self.assertEqual(len(targets), len({t for _k, t in lay}))
        self.assertEqual(index[[k for k, _t in lay].index(40)], index[[k for k, _t in lay].index(44)])

    # S3: the two shipped layouts, exactly as the table of agent/research/design-layouts.md section 1
    DESIGN = {"w": "ls_up", "a": "ls_left", "s": "ls_down", "d": "ls_right", "i": "rs_up", "j": "rs_left",
              "k": "rs_down", "l": "rs_right", "capslock": "lt", "semicolon": "rt", "space": "a", "enter": "a",
              "backspace": "b", "r": "y", "f": "x", "c": "b", "q": "lb", "o": "rb", "x": "ls_click",
              "m": "rs_click", "tab": "back", "esc": "start", "lwin": "guide", "rshift": "dpad_up",
              "ralt": "dpad_left", "menu": "dpad_down", "rctrl": "dpad_right",
              "lalt": "keys:lctrl+2"}                # Quick Access in Gaming Mode (Ctrl+2)

    def test_standard_and_racing_files(self):
        d = gamepad.layouts_dir()
        with open(os.path.join(d, "standard.json")) as f:
            std = json.load(f)
        with open(os.path.join(d, "racing.json")) as f:
            rac = json.load(f)
        self.assertEqual(std, self.DESIGN)
        self.assertEqual(rac, dict(self.DESIGN, w="rt", s="lt"))
        self.assertEqual(sorted(k for k in std if std[k] != rac[k]), ["s", "w"])
        self.assertEqual(sorted(f for f in os.listdir(d) if f.endswith(".json")), ["racing.json", "standard.json"])
        for name in ("standard", "racing"):
            lay = gamepad.load_layout(os.path.join(d, name + ".json"))
            keys = {k for k, _t in lay}
            # every key exists on ANSI and ISO boards (no Fn, no ISO-only or ANSI-only key)
            self.assertEqual(keys & (gamepad.NOT_ON_LAYOUT[1] | gamepad.NOT_ON_LAYOUT[2]), set())
            self.assertEqual([(k, t) for k, t in lay if t[0] != bp.R_GAMEPAD],
                             [(gamepad.KEYS["lalt"], (bp.R_KEYBOARD, (0xE0, 0x1F)))])
            self.assertEqual(sorted(gamepad.analog_keys(lay)),
                             sorted(gamepad.KEYS[n] for n in "w a s d i j k l capslock semicolon".split()))
            self.assertEqual(keys & {gamepad.KEYS[n] for n in ("lshift", "lctrl", "e")}, set())   # v2: they send nothing
        self.assertEqual(len(gamepad.remap_targets(gamepad.load_layout(os.path.join(d, "standard.json")))[0]), 26)

    def test_names(self):
        self.assertEqual(gamepad.KEYS["z"], 29)
        self.assertEqual(gamepad.KEYS["1"], 30)
        self.assertEqual(gamepad.KEYS["0"], 39)
        self.assertEqual(gamepad.KEYS["capslock"], 57)
        self.assertNotIn("50", gamepad.KEYS)
        self.assertEqual(gamepad.CONTROLS["guide"], 24)
        self.assertEqual(gamepad.CONTROLS["rs_down"], 23)
        self.assertEqual(len(gamepad.CONTROLS), 25)

    def refused(self, text, part):
        with self.assertRaises(gamepad.Refused) as cm:
            gamepad.parse_layout(text)
        self.assertIn(part, str(cm.exception))
        return str(cm.exception)

    def test_rejections(self):
        msg = self.refused('{"W": "rt"}', "unknown key 'W'")
        self.assertIn("Valid keys: a b", msg)
        msg = self.refused('{"w": "RT"}', 'unknown control "RT"')
        self.assertIn("Valid controls: a b x y", msg)
        self.refused('{"w": 9}', "unknown control 9")
        self.refused('{"w": "rt", "w": "lt"}', "appears twice")
        self.refused('{}', "no keys")
        self.refused('', "not valid JSON")
        self.refused('{"w": "rt",}', "not valid JSON")
        self.refused('["w", "rt"]', "must be a JSON object")
        self.refused('"w"', "must be a JSON object")
        self.refused('{"f13": "a"}', "unknown key")

    def test_too_many(self):
        names = list(gamepad.KEYS)[:50]
        self.refused(json.dumps({n: "a" for n in names}), "at most 49")

    def test_missing_file(self):
        with self.assertRaises(gamepad.Refused):
            gamepad.load_layout("/nonexistent/layout.json")


class KeyboardTargets(unittest.TestCase):
    """S1: keyboard-type targets (remap type 1), "key:<name>" in a layout."""

    def test_bytes(self):
        # the user's own type 1 file (profile 2 backup, 28046) = keyboard key Up (0x52)
        self.assertEqual(bp.remap_file(bp.R_KEYBOARD, 0x52).hex(), "6e070100000000000152")
        lay = gamepad.parse_layout('{"a": "key:a", "lshift": "key:lshift", "ralt": "key:ralt", "w": "rt"}')
        self.assertEqual(lay, [(4, (1, 0x04)), (106, (1, 0xE1)), (111, (1, 0xE6)), (26, (5, 9))])
        self.assertEqual([bp.remap_file(*t).hex() for _k, t in lay],
                         ["6e070100000000000104", "6e0701000000000001e1", "6e0701000000000001e6",
                          "6e070500000000000900"])

    def test_modifier_codes(self):
        self.assertEqual([gamepad.KEY_TARGETS[n] for n in gamepad.MODIFIERS], list(range(0xE0, 0xE7)))
        self.assertEqual([gamepad.KEYS[n] for n in gamepad.MODIFIERS], list(range(105, 112)))
        self.assertEqual(gamepad.KEY_TARGETS["up"], 0x52)
        self.assertEqual(gamepad.KEY_TARGETS["capslock"], 0x39)

    def test_bad_values(self):
        for v in ('"key:"', '"key:A"', '"key:f13"', '"key:rt"', '"keya"'):
            with self.assertRaises(gamepad.Refused, msg=v) as cm:
                gamepad.parse_layout('{"a": %s}' % v)
            self.assertIn("key:<name>", str(cm.exception))
        with self.assertRaises(ValueError):
            bp.remap_file(bp.R_KEYBOARD, 0x100)
        with self.assertRaises(ValueError):
            bp.remap_file(3, 1)

    def test_shortcut_bytes(self):
        """"keys:<modifier>+<key>": one type 1 file with a count of 2 and both codes, the modifier first."""
        lay = gamepad.parse_layout('{"lalt": "keys:lctrl+2", "a": "keys:rshift+up", "b": "keys:lctrl+2"}')
        self.assertEqual(lay, [(107, (1, (0xE0, 0x1F))), (4, (1, (0xE5, 0x52))), (5, (1, (0xE0, 0x1F)))])
        self.assertEqual([bp.remap_file(*t).hex() for _k, t in lay[:2]],
                         ["6e0701000000000002e01f", "6e0701000000000002e552"])
        self.assertEqual(gamepad.remap_targets(lay)[1], [0, 1, 0])     # one file for both keys
        self.assertEqual(gamepad.analog_keys(lay), [])
        for t in (*(t for _k, t in lay), (1, 0x52), (5, 9)):
            self.assertEqual(bp.remap_target(bp.remap_file(*t)), t)
        for d in (None, b"", b"\x6e\x07\x01", bytes.fromhex("6e0701000000000002e0"),
                  bytes.fromhex("6e0701000000000001e01f"), bytes.fromhex("6e070100000000000000"),
                  bytes.fromhex("6e07050000000000090000"), bytes.fromhex("6e070300000000000900")):
            self.assertIsNone(bp.remap_target(d), d)

    def test_bad_shortcuts(self):
        for v in ("keys:", "keys:lctrl", "keys:lctrl+", "keys:+2", "keys:2+lctrl", "keys:lctrl+lshift", "keys:a+b",
                  "keys:lctrl+lshift+2", "keys:LCTRL+2", "keys:lctrl + 2", "keys:lctrl+f13", "keys:lctrl+key:2",
                  "key:lctrl+2"):
            with self.assertRaises(gamepad.Refused, msg=v) as cm:
                gamepad.parse_layout(json.dumps({"lalt": v}))
            self.assertIn(json.dumps(v), str(cm.exception))
            self.assertIn("keys:<modifier>+<key>", str(cm.exception))
        for codes in ((0xE0,), (), (0xE0, 0x100), (0xE0, 0x1F, 0x20)):
            with self.assertRaises(ValueError, msg=codes):
                bp.remap_file(bp.R_KEYBOARD, codes)
        with self.assertRaises(ValueError):
            bp.remap_file(bp.R_GAMEPAD, (0xE0, 0x1F))

    def test_same_key_target_shares_one_file(self):
        lay = gamepad.parse_layout(TEST_TYPING)
        self.assertEqual(lay, [(106, (1, 0xE1)), (105, (1, 0xE0)), (4, (1, 0x04)), (22, (1, 0x16)),
                               (57, (1, 0x39)), (5, (1, 0x04))])
        targets, index = gamepad.remap_targets(lay)
        self.assertEqual(len(targets), 5)
        self.assertEqual(index, [0, 1, 2, 3, 4, 2])               # b uses a's file

    def test_test_layout_is_not_a_user_layout(self):
        self.assertNotIn("test-typing.json", os.listdir(gamepad.layouts_dir()))
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "test-typing.json")
        if os.path.exists(p):                    # the record of E1 (private tree only)
            self.assertEqual(gamepad.load_layout(p), gamepad.parse_layout(TEST_TYPING))

    def test_keys_lists_targets(self):
        out = gamepad.cmd_keys()
        self.assertIn("keyboard targets: key:a ", out)
        self.assertIn("key:lshift", out)
        self.assertIn("keyboard shortcuts: keys:<modifier>+<key>, for example keys:lctrl+2", out)
        self.assertIn(" lshift ", out.splitlines()[1] + " ")
        self.assertIn(" menu ", out.splitlines()[1] + " ")     # S1 of agent/research/design-layouts.md


class ByteLayouts(unittest.TestCase):
    """Files for the 4-key racing map must equal the layout first verified on the device."""

    def plan_clean(self, n):
        remaps, amap, _w, stale = gamepad.plan_ids([(5, i) for i in range(n)], 0, set(), set(), set())
        return remaps, amap, stale

    def test_matches_layout_py(self):
        lay = gamepad.parse_layout(RACING4)
        remaps, amap_fid, stale = self.plan_clean(len(lay))
        self.assertEqual((remaps, amap_fid, stale), ([28100, 28101, 28102, 28103], 28104, []))
        self.assertEqual([bp.remap_file(*c).hex() for _k, c in lay], LAYOUT_PY_REMAPS)
        amap = bp.assignment_map([(k, f) for (k, _c), f in zip(lay, remaps)])
        self.assertEqual(amap.hex(), LAYOUT_PY_AMAP)

    def test_keymap(self):
        orig = backup(28003)
        keys = [k for k, _c in gamepad.parse_layout(RACING4)]
        km = bp.keymap_file(orig, keys)
        self.assertEqual(len(km), len(orig))
        self.assertEqual(km[:2], orig[:2])
        for i in range(2, len(orig)):
            want = orig[i] & ~1 if i - 2 in keys else orig[i]
            self.assertEqual(km[i], want, i)
        self.assertEqual(bp.keymap_file(km, [], keys), orig)          # releasing restores bit0

    def test_keymap_refuses_missing_key(self):
        with self.assertRaises(ValueError):          # grave (53) is not on the 60% board
            bp.keymap_file(backup(28003), [53])

    def test_profile(self):
        orig = backup(28000)
        p = bp.profile_file(orig, 28104, 0x12345678)
        self.assertEqual(p[6:8], (28104).to_bytes(2, "little"))
        self.assertEqual(p[2:6], (0x12345678).to_bytes(4, "little"))
        self.assertEqual(p[:2] + p[8:], orig[:2] + orig[8:])
        gamepad.check_profile_write(orig, p)
        with self.assertRaises(gamepad.Refused):
            gamepad.check_profile_write(orig, p[:20] + b"X" + p[21:])

    def test_parse_amap_roundtrip(self):
        a = bytes.fromhex(LAYOUT_PY_AMAP)
        self.assertEqual(bp.parse_assignment_map(a)[0], (26, [(0, 28100, 0x41, 0)]))
        with self.assertRaises(ValueError):
            bp.parse_assignment_map(a[:-1])
        with self.assertRaises(ValueError):
            bp.parse_assignment_map(b"\x3d\xac\0\0")

    def test_profiles_list_and_refs(self):
        self.assertEqual(bp.parse_profiles_list(backup(15)), [28000, 28010, 28020, 28030, 28040])
        refs = bp.profile_refs(backup(28000))
        self.assertEqual(refs, [28001, 28002, 28003, 28005, 28006, 28007, 28008, 28009])
        self.assertEqual(bp.field(backup(28010), bp.AMAP_OFS), 28050)

    def test_live_fixture(self):
        """Files read back from the keyboard after layout.py ran (tools/testdata/racing4)."""
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "testdata", "racing4")
        if not os.path.isdir(d):
            self.skipTest("no live fixture")
        lay = gamepad.parse_layout(RACING4)
        for (_k, c), fid in zip(lay, range(28100, 28104)):
            with open(os.path.join(d, f"{fid}.bin"), "rb") as f:
                self.assertEqual(f.read(), bp.remap_file(*c), fid)
        with open(os.path.join(d, "28104.bin"), "rb") as f:
            self.assertEqual(f.read().hex(), LAYOUT_PY_AMAP)
        with open(os.path.join(d, "28003.bin"), "rb") as f:
            km = f.read()                      # layout.py also normalised other bytes to 0x3f
        self.assertEqual([km[2 + k] & 1 for k, _c in lay], [0, 0, 0, 0])
        with open(os.path.join(d, "28000.bin"), "rb") as f:
            live = f.read()
        self.assertEqual(live, bp.profile_file(backup(28000), 28104, int.from_bytes(live[2:6], "little")))


class LayoutOf(unittest.TestCase):
    """layout_of: none, ours with a count, other, unreadable or malformed map -> keys None (unknown)."""
    class K:
        def __init__(self, files):
            self.files = files

        def read_file(self, fid):
            return self.files.get(fid)

    def test_kinds(self):
        amap = bytes.fromhex(LAYOUT_PY_AMAP)
        k = self.K({28104: amap, 28050: amap, 28105: b"junk"})
        self.assertEqual(gamepad.layout_of(k, {"amap_fid": 0}), {"kind": "none", "keys": 0, "map": None})
        self.assertEqual(gamepad.layout_of(k, {"amap_fid": 28104}), {"kind": "ours", "keys": 4, "map": 28104})
        self.assertEqual(gamepad.layout_of(k, {"amap_fid": 28050}), {"kind": "other", "keys": 4, "map": 28050})
        self.assertEqual(gamepad.layout_of(k, {"amap_fid": 28105})["keys"], None)
        self.assertEqual(gamepad.layout_of(k, {"amap_fid": 28106})["keys"], None)


class Merge(unittest.TestCase):
    """Profile 2 holds 4 user remaps (keys 110,111,101,109 -> files 28046,28051-28053)."""

    def test_keeps_user_entries(self):
        user = bp.parse_assignment_map(backup(28050))
        self.assertEqual([k for k, _a in user], [110, 111, 101, 109])
        lay = gamepad.parse_layout(RACING4)
        keep, released, fn_released = gamepad.merge_plan(lay, user)
        self.assertEqual((keep, released, fn_released), (user, [], []))
        amap = bp.assignment_map([(k, f) for (k, _c), f in zip(lay, range(28100, 28104))], keep)
        self.assertEqual(amap[:len(backup(28050))], backup(28050))   # user's entries verbatim
        self.assertEqual(bp.parse_assignment_map(amap)[4:], bp.parse_assignment_map(bytes.fromhex(LAYOUT_PY_AMAP)))

    def test_layout_key_replaces_user_entry_and_ours_released(self):
        entries = [(110, [(0, 28046, 0x41, 0)]), (26, [(0, 28100, 0x41, 0)]), (7, [(0, 28101, 0x41, 0)])]
        lay = [(110, 9)]
        keep, released, fn_released = gamepad.merge_plan(lay, entries)
        self.assertEqual((keep, released, fn_released), ([], [26, 7], []))
        orig = backup(28013)
        km = bp.keymap_file(orig, [26, 7])
        km2 = bp.keymap_file(km, [110], [26, 7])
        gamepad.check_keymap_write(km, km2, [110], [26, 7])
        self.assertEqual(km2[2 + 26], orig[2 + 26] | 1)
        with self.assertRaises(gamepad.Refused):
            gamepad.check_keymap_write(km, km2[:-1] + b"\x00", [110], [26, 7])

    def test_typing_actions_are_ours_too(self):
        # L2: a typing map's pool actions are this tool's: dropped, their bits released; the user's stay
        entries = [(4, [(0, 31000, 0x41, 0), (1, 31001, 0x41, 0)]),          # typing: plain + Fn
                   (42, [(0, 31002, 0x41, 0), (1, 28046, 0x41, 0)]),         # typing plain + the user's Fn
                   (30, [(0, 31003, 0x41, 0), (1, 31004, 0x41, 0)])]         # a layout key now
        keep, released, fn_released = gamepad.merge_plan([(30, (5, 0))], entries)
        self.assertEqual(keep, [(42, [(1, 28046, 0x41, 0)])])
        self.assertEqual((released, fn_released), ([4, 42], [4, 30]))


class IdRange(unittest.TestCase):
    """S2 of agent/research/design-layouts.md: layout files in bp.OWN are shared by content."""
    T = [(5, i) for i in range(25)]

    @staticmethod
    def files(ids_targets):
        return {f: bp.remap_file(*t) for f, t in ids_targets}

    def test_live_map_never_rewritten_in_place(self):
        # the map gets a free id; remap files take free ids first, the live map's id goes stale
        mine = {28100, 28101, 28102, 28103, 28104}
        remaps, amap, write, stale = gamepad.plan_ids(self.T[:23], 28104, mine, set(), mine)
        self.assertEqual((remaps[:2], remaps[-1], amap, write), ([28105, 28106], 28127, 28128, remaps))
        self.assertEqual(stale, [28100, 28101, 28102, 28103, 28104])
        targets = [(5, i) for i in range(48)]
        remaps, amap, write, stale = gamepad.plan_ids(targets, 28104, mine, set(), mine)   # 45 free ids left
        self.assertEqual((remaps[-4:], amap, stale), ([28100, 28101, 28102, 28103], 28149, [28104]))
        with self.assertRaises(gamepad.Refused):                                # 49 + a free map id
            gamepad.plan_ids([(5, i) for i in range(49)], 28104, mine, set(), mine)

    def test_skips_others_and_foreign_files(self):
        others = {28100, 28050}
        existing = {28100, 28101}                  # 28101 exists, used by nobody we know: not ours
        remaps, amap, write, _ = gamepad.plan_ids(self.T[:2], 0, set(), others, existing, {28101: b"x"})
        self.assertEqual((remaps, amap, write), ([28102, 28103], 28104, [28102, 28103]))

    def test_stale_deleted_only_if_mine_and_named_by_no_other_profile(self):
        mine = set(range(28100, 28110))
        remaps, amap, _w, stale = gamepad.plan_ids(self.T[:2], 28109, mine, {28101}, mine | {28120})
        self.assertEqual((remaps, amap), ([28110, 28111], 28112))
        self.assertEqual(stale, [28100] + list(range(28102, 28110)))

    def test_shared_by_content_across_profiles(self):
        # profile 3 holds Standard's 25 controls in 28100-28124 and its map 28125; profile 4 needs 23 of them
        on3 = self.files((28100 + i, t) for i, t in enumerate(self.T))
        existing = set(on3) | {28125}
        others = existing | {28020}
        contents = {**on3, 28125: b"\x75\0\0\0"}
        remaps, amap, write, stale = gamepad.plan_ids(self.T[2:], 0, set(), others, existing, contents)
        self.assertEqual((remaps, amap, write, stale), (list(range(28102, 28125)), 28126, [], []))
        # together: 25 remap files + 2 maps = 27 of the 50 ids
        self.assertEqual(len(set(remaps) | set(on3) | {28125, amap}), 27)

    def test_bytes_of_another_kind_are_not_reused(self):
        contents = {28100: b"something else", 28101: bp.remap_file(5, 1)}
        remaps, amap, write, _ = gamepad.plan_ids([(5, 0), (5, 1)], 28101, set(), set(), set(contents), contents)
        # 28101 is the live map's id (never reused for a remap even when its bytes would fit)
        self.assertEqual((remaps, amap, write), ([28102, 28103], 28104, [28102, 28103]))

    def test_ids_a_copy_as_found_holds_are_kept_for_their_bytes(self):
        # reset writes a copy as found back with its bytes: its ids are taken only for exactly those bytes
        reserved = {28100: bp.remap_file(5, 3), 28101: b"\x75\0\0\0", 28102: bp.remap_file(5, 9)}
        remaps, amap, write, _ = gamepad.plan_ids([(5, 9), (5, 4)], 0, set(), set(), set(), {}, reserved)
        self.assertEqual((remaps, amap, write), ([28102, 28103], 28104, [28102, 28103]))

    def test_not_enough_ids(self):
        with self.assertRaises(gamepad.Refused):
            gamepad.plan_ids([(5, i) for i in range(49)], 0, set(), {28100}, set())
        gamepad.plan_ids([(5, i) for i in range(49)], 0, set(), set(), set())

    def test_all_ids_in_range(self):
        remaps, amap, _w, _ = gamepad.plan_ids([(5, i) for i in range(49)], 0, set(), set(), set())
        self.assertTrue(all(f in bp.OWN for f in remaps + [amap]))
        self.assertEqual(amap, 28149)


class PoolPlanning(unittest.TestCase):
    """S2: keyboard-key files in bp.POOL are shared by profiles; a pool file goes only when unreferenced."""
    A, S, F1 = (1, 0x04), (1, 0x16), (1, 0x3A)

    def test_first_profile_gets_lowest_free_ids(self):
        ids, amap, new = gamepad.plan_pool([self.A, self.S], 0, set(), set(), {})
        self.assertEqual((ids, amap, new), ({self.A: 31000, self.S: 31001}, 31002, [31000, 31001]))

    def test_second_profile_shares_by_bytes(self):
        # profile 1 holds A at 31000, S at 31001, its map 31002; profile 3 needs A, S and F1
        contents = {31000: bp.remap_file(*self.A), 31001: bp.remap_file(*self.S), 31002: b"\x75\0\0\0"}
        others = {31000, 31001, 31002, 28000}
        ids, amap, new = gamepad.plan_pool([self.A, self.S, self.F1], 0, others, set(contents), contents)
        self.assertEqual(ids, {self.A: 31000, self.S: 31001, self.F1: 31003})
        self.assertEqual((amap, new), (31004, [31003]))

    def test_map_gets_a_free_id_never_its_live_one(self):
        contents = {31000: bp.remap_file(*self.A), 31001: b"\x75\0\0\0"}
        self.assertEqual(gamepad.plan_pool([self.A], 31001, set(), set(contents), contents)[1:], (31002, []))
        self.assertEqual(gamepad.plan_pool([self.A], 31001, {31001}, set(contents), contents)[1:], (31002, []))

    def test_ids_named_by_a_profile_are_never_free(self):
        # M2: 31000 is named by another profile and 31001 by this one, though neither probe saw them
        ids, amap, new = gamepad.plan_pool([self.A], 0, {31000}, set(), {}, {31001})
        self.assertEqual((ids[self.A], amap, new), (31002, 31003, [31002]))

    def test_foreign_bytes_are_neither_reused_nor_overwritten(self):
        contents = {31000: b"something else"}
        ids, amap, new = gamepad.plan_pool([self.A], 0, set(), {31000}, contents)
        self.assertEqual((ids[self.A], amap, new), (31001, 31002, [31001]))

    def test_full_pool_refused(self):
        with self.assertRaises(gamepad.Refused):
            gamepad.plan_pool([(1, c) for c in range(4, 4 + 128)], 0, set(), set(), {})
        with self.assertRaises(gamepad.Refused):
            gamepad.plan_pool([(1, c) for c in range(4, 4 + 127)], 0, set(), {31127}, {})

    def test_unreferenced(self):
        mine = {31000, 31001, 31002, 28100}
        self.assertEqual(gamepad.pool_unreferenced(mine, {31000}, {31001}), [31002])

    def test_restore_one_of_two_then_both(self):
        pool = {31000, 31001, 31002, 31003}         # A, S shared; 31002 map of p1, 31003 map of p3
        # restore p1 (its backup has no tool file): p3 still names A, S and its map
        self.assertEqual(gamepad.restore_ids({15: b"", 28000: b""}, {28020, 31000, 31001, 31003}, pool),
                         ([], [], [31002]))
        # then restore p3: nobody names the pool any more
        self.assertEqual(gamepad.restore_ids({15: b""}, {28000}, {31000, 31001, 31003}),
                         ([], [], [31000, 31001, 31003]))

    def test_restore_of_backup_holding_shared_pool_files(self):
        keep, shared, drop = gamepad.restore_ids({31000: b"", 31002: b""}, {31000}, {31000, 31002, 31005})
        self.assertEqual((keep, shared, drop), ([31002], [31000], [31005]))
        # S2: a layout file is shared by content like a pool file: left as it is while another profile names it
        self.assertEqual(gamepad.restore_ids({28100: b"", 28101: b""}, {28100}, {28100, 28101, 28102}),
                         ([28101], [28100], [28102]))


class BackupChoice(unittest.TestCase):
    """restore writes back found[0]: the newest backup holding no tool file, else the oldest."""
    def make(self, store, name, created, ids):
        d = os.path.join(store, name)
        os.makedirs(d)
        with open(os.path.join(d, "manifest.json"), "w") as f:
            json.dump({"created": created, "profile_fid": 28000, "files": [{"id": i} for i in ids]}, f)
        return d

    def test_order(self):
        with tempfile.TemporaryDirectory() as s:
            old_layout = self.make(s, "backup-1", "2026-12-12T18:48:22+01:00", [15, 28000, 28100, 28104])
            self.assertEqual(gamepad.find_backups(s, 28000), [old_layout])           # none clean: the oldest
            clean1 = self.make(s, "backup-2", "2026-12-13T10:00:00+01:00", [15, 28000, 28003])
            typed = self.make(s, "backup-3", "2026-12-13T11:00:00+01:00", [15, 28000, 31000])
            clean2 = self.make(s, "backup-4", "2026-12-13T12:00:00+01:00", [15, 28000, 28003])
            self.assertEqual(gamepad.find_backups(s, 28000), [clean2, clean1, old_layout, typed])
            self.assertEqual(gamepad.find_backups(s, 28010), [])


class Backups(unittest.TestCase):
    def setUp(self):
        need_bk()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raw = {int(n[:-4]): backup(n[:-4]) for n in os.listdir(BK) if n[:-4].isdigit()}

    def test_collect_profile1(self):
        plist = bp.parse_profiles_list(self.raw[15])
        files = gamepad.collect(self.raw.get, plist, 1)
        self.assertEqual(sorted(files), [15, 28000, 28001, 28002, 28003, 28005, 28006, 28007, 28008, 28009])

    def test_collect_follows_assignment_map(self):
        plist = bp.parse_profiles_list(self.raw[15])
        files = gamepad.collect(self.raw.get, plist, 2)
        self.assertIn(28050, files)                     # profile 2's own assignment map
        self.assertTrue({28051, 28052, 28053} <= set(files))

    def test_manifest_and_roundtrip(self):
        plist = bp.parse_profiles_list(self.raw[15])
        files = gamepad.collect(self.raw.get, plist, 1)
        meta = gamepad.manifest_meta(plist, 1, files, "2b31")
        d = os.path.join(self.tmp.name, "store", "backup-x")
        man = gamepad.write_backup(d, files, meta)
        with open(os.path.join(d, "manifest.json")) as f:
            disk = json.load(f)
        self.assertEqual(disk, man)
        self.assertEqual((man["profile_fid"], man["keymap_fid"], man["assignment_map_fid"]), (28000, 28003, 0))
        e = next(x for x in man["files"] if x["id"] == 28000)
        self.assertEqual((e["size"], e["sha1"]), (48, gamepad.sha1(self.raw[28000])))
        m2, f2 = gamepad.read_backup(d)
        self.assertEqual(f2, files)
        self.assertEqual(gamepad.find_backups(os.path.join(self.tmp.name, "store"), 28000), [d])
        self.assertEqual(gamepad.find_backups(os.path.join(self.tmp.name, "store"), 28010), [])
        with self.assertRaises(gamepad.Refused):        # refuses to overwrite
            gamepad.write_backup(d, files, meta)
        with self.assertRaises(gamepad.Refused):
            gamepad.read_backup(d, 2)
        with open(os.path.join(d, "28003.bin"), "r+b") as f:
            f.write(b"\xff")
        with self.assertRaises(gamepad.Refused):        # tampered file
            gamepad.read_backup(d)

    def test_raw_dump_needs_profile(self):
        need_bk()
        with self.assertRaises(gamepad.Refused):
            gamepad.read_backup(BK)
        man, files = gamepad.read_backup(BK, 1)
        self.assertEqual(man["profile_fid"], 28000)
        self.assertEqual(files[28003], self.raw[28003])

    def test_bad_profile_number(self):
        plist = bp.parse_profiles_list(self.raw[15])
        with self.assertRaises(gamepad.Refused):
            gamepad.collect(self.raw.get, plist, 6)


class FileDevice:
    """A fake transport (the test_osplat.FakeTransport contract: write, read, close) that answers like the
    keyboard's file system, so cmd_backup/apply/restore run through the real bp.Kb and its whitelist."""
    def __init__(self, files):
        self.files, self.props, self.out = dict(files), {0x6e: 0, 3: 1, 0x011a: 0, 0x41: 2}, []
        self.open = self.wbuf = None

    def write(self, p):
        sid, cmd, d = p[2], p[3], bytes(p[4:])
        st, rest, fid = 0, b"", d[0] | d[1] << 8
        if cmd == bp.C_SESSION:
            rest = d[1:5] + b"\x07" if d[0] == 1 else b""
        elif cmd == bp.C_GET:
            rest = bytes([self.props.get(fid, 0)])
        elif cmd == bp.C_SET:
            self.props[fid] = d[2]
        elif cmd == bp.C_OPEN:
            fid = d[1] | d[2] << 8
            self.open, self.pos, st = (fid, 0, 0) if fid in self.files else (None, 0, 3)
        elif cmd == bp.C_DESC:
            rest = bytes(2) + len(self.files[self.open]).to_bytes(4, "little")
        elif cmd == bp.C_READ:
            rest = self.files[self.open][self.pos:self.pos + 59]
            self.pos += 59
        elif cmd == bp.C_WBEGIN:
            self.wlen, self.wbuf = int.from_bytes(d[1:5], "little"), bytearray(d[5:60])
        elif cmd == bp.C_WCHUNK:
            self.wbuf += d[1:60]
        elif cmd == bp.C_UNBIND:
            if self.wbuf is not None:
                self.files[self.open] = bytes(self.wbuf[:self.wlen])
            self.open = self.wbuf = None
        elif cmd == bp.C_CREATE:
            self.files[fid] = b""
        elif cmd == bp.C_DELETE:
            st = 0 if self.files.pop(fid, None) is not None else 3
        self.out.append((bytes([0, 0, sid, cmd, st]) + rest + bytes(64))[:64])

    def read(self, timeout):
        return self.out.pop(0) if self.out else None

    def close(self):
        pass


class DeviceBase(unittest.TestCase):
    """A FileDevice holding the developer's 2026-12-12 dump, and a backup store in a temporary folder."""
    def setUp(self):
        need_bk()
        self.orig = {int(n[:-4]): backup(n[:-4]) for n in os.listdir(BK) if n[:-4].isdigit()}
        self.dev = FileDevice(self.orig)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = tmp.name
        for target, value in ((gamepad, "usb_pid"), (gamepad.osplat, "open_vendor")):
            p = mock.patch.object(target, value, (lambda: gamepad.PID_NORMAL) if value == "usb_pid" else
                                  (lambda: self.dev))
            p.start()
            self.addCleanup(p.stop)
        # no other program on the fake keyboard; listen() before the first write has nothing to wait for
        for p in (mock.patch.object(gamepad.osplat, "vendor_holders", lambda: []),
                  mock.patch.object(bp.Kb, "LISTEN", 0)):
            p.start()
            self.addCleanup(p.stop)

    def changed(self):
        f = self.dev.files
        return sorted(i for i in set(f) | set(self.orig) if f.get(i) != self.orig.get(i))

    def apply(self, layout_text, profile=2):
        path = os.path.join(self.store, "layout.json")
        with open(path, "w") as f:
            f.write(layout_text)
        return gamepad.cmd_apply(path, profile, self.store)


class DeviceRun(DeviceBase):
    """backup, apply, restore of profile 2 (the user's 4 type 1 remaps)."""
    def test_typing_layout_apply_then_restore(self):
        self.assertTrue(gamepad.cmd_backup(None, 2, self.store).startswith("OK"))
        msg = self.apply(TEST_TYPING)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("kept 4 of your assignments", msg)
        f = self.dev.files
        self.assertEqual([f[i].hex()[-4:] for i in range(28100, 28105)], ["01e1", "01e0", "0104", "0116", "0139"])
        self.assertEqual(self.changed(), [28010, 28013] + list(range(28100, 28106)))
        amap = bp.parse_assignment_map(f[28105])
        self.assertEqual(amap[:4], bp.parse_assignment_map(self.orig[28050]))      # the user's entries, verbatim
        self.assertEqual([(k, a[0][1]) for k, a in amap[4:]],
                         [(106, 28100), (105, 28101), (4, 28102), (22, 28103), (57, 28104), (5, 28102)])
        self.assertEqual(bp.field(f[28010], bp.AMAP_OFS), 28105)
        self.assertTrue(gamepad.cmd_restore(None, 2, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def distances(self, fid=28015):
        b = self.dev.files[fid]
        return {key: b[i] for key, i in bp.actuation_entries(b).items()}

    def test_analog_keys_get_full_travel_and_restore_puts_it_back(self):
        self.assertTrue(gamepad.cmd_backup(None, 2, self.store).startswith("OK"))
        before = self.distances()
        self.assertEqual({before[k] for k in (26, 22, 4, 7, 44, 12, 5)}, {20})             # 2.0 mm
        # analog: w (rt), s (lt), a (ls_left), i (rs_up); not: space (button), 1 (d-pad), b (keyboard key)
        msg = self.apply('{"w": "rt", "s": "lt", "a": "ls_left", "i": "rs_up", "space": "a", '
                         '"1": "dpad_up", "b": "key:a"}')
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("; actuation file 28015: 4 analog keys at 0.2 mm", msg)
        after = self.distances()
        self.assertEqual({k: v for k, v in after.items() if v != before[k]}, {26: 2, 22: 2, 4: 2, 12: 2})
        old, new = self.orig[28015], self.dev.files[28015]
        self.assertEqual([i for i in range(len(old)) if old[i] != new[i]],
                         sorted(bp.actuation_entries(old)[k] for k in (26, 22, 4, 12)))   # distance bytes only
        self.assertEqual(self.changed(), [28010, 28013, 28015] + list(range(28100, 28108)))
        again = self.apply('{"w": "rt"}')                     # already 0.2 mm: no rewrite, said so
        self.assertIn("actuation file 28015 already at 0.2 mm", again)
        msg = gamepad.cmd_restore(None, 2, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("actuation file 28015 restored", msg)
        self.assertEqual(self.changed(), [])

    def test_buttons_and_keyboard_targets_leave_actuation_alone(self):
        gamepad.cmd_backup(None, 2, self.store)
        msg = self.apply('{"space": "a", "1": "dpad_up", "b": "key:a"}')
        self.assertNotIn("actuation", msg)
        self.assertNotIn(28015, self.changed())

    def test_profile_without_actuation_file_is_skipped(self):
        p = bytearray(self.orig[28010])
        p[24:26] = b"\0\0"
        self.dev.files[28010] = self.orig[28010] = bytes(p)
        gamepad.cmd_backup(None, 2, self.store)
        msg = self.apply(RACING4)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("actuation not changed: the profile names no actuation file", msg)
        self.assertNotIn(28015, self.changed())
        self.assertIn("actuation file none not restored", gamepad.cmd_restore(None, 2, self.store))
        self.assertEqual(self.changed(), [])

    def test_key_missing_from_actuation_file_is_skipped(self):
        b = bytearray(self.orig[28015])
        i = bp.actuation_entries(b)[26] - 2                    # drop W's entry, fix the count
        del b[i:i + 3]
        b[2] -= 1
        self.dev.files[28015] = self.orig[28015] = bytes(b)
        gamepad.cmd_backup(None, 2, self.store)
        msg = self.apply(RACING4)
        self.assertIn("actuation file 28015: 3 analog keys at 0.2 mm (keys [26] not in it, skipped)", msg)
        self.assertEqual(len(self.dev.files[28015]), len(b))
        self.assertEqual({k: v for k, v in self.distances().items() if v != 20}, {22: 2, 4: 2, 7: 2})

    def test_unknown_actuation_format_is_skipped(self):
        self.dev.files[28015] = self.orig[28015] = self.orig[28015][:-1]
        gamepad.cmd_backup(None, 2, self.store)
        self.assertIn("actuation not changed: actuation file 28015: not a primary actuation file", self.apply(RACING4))
        self.assertNotIn(28015, self.changed())

    def test_backup_without_actuation_file_refused(self):
        gamepad.cmd_backup(None, 2, self.store)
        d = gamepad.find_backups(self.store, 28010)[0]
        os.remove(os.path.join(d, "28015.bin"))
        mp = os.path.join(d, "manifest.json")
        with open(mp) as f:
            man = json.load(f)
        man["files"] = [e for e in man["files"] if e["id"] != 28015]
        with open(mp, "w") as f:
            json.dump(man, f)
        with self.assertRaises(gamepad.Refused) as cm:
            self.apply(RACING4)
        self.assertIn(f"backup {d} is incomplete: files [28015] are not in it", str(cm.exception))
        self.assertEqual(self.changed(), [])

    def test_menu_key_binds_index_101(self):
        # S1 (agent/research/design-layouts.md): the Menu key is key index 101 (the owner's map 28050 binds it)
        self.assertEqual(gamepad.parse_layout('{"menu": "dpad_down"}'), [(101, (bp.R_GAMEPAD, 13))])
        self.assertTrue(gamepad.cmd_backup(None, 3, self.store).startswith("OK"))
        self.assertTrue(self.apply('{"menu": "dpad_down"}', 3).startswith("OK"))
        f = self.dev.files
        amap = bp.parse_assignment_map(f[bp.field(f[28020], bp.AMAP_OFS)])
        self.assertEqual([(k, f[a[0][1]]) for k, a in amap], [(101, bp.remap_file(bp.R_GAMEPAD, 13))])
        self.assertEqual(f[28023][2 + 101], self.orig[28023][2 + 101] & ~1)    # Menu no longer types

    STANDARD = ('{"w":"ls_up","a":"ls_left","s":"ls_down","d":"ls_right","i":"rs_up","j":"rs_left","k":"rs_down",'
                '"l":"rs_right","capslock":"lt","semicolon":"rt","space":"a","enter":"a","backspace":"b","r":"y","f":"x",'
                '"c":"b","q":"lb","o":"rb","x":"ls_click","m":"rs_click","tab":"back","esc":"start","lwin":"guide",'
                '"rshift":"dpad_up","ralt":"dpad_left","menu":"dpad_down","rctrl":"dpad_right"}')

    def test_two_layouts_share_files_and_restore_deletes_a_shared_file_last(self):
        # S2 (agent/research/design-layouts.md): Standard on 3, Racing (w=rt, s=lt) on 4 fit in <= 27 ids
        racing = self.STANDARD.replace('"w":"ls_up"', '"w":"rt"').replace('"s":"ls_down"', '"s":"lt"')
        for p, text in ((3, self.STANDARD), (4, racing)):
            self.assertTrue(gamepad.cmd_backup(os.path.join(self.store, f"backup-p{p}"), p, self.store).startswith("OK"))
            msg = self.apply(text, p)
            self.assertTrue(msg.startswith("OK"), msg)
        self.assertIn("23 remap files (0 new, 23 shared)", msg)
        f = self.dev.files
        own = sorted(i for i in f if i in bp.OWN)
        self.assertEqual(len(own), 27)
        for pfid in (28020, 28030):               # each map names only files that hold what its layout sends
            amap = bp.parse_assignment_map(f[bp.field(f[pfid], bp.AMAP_OFS)])
            self.assertEqual(len(amap), 27)
            self.assertTrue(all(a[0][1] in bp.OWN and f[a[0][1]][:3] == bytes([0x6e, 7, 5]) for _k, a in amap))
        self.assertTrue(gamepad.cmd_restore(None, 3, self.store).startswith("OK"))
        left = sorted(i for i in f if i in bp.OWN)
        self.assertEqual(len(left), 24)           # Racing's 23 files and its map stay; Standard's own 2 + map go
        amap4 = bp.parse_assignment_map(f[bp.field(f[28030], bp.AMAP_OFS)])
        self.assertTrue(all(a[0][1] in f for _k, a in amap4))
        self.assertTrue(gamepad.cmd_restore(None, 4, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_apply_needs_backup(self):
        with self.assertRaises(gamepad.Refused):
            self.apply('{"a": "key:a"}')
        self.assertEqual(self.changed(), [])


ISO_61 = list(range(4, 49)) + [50, 51, 52, 54, 55, 56, 57, 100, 101] + list(range(105, 112))


class TypingKeys(unittest.TestCase):
    """S3: the keys typing assigns come from the key-mapping file and property 0x0041."""
    def test_iso_61(self):
        keys = gamepad.typing_keys(backup(28003), 2)
        self.assertEqual([k for k, _c in keys], ISO_61)
        self.assertEqual(len(keys), 61)
        self.assertEqual(dict(keys)[4], 0x04)
        self.assertEqual([dict(keys)[i] for i in range(105, 112)], list(range(0xE0, 0xE7)))
        self.assertEqual((dict(keys)[50], dict(keys)[100], dict(keys)[101]), (0x32, 0x64, 0x65))

    def test_ansi_and_unknown(self):
        ansi = [k for k, _c in gamepad.typing_keys(backup(28003), 1)]
        self.assertIn(49, ansi)
        self.assertNotIn(50, ansi)
        self.assertNotIn(100, ansi)
        for v in (0, 3, 4):
            with self.assertRaises(gamepad.Refused) as cm:
                gamepad.typing_keys(backup(28003), v)
            self.assertIn("not known", str(cm.exception))

    def test_fn_targets(self):
        self.assertEqual([gamepad.FN_TARGETS[gamepad.KEYS[n]] for n in "1 2 3 4 5 6 7 8 9 0 minus equal".split()],
                         list(range(0x3A, 0x46)))
        # the manual's rows that send a keyboard key (agent/research/fn-layer.md), HID page 0x07
        k = gamepad.KEYS
        want = {k["esc"]: 0x35, k["backspace"]: 0x4C, k["i"]: 0x49, k["o"]: 0x47, k["p"]: 0x46,
                k["lbracket"]: 0x4A, k["rbracket"]: 0x4D, k["backslash"]: 0x4B, 50: 0x4B, k["enter"]: 0x4E,
                k["ralt"]: 0x50, 101: 0x51, k["rshift"]: 0x52, k["rctrl"]: 0x4F}
        self.assertEqual({i: gamepad.FN_TARGETS[i] for i in want}, want)
        self.assertEqual(len(gamepad.FN_TARGETS), 12 + len(want))
        self.assertEqual({i for i, (_u, seen) in gamepad.FN_LAYER.items() if seen == "snippet"},
                         {k["enter"], k["ralt"], 101, k["rshift"], k["rctrl"]})
        self.assertTrue(all(seen in ("read", "snippet") for _u, seen in gamepad.FN_LAYER.values()))
        # media (L ; ' , . /) and firmware rows (Tab, Q-T, Caps, G, H, J, Z, N, M, Win) are never assigned
        for n in "l semicolon apostrophe comma period slash tab q w e r t capslock g h j z n m lwin".split():
            self.assertNotIn(k[n], gamepad.FN_TARGETS, n)

    def test_merge_theirs_win(self):
        user = bp.parse_assignment_map(backup(28050))           # profile 2: 110, 111, 101, 109 -> arrows
        ours = [(30, [(0, 31000, 0x41, 0), (1, 31001, 0x41, 0)])]  # an earlier typing entry: replaced
        keep, ident, fn, targets = gamepad.typing_plan(backup(28013), 2, user + ours)
        self.assertEqual(keep, user)
        self.assertEqual({a[0] for _k, acts in user for a in acts}, {0})      # the user's are plain actions
        self.assertEqual([k for k, _c in ident], [k for k in ISO_61 if k not in (110, 111, 101, 109)])
        # flag 1 differs from theirs, so their 4 keys get the factory Fn rows too; ISO: # (50), not \ (49)
        self.assertEqual([k for k, _c in fn], [k for k in ISO_61 if k in gamepad.FN_TARGETS])
        self.assertEqual(len(fn), 25)
        self.assertNotIn(49, dict(fn))
        self.assertEqual(len(targets), 57 + 25)

    def test_merge_per_flag(self):
        # the user's own Fn action on Backspace (flag 1, their file 28046) and a plain one on a (flag 0);
        # a mixed entry (theirs + an earlier pool action) keeps theirs only
        user = [(42, [(1, 28046, 0x41, 0)]), (4, [(0, 28045, 0x41, 0), (1, 31005, 0x41, 0)])]
        keep, ident, fn, _t = gamepad.typing_plan(backup(28003), 2, user)
        self.assertEqual(keep, [(42, [(1, 28046, 0x41, 0)]), (4, [(0, 28045, 0x41, 0)])])
        self.assertIn((42, 0x2A), ident)                        # Backspace still types itself
        self.assertNotIn(42, dict(fn))                          # their Fn+Backspace wins over Delete
        self.assertNotIn(4, dict(ident))                        # their a wins
        ids = {(bp.R_KEYBOARD, c): 31000 + c for _k, c in ident + fn}
        amap = dict(bp.parse_assignment_map(gamepad.typing_map(keep, ident, fn, ids)))
        self.assertEqual(amap[42], [(0, 31000 + 0x2A, 0x41, 0), (1, 28046, 0x41, 0)])
        self.assertEqual(amap[4], [(0, 28045, 0x41, 0)])
        self.assertEqual(amap[41], [(0, 31000 + 0x29, 0x41, 0), (1, 31000 + 0x35, 0x41, 0)])

    def test_keymap_guard(self):
        old = backup(28003)
        new = bp.keymap_file(old, [4, 30], (), [30])
        self.assertEqual((old[2 + 4], new[2 + 4], old[2 + 30], new[2 + 30]), (0x39, 0x38, 0x3b, 0x38))
        gamepad.check_typing_keymap(old, new)
        for bad in (new[:6] + bytes([new[6] | 4]) + new[7:],      # bit2 changed
                    new[:6] + bytes([new[6] | 2]) + new[7:],      # bit1 set where it was clear
                    new[:1] + b"\x00" + new[2:], new[:-1]):        # header, length
            with self.assertRaises(gamepad.Refused):
                gamepad.check_typing_keymap(old, bad)


class TypingRun(DeviceBase):
    """typing and restore on a FileDevice with the developer's 2026-12-12 dump (5 profiles, none with
    a layout; profile 2 holds the user's 4 arrow remaps)."""
    def typing(self, profile=None):
        return gamepad.cmd_typing(profile, self.store)

    def pool(self):
        return sorted(f for f in self.dev.files if f in bp.POOL)

    def test_profile1_bytes_and_restore(self):
        msg = self.typing(1)
        self.assertTrue(msg.startswith("OK profile 1: 61 keys type, 25 factory Fn combinations set, kept 0"), msg)
        self.assertIn("(made now)", msg)
        self.assertNotIn("Delete", msg)
        f = self.dev.files
        self.assertEqual(self.changed(), [28000, 28003] + self.pool())
        self.assertEqual(len(self.pool()), 61 + 25 + 1)          # 61 keys + 12 F-keys + 13 other Fn targets + map
        amap_fid = bp.field(f[28000], bp.AMAP_OFS)
        self.assertIn(amap_fid, bp.POOL)
        amap = dict(bp.parse_assignment_map(f[amap_fid]))
        self.assertEqual(sorted(amap), ISO_61)
        a = amap[4]
        self.assertEqual((len(a), a[0][0], a[0][2]), (1, 0, 0x41))
        self.assertEqual(f[a[0][1]].hex(), "6e070100000000000104")                 # a sends a
        one = amap[30]
        self.assertEqual([(fl, f[fid].hex()[-4:]) for fl, fid, _o, _d in one], [(0, "011e"), (1, "013a")])
        self.assertEqual(f[amap[106][0][1]].hex()[-4:], "01e1")                     # lshift sends 0xE1
        fn = {k: (f[a[1][1]].hex(), a[1][0], a[1][2]) for k, a in amap.items() if len(a) == 2}
        self.assertEqual(sorted(fn), sorted(k for k in ISO_61 if k in gamepad.FN_TARGETS))
        self.assertTrue(all(fl == 1 and o == 0x41 for _h, fl, o in fn.values()))
        self.assertEqual({k: h for k, (h, _fl, _o) in fn.items() if k not in [*range(30, 40), 45, 46]},
                         {41: "6e070100000000000135", 42: "6e07010000000000014c", 12: "6e070100000000000149",
                          18: "6e070100000000000147", 19: "6e070100000000000146", 47: "6e07010000000000014a",
                          48: "6e07010000000000014d", 50: "6e07010000000000014b", 40: "6e07010000000000014e",
                          111: "6e070100000000000150", 101: "6e070100000000000151", 110: "6e070100000000000152",
                          109: "6e07010000000000014f"})
        self.assertEqual(f[amap[42][0][1]].hex()[-4:], "012a")                     # Backspace still sends itself
        self.assertEqual(f[bp.field(f[28000], bp.AMAP_OFS)][4 + 2 * 61 + 10 * 86:], b"")   # 61 entries, 86 actions
        km, old = f[28003], self.orig[28003]
        self.assertEqual([i - 2 for i in range(2, len(km)) if km[i] != old[i]],
                         [k for k in ISO_61 if old[2 + k] & 1 or (k in gamepad.FN_TARGETS and old[2 + k] & 2)])
        for k in (49, 115, 116, 117, 118, 119, 122):                 # not on ISO, or no keyboard code
            self.assertEqual(km[2 + k], old[2 + k], k)
        again = self.typing(1)
        self.assertIn("already so: nothing written", again)
        self.assertNotIn("(made now)", again)
        msg = gamepad.cmd_restore(None, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertEqual(self.changed(), [])

    def test_user_assignments_win_on_profile2(self):
        msg = self.typing(2)
        self.assertIn("profile 2: 57 keys type, 25 factory Fn combinations set, kept 4 of your assignments", msg)
        f = self.dev.files
        amap = bp.parse_assignment_map(f[bp.field(f[28010], bp.AMAP_OFS)])
        user = bp.parse_assignment_map(self.orig[28050])
        self.assertEqual([(k, a[:-1]) for k, a in amap[:4]], user)                  # theirs verbatim, first
        # their keys hold plain actions only, so each gets its factory Fn action (flag 1) after theirs
        self.assertEqual([(a[-1][0], f[a[-1][1]].hex()[-4:]) for _k, a in amap[:4]],
                         [(1, f"01{gamepad.FN_TARGETS[k]:02x}") for k, _a in user])
        km, old = f[28013], self.orig[28013]
        for k, _a in user:
            self.assertEqual((km[2 + k] & 1, km[2 + k] & 2), (old[2 + k] & 1, 0), k)   # bit 1 cleared only
        self.assertIn("already so: nothing written", self.typing(2))
        self.assertTrue(gamepad.cmd_restore(None, 2, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_all_profiles_share_and_restore_one_by_one(self):
        self.apply_racing_on(2)
        msg = self.typing()
        self.assertTrue(msg.startswith("OK profile 1:"), msg)
        self.assertIn("left alone: 2 (gamepad)", msg)
        self.assertIn("profile 3: 61 keys type, 25 factory Fn combinations set, kept 0 of your assignments", msg)
        self.assertIn("0 new and 86 shared pool files", msg)                         # profile 3 reuses 1's
        self.assertEqual(len(self.pool()), 86 + 4)                                    # + one map per profile
        racing = {i: d for i, d in self.dev.files.items() if i in bp.OWN}
        for p, left in ((1, 3), (3, 2), (4, 1)):
            self.assertTrue(gamepad.cmd_restore(None, p, self.store).startswith("OK"))
            self.assertEqual(len(self.pool()), 86 + left)          # shared files stay; each map left is a profile's
        self.assertTrue(gamepad.cmd_restore(None, 5, self.store).startswith("OK"))
        self.assertEqual(self.pool(), [])
        self.assertEqual({i: d for i, d in self.dev.files.items() if i in bp.OWN}, racing)  # profile 2 untouched
        self.assertTrue(gamepad.cmd_restore(None, 2, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def apply_racing_on(self, p):
        gamepad.cmd_backup(None, p, self.store)
        self.assertTrue(gamepad.cmd_apply(gamepad.DEFAULT_LAYOUT, p, self.store).startswith("OK"))

    def test_gamepad_profile_refused(self):
        self.apply_racing_on(2)
        before = dict(self.dev.files)
        with self.assertRaises(gamepad.Refused) as cm:
            self.typing(2)
        self.assertIn("profile 2 is a gamepad profile", str(cm.exception))
        self.assertIn("gamepad.py restore --profile 2", str(cm.exception))
        self.assertEqual(self.dev.files, before)

    def test_gamepad_assignment_of_another_program_counts(self):
        f = dict(self.dev.files)
        f[28046] = bp.remap_file(bp.R_GAMEPAD, 0)                     # the user's Up key now sends pad A
        self.dev.files = f
        self.assertIn("left alone: 2 (gamepad)", self.typing())

    def test_oldest_backup_with_an_old_layout_is_not_used(self):
        # the device's profile 1: its oldest backup holds the 28100-28104 layout of 2026-12-12
        old = os.path.join(self.store, "backup-20261212-184822")
        gamepad.write_backup(old, {15: self.orig[15], 28000: self.orig[28000], 28100: b"x"},
                             {"created": "2026-12-12T18:48:22+01:00", "profile_index": 1, "profile_fid": 28000})
        msg = self.typing(1)
        self.assertIn("(made now)", msg)
        self.assertNotIn(old, msg)
        self.assertTrue(gamepad.cmd_restore(None, 1, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_apply_over_typing_then_restore(self):
        self.typing(1)
        tmap = bp.field(self.dev.files[28000], bp.AMAP_OFS)
        msg = gamepad.cmd_apply(gamepad.DEFAULT_LAYOUT, 1, self.store)
        self.assertTrue(msg.startswith("OK"), msg)
        self.assertNotIn(tmap, self.dev.files)                       # the typing map it replaced is gone
        amap = dict(bp.parse_assignment_map(self.dev.files[bp.field(self.dev.files[28000], bp.AMAP_OFS)]))
        self.assertEqual(len(amap), 28)                              # the layout replaces typing (L2)
        self.assertEqual(self.dev.files[28003], bp.keymap_file(self.orig[28003], sorted(amap)))
        self.assertTrue(gamepad.cmd_restore(None, 1, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_rerun_deletes_pool_files_nobody_names(self):
        self.typing(1)
        f = self.dev.files
        mfid = bp.field(f[28000], bp.AMAP_OFS)
        entries = bp.parse_assignment_map(f[mfid])
        a_file = dict(entries)[4][0][1]
        # the user gives a (key 4) their own assignment: the Up file of profile 2 (28046)
        f[mfid] = bp.assignment_map([], [(k, [(0, 28046, 0x41, 0)] if k == 4 else acts) for k, acts in entries])
        msg = self.typing(1)
        self.assertIn("60 keys type, 25 factory Fn combinations set, kept 1 of your assignments", msg)
        self.assertIn("deleted 1 unused", msg)
        self.assertNotIn(a_file, f)
        self.assertEqual(dict(bp.parse_assignment_map(f[mfid]))[4], [(0, 28046, 0x41, 0)])

    def test_pool_budget_all_five_profiles(self):
        # every profile typing (profile 2 with the user's 4 arrows): 86 shared files + 5 maps of 128 ids
        msg = self.typing()
        self.assertNotIn("left alone", msg)
        self.assertEqual(len(self.pool()), 86 + 5)
        self.assertLessEqual(len(self.pool()), len(bp.POOL))
        self.assertTrue(all(len(self.dev.files[f]) <= 4 + 2 * 61 + 10 * 86 for f in self.pool()))
        for p in range(1, 6):
            self.assertTrue(gamepad.cmd_restore(None, p, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_users_fn_action_wins_and_restore_exact(self):
        # the user has their own Fn+Backspace on profile 1 (flag 1, their file 28046 = Up)
        f = self.dev.files
        self.assertEqual(bp.field(f[28000], bp.AMAP_OFS), 0)            # profile 1 has no map in the dump
        self.assertNotIn(28060, f)
        f[28060] = bp.assignment_map([], [(42, [(1, 28046, 0x41, 0)])])  # a map as Web Hub would write it
        f[28000] = bp.profile_file(f[28000], 28060)
        self.orig = dict(f)
        msg = self.typing(1)
        self.assertIn("61 keys type, 24 factory Fn combinations set, kept 1 of your assignments", msg)
        amap = dict(bp.parse_assignment_map(f[bp.field(f[28000], bp.AMAP_OFS)]))
        self.assertEqual(amap[42][1], (1, 28046, 0x41, 0))
        self.assertEqual((amap[42][0][0], f[amap[42][0][1]].hex()[-4:]), (0, "012a"))
        self.assertIn("already so: nothing written", self.typing(1))
        self.assertTrue(gamepad.cmd_restore(None, 1, self.store).startswith("OK"))
        self.assertEqual(self.changed(), [])

    def test_unknown_physical_layout_refused(self):
        self.dev.props[0x41] = 3
        with self.assertRaises(gamepad.Refused):
            self.typing(1)
        self.assertEqual(self.changed(), [])

    def test_cli(self):
        import contextlib, io
        out = io.StringIO()
        with mock.patch.object(gamepad.osplat, "data_dir", lambda: self.store), contextlib.redirect_stdout(out):
            self.assertEqual(gamepad.main(["gamepad.py", "typing", "--profile", "3"]), 0)
        self.assertTrue(out.getvalue().startswith("gamepad: OK profile 3: 61 keys type"), out.getvalue())


class StatusWords(DeviceBase):
    """S4: status names each profile gamepad, typing or plain, and warns on a plain profile in gamepad mode without the
    flag that keeps it typing (value 1 of earlier versions)."""
    def status(self, pid=gamepad.PID_NORMAL, value=1):
        with mock.patch.object(gamepad, "usb_pid", lambda: pid), mock.patch.object(gamepad, "pad_node", lambda: None):
            self.dev.props[gamepad.P_GAMEPAD] = value if pid == gamepad.PID_PAD else 0
            line = gamepad.cmd_status(None, self.store)
        self.assertIn("; proposal: ", line)          # S4: tested in test_setup.Destinations; left out here
        off = "; keyboard's game mode: own press depth off, own Rapid Trigger off"      # test_setup.GameMode
        self.assertIn(off + "; layouts: ", line)
        line = line.replace(off, "")
        return re.sub(r"; layouts: .*?; proposal: .*?; 1 never proposed", "", line)

    def test_words_and_warning(self):
        line = self.status()
        self.assertTrue(line.startswith("OK pid=2b31 mode=normal active_profile=1 profile=1 (file 28000) "
                                        "layout=none pad=none value=0 profiles="), line)
        self.assertTrue(line.endswith(" profiles=1:plain 2:plain 3:plain 4:plain 5:plain; setup: not set up"), line)
        gamepad.cmd_backup(None, 2, self.store)
        gamepad.cmd_apply(gamepad.layout_file("standard"), 2, self.store)
        gamepad.write_dest(self.store, {"standard": 2, "racing": None})       # the user's choice: Standard on 2
        gamepad.cmd_typing(1, self.store)
        self.assertTrue(self.status().endswith(" profiles=1:typing 2:gamepad 3:plain 4:plain 5:plain; setup: needs "
                                               "gamepad.py setup again (profile 2 is missing part of its setup)"))
        self.assertNotIn("warning", self.status(gamepad.PID_PAD))             # active profile 1 types
        self.dev.props[0x6e] = 2                                                # Fn+E: profile 3
        line = self.status(gamepad.PID_PAD)
        self.assertTrue(line.startswith("OK pid=2b53 mode=gamepad active_profile=3 profile=3 (file 28020) "), line)
        self.assertTrue(line.endswith(" profiles=1:typing 2:gamepad 3:plain 4:plain 5:plain; setup: needs gamepad.py "
                                      "setup again (profile 2 is missing part of its setup); warning: gamepad mode "
                                      "is on without the setting that keeps other keys typing, so the active profile 3 "
                                      "types nothing; run: gamepad.py setup"), line)
        self.assertNotIn("warning", self.status(gamepad.PID_PAD, 9))          # with the flag it types
        self.assertNotIn("warning", self.status())                              # mode off: it types
        self.dev.props[0x6e] = 1
        self.assertNotIn("warning", self.status(gamepad.PID_PAD))             # gamepad profile: as meant

    def test_unreadable_map_is_unknown(self):
        f = self.dev.files
        del f[28050]                                                            # profile 2's map
        self.assertIn(" 2:unknown ", self.status())
        self.assertEqual(gamepad.plain_warning(gamepad.PID_PAD, 1, None, ["plain"]), "")
        self.assertEqual(gamepad.plain_warning(gamepad.PID_PAD, None, [0], ["plain"]), "")   # value not read: no claim


class ActuationBytes(unittest.TestCase):
    F = bytes([0x30, 0, 3, 4, 1, 20, 26, 1, 20, 44, 1, 20])            # a, w, space at 2.0 mm

    def test_only_distance_bytes_of_the_keys(self):
        new, missing = bp.actuation_file(self.F, [26, 7], 2)
        self.assertEqual((new.hex(), missing), ("3000030401141a0102" "2c0114", [7]))
        gamepad.check_actuation_write(self.F, new, [26])

    def test_guard(self):
        for bad in (self.F[:7] + b"\x00" + self.F[8:],                   # w's flags
                    self.F[:5] + b"\x02" + self.F[6:],                   # a's distance, a not analog
                    self.F[:1] + b"\x01" + self.F[2:],                   # header
                    self.F[:-1]):                                        # length
            with self.assertRaises(gamepad.Refused):
                gamepad.check_actuation_write(self.F, bad, [26])

    def test_format_refused(self):
        for b in (b"", self.F[:-1], self.F[:2] + b"\x04" + self.F[3:]):
            with self.assertRaises(ValueError):
                bp.actuation_entries(b)

    def test_plan(self):
        self.assertEqual(gamepad.actuation_plan(28015, self.F, [], set()), (None, ""))
        self.assertIn("outside 28000-28099", gamepad.actuation_plan(28105, self.F, [26], set())[1])
        self.assertIn("shared with another profile", gamepad.actuation_plan(28015, self.F, [26], {28015})[1])
        self.assertIn("cannot be read", gamepad.actuation_plan(28015, None, [26], set())[1])
        self.assertEqual(gamepad.analog_keys(gamepad.parse_layout(gamepad.json.dumps(
            {"w": "rt", "s": "lt", "a": "ls_left", "d": "rs_down", "space": "a", "1": "dpad_up", "b": "key:a"}))),
            [26, 22, 4, 7])


class ReadCache(DeviceBase):
    """S6: one run's reads are asked once; writes and deletes update the cache; a readback asks the keyboard."""
    def opens(self, fn):
        n = len([p for p in self.sent if p[3] == bp.C_OPEN])
        fn()
        return len([p for p in self.sent if p[3] == bp.C_OPEN]) - n

    def setUp(self):
        super().setUp()
        self.sent = []
        real = self.dev.write

        def spy(p):
            self.sent.append(bytes(p))
            return real(p)
        self.dev.write = spy

    def test_cache(self):
        with gamepad.Session() as k:
            self.assertEqual(self.opens(lambda: k.read_file(28050)), 1)
            self.assertEqual(self.opens(lambda: k.read_file(28050)), 1)          # no cache by default
            k.use_cache()
            self.assertEqual(self.opens(lambda: (k.read_file(28050), k.read_file(28050), k.file_exists(28050))), 1)
            self.assertEqual(self.opens(lambda: (k.file_exists(28100), k.file_exists(28100))), 1)
            self.assertIsNone(k.read_strict(28100))                             # learnt: does not exist
            self.assertEqual(self.opens(lambda: k.write_file(28100, bp.remap_file(5, 1))), 2)  # probe + create
            self.assertEqual(k.read_file(28100), bp.remap_file(5, 1))           # read again after the write
            self.dev.files[28100] = b"changed behind our back"
            self.assertFalse(k.verify(28100, bp.remap_file(5, 1)))             # a readback asks the keyboard
            k.delete_file(28100)
            self.assertFalse(k.file_exists(28100))
            self.assertGreater(k.sent, 0)


class Whitelist(unittest.TestCase):
    def test_set_allowed(self):
        for p, v in bp.SET_OK:
            bp.check_packet(bp.C_SET, [p & 0xFF, p >> 8, v, 0, 0, 0])

    def test_set_rejected(self):
        for d in ([3, 0, 3, 0, 0, 0], [3, 0, 5, 0, 0, 0], [4, 0, 1, 0, 0, 0], [0x6e, 0, 0, 0, 0, 0],
                  [0x1a, 1, 2, 0, 0, 0], [0x1a, 1, 10, 0, 0, 0], [0x1a, 1, 11, 0, 0, 0],
                  [0xfa, 0, 2, 0, 0, 0], [0xec, 0, 2, 0, 0, 0], [0xfa, 0, 1, 1, 0, 0], [0xfa, 1, 0, 0, 0, 0],
                  [0xe3, 0, 0, 0, 0, 0], [0xeb, 0, 0, 0, 0, 0], [0xe5, 0, 1, 0, 0, 0],      # other Game Mode properties
                  [0x1a, 1, 8, 0, 0, 0], [3, 0, 1, 1, 0, 0], [3, 0]):
            with self.assertRaises(bp.Rejected, msg=d):
                bp.check_packet(bp.C_SET, d)

    def test_dangerous_commands(self):
        for c in (0x0A, 0x0F, 0x10, 0x04, 0x00):
            with self.assertRaises(bp.Rejected):
                bp.check_packet(c, [])

    def test_write_only_allowed_files(self):
        bp.check_packet(bp.C_WBEGIN, [0], 28100)
        bp.check_packet(bp.C_WCHUNK, [0], 28149)
        bp.check_packet(bp.C_WBEGIN, [0], 28000, {28000})
        for fid, extra in ((None, set()), (28000, set()), (28005, {28000}), (28099, set()), (28150, set()),
                           (15, {15}), (30999, {30999}), (31128, {31128}), (30998, set())):
            with self.assertRaises(bp.Rejected, msg=fid):
                bp.check_packet(bp.C_WBEGIN, [0], fid, extra)

    def test_delete_create_only_own(self):
        bp.check_packet(bp.C_DELETE, (28100).to_bytes(2, "little"))
        bp.check_packet(bp.C_CREATE, (28149).to_bytes(2, "little"))
        for fid in (28000, 28003, 28099, 28150, 15, 30999, 31128):
            for c in (bp.C_DELETE, bp.C_CREATE):
                with self.assertRaises(bp.Rejected):
                    bp.check_packet(c, fid.to_bytes(2, "little"))

    def test_pool_range(self):
        """S3: 31000-31127 is the second owned range: create, write, delete as in 28100-28149."""
        for fid in (31000, 31064, 31127):
            bp.check_packet(bp.C_WBEGIN, [0], fid)
            bp.check_packet(bp.C_WCHUNK, [0], fid)
            for c in (bp.C_CREATE, bp.C_DELETE):
                bp.check_packet(c, fid.to_bytes(2, "little"))
        for fid in (31128, 28099, 30999):
            with self.assertRaises(bp.Rejected):
                bp.check_packet(bp.C_WBEGIN, [0], fid)
            for c in (bp.C_CREATE, bp.C_DELETE):
                with self.assertRaises(bp.Rejected):
                    bp.check_packet(c, fid.to_bytes(2, "little"))
        self.assertEqual(bp.SET_OK, {(3, 1), (3, 2), (0x011a, 0), (0x011a, 1), (0x011a, 9),
                                     (0x00fa, 0), (0x00fa, 1), (0x00ec, 0), (0x00ec, 1)})
        k = bp.Kb.__new__(bp.Kb)
        k.writable = set()
        with self.assertRaises(bp.Rejected):
            k.write_file(31128, b"x")

    def test_allow_write_only_profile_region(self):
        k = bp.Kb.__new__(bp.Kb)                       # no device: must raise before any send
        k.writable = set()
        k.allow_write(28010)
        for fid in (15, 75, 28100, 30999, 31000):
            with self.assertRaises(bp.Rejected):
                k.allow_write(fid)

    def test_write_file_rejects_before_io(self):
        k = bp.Kb.__new__(bp.Kb)
        k.writable = set()
        for fid in (28005, 28000, 15):
            with self.assertRaises(bp.Rejected):
                k.write_file(fid, b"x")


class Shortcuts(unittest.TestCase):
    def test_entry(self):
        t = osplat_linux.desktop_entry("/opt/x/tools/gamepad.py")
        self.assertIn("Exec=python3 /opt/x/tools/gamepad.py toggle --notify\n", t)
        self.assertTrue(t.startswith("[Desktop Entry]\nType=Application\n"))
        t = osplat_linux.desktop_entry('/home/a b/$x"/gamepad.py')
        self.assertIn('Exec=python3 "/home/a b/\\$x\\"/gamepad.py" toggle --notify', t)

    def test_install_uninstall(self):
        with tempfile.TemporaryDirectory() as home:
            os.mkdir(os.path.join(home, "Desktop"))
            self.assertTrue(gamepad.cmd_install_shortcuts(home).startswith("OK"))
            app = os.path.join(home, ".local/share/applications", osplat_linux.DESKTOP_NAME)
            desk = os.path.join(home, "Desktop", osplat_linux.DESKTOP_NAME)
            with open(app) as f:
                self.assertEqual(f.read(), osplat_linux.desktop_entry(gamepad.SCRIPT))
            self.assertTrue(os.access(desk, os.X_OK))
            self.assertEqual(gamepad.cmd_uninstall_shortcuts(home), f"OK removed {app} {desk}")
            self.assertFalse(os.path.exists(app) or os.path.exists(desk))
            self.assertEqual(gamepad.cmd_uninstall_shortcuts(home), "OK removed nothing (no shortcuts found)")

    def test_no_desktop_dir(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(len(osplat_linux.shortcut_paths(home)), 1)


class Cli(unittest.TestCase):
    def test_usage(self):
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(gamepad.main(["gamepad.py"]), 2)
            self.assertEqual(gamepad.main(["gamepad.py", "bogus"]), 2)
            self.assertEqual(gamepad.main(["gamepad.py", "apply", "--profile", "6"]), 2)
            self.assertEqual(gamepad.main(["gamepad.py", "apply", "layouts/racing.json"]), 2)   # --profile required
            self.assertEqual(gamepad.main(["gamepad.py", "restore", "--profile"]), 2)
            self.assertEqual(gamepad.main(["gamepad.py", "on", "extra"]), 2)

    def test_help_says_what_changes_and_how_to_undo(self):
        """Each command that changes the keyboard explains itself in its own --help."""
        choices = next(a for a in gamepad.build_parser()._actions if getattr(a, "choices", None)).choices
        want = {"setup": ["gamepad.py reset", "every other profile type", "0.2 mm", "Fn+Q to Fn+T", "left as it is",
                          "--standard N --racing M chooses", "own key settings", "kept until reset", "is switched off"],
                "reset": ["back as it was", "gamepad mode off", "Safe to run again"],
                "on": ["Profiles without a gamepad layout keep typing", "switched off again", "gamepad.py off"],
                "off": ["typing works again"], "webhub": ["Web Hub", "switches the mode off", "run gamepad.py setup"],
                "backup": ["Nothing on the keyboard changes"],
                "apply": ["Refused unless a backup", "gamepad.py restore --profile N", "0.2 mm",
                          "puts the actuation file back"],
                "restore": ["before this tool changed it", "replacing"], "toggle": ["on --help"],
                "typing": ["Undo: gamepad.py restore --profile N", "backup", "F1-F12", "refused"],
                "status": ["Only reads", "gamepad", "typing", "plain", "keeps plain profiles typing"], "keys": ["Does not touch the keyboard"],
                "install-shortcuts": ["gamepad.py uninstall-shortcuts"],
                "uninstall-shortcuts": ["Nothing on the keyboard changes"]}
        top = " ".join(gamepad.build_parser().format_help().split())
        self.assertNotIn("does not type", top)
        self.assertLess(top.index("gamepad.py setup puts"), top.index("separate steps"))     # the one command first
        for t in ("typing", "then: gamepad.py on", "keep typing", "--standard N --racing M", "own key settings", "reset"):
            self.assertIn(t, top)
        for cmd, texts in want.items():
            text = " ".join(choices[cmd].format_help().split())
            for t in texts:
                self.assertIn(t, text, cmd)

    def test_keys(self):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(gamepad.main(["gamepad.py", "keys"]), 0)
        self.assertIn("ls_left", out.getvalue())


class FirstMinute(unittest.TestCase):
    """L3: the plain lines a newcomer sees when the keyboard is busy, locked, absent; the flat archive."""
    def cli(self, *argv):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gamepad.main(["gamepad.py", *argv])
        return code, out.getvalue()

    def test_busy_session_is_one_plain_line(self):
        class Other:                        # each reply belongs to another program's session start
            pending = False

            def write(self, payload):
                self.pending = True

            def read(self, timeout):
                if not self.pending:
                    return None
                self.pending = False
                return bytes([0, 0, 0, bp.C_SESSION, 0, 9, 9, 9, 9, 7]) + bytes(54)

            def close(self):
                pass
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL), \
             mock.patch.object(gamepad.osplat, "open_vendor", Other):
            for cmd in ("status", "on", "backup"):
                self.assertEqual(self.cli(cmd), (1, "gamepad: FAIL the keyboard is busy with another program; "
                                                    "try again\n"), cmd)

    def test_permission_denied(self):
        def locked():
            raise PermissionError(13, "Permission denied", "/dev/hidraw3")
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL), \
             mock.patch.object(gamepad.osplat, "open_vendor", locked):
            for cmd in ("status", "off"):
                self.assertEqual(self.cli(cmd), (1, "gamepad: FAIL cannot open the keyboard (permission denied): "
                                                    "install the udev rule udev/70-clipper.rules, see README\n"))

    def test_unplugged(self):
        line = "gamepad: FAIL keyboard not found: check the USB cable (expects 1b1c:2b31 or 2b53)\n"
        with mock.patch.object(gamepad, "usb_pid", return_value=None):
            for cmd in ("status", "on", "toggle", "backup"):
                self.assertEqual(self.cli(cmd), (1, line), cmd)

        def gone():                         # unplugged between the USB check and the open
            raise FileNotFoundError("keyboard interface 1.2 not found")
        with mock.patch.object(gamepad, "usb_pid", return_value=gamepad.PID_NORMAL), \
             mock.patch.object(gamepad.osplat, "open_vendor", gone):
            self.assertEqual(self.cli("status"), (1, line))

    def test_version_matches_the_plugin(self):
        code, out = self.cli("--version")
        self.assertEqual((code, out), (0, f"gamepad.py {gamepad.VERSION}\n"))
        with open(os.path.join(ROOT, "decky", "package.json")) as f:
            self.assertEqual(json.load(f)["version"], gamepad.VERSION)

    def test_layouts_beside_the_script_else_one_up(self):
        with tempfile.TemporaryDirectory() as d:
            here = os.path.join(d, "tools")
            os.makedirs(here)
            self.assertEqual(gamepad.layouts_dir(here), os.path.join(d, "layouts"))
            os.makedirs(os.path.join(here, "layouts"))
            self.assertEqual(gamepad.layouts_dir(here), os.path.join(here, "layouts"))

    def test_flat_archive(self):
        import shutil, subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as d:
            for f in os.listdir(here):
                if f in ("gamepad.py", "bragi_proto.py") or (f.startswith("osplat") and f.endswith(".py")):
                    shutil.copy(os.path.join(here, f), d)
            shutil.copytree(os.path.join(ROOT, "layouts"), os.path.join(d, "layouts"))
            env = dict(os.environ, HOME=d)
            r = subprocess.run([sys.executable, "-I", os.path.join(d, "gamepad.py"), "keys"],
                               capture_output=True, text=True, env=env, timeout=30)
            self.assertTrue(r.stdout.startswith("gamepad: OK"), r.stdout + r.stderr)
            r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                                "import gamepad; print(gamepad.DEFAULT_LAYOUT)", d],
                               capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.stdout.strip(), os.path.join(d, "layouts", "racing.json"), r.stderr)

    def test_udev_rule_file_is_the_readme_rule(self):
        with open(os.path.join(ROOT, "udev", "70-clipper.rules")) as f:
            rules = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
        with open(os.path.join(ROOT, "README.md")) as f:
            readme = f.read()
        self.assertEqual(len(rules), 1)
        # The README installs the file itself; any rule line it quotes must be the file's line.
        self.assertIn("udev/70-clipper.rules /etc/udev/rules.d/", readme)
        quoted = [ln.strip() for ln in readme.splitlines() if ln.strip().startswith("SUBSYSTEM==")]
        self.assertEqual([q for q in quoted if q != rules[0]], [])
        self.assertIn('ATTRS{idProduct}=="2b31|2b53"', rules[0])


if __name__ == "__main__":
    unittest.main()
