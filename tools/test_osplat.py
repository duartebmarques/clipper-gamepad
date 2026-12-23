"""Platform seam: the transport contract, the whitelist guard around it, and the OS selector."""
import ast, importlib, os, sys, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bragi_proto as bp
import osplat, osplat_linux

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# Product code that could reach the device (research probes in tools/ are not shipped).
PRODUCT = [os.path.join(HERE, f) for f in ("bragi_proto.py", "gamepad.py")] + \
          [os.path.join(HERE, f) for f in sorted(os.listdir(HERE)) if f.startswith("osplat") and f.endswith(".py")] + \
          [os.path.join(ROOT, "decky", "main.py")]


class FakeTransport:
    def __init__(self, replies=(), stale=()):
        self.writes, self.replies, self.stale, self.closed = [], list(replies), list(stale), False

    def write(self, payload):
        self.writes.append(bytes(payload))
        self.stale = []

    def read(self, timeout):
        if self.stale:
            return self.stale.pop(0)
        if self.writes and self.replies:
            return self.replies.pop(0)
        return None

    def close(self):
        self.closed = True


def reply(sid, cmd, status=0, rest=b""):
    return (bytes([0, 0, sid, cmd, status]) + rest + bytes(64))[:64]


class KbTransport(unittest.TestCase):
    def test_default_is_platform_vendor_interface(self):
        t = FakeTransport()
        with mock.patch.object(osplat, "open_vendor", return_value=t):
            k = bp.Kb()
        k.close()
        self.assertTrue(t.closed)

    def test_whitelisted_packet_written_as_64_byte_payload(self):
        t = FakeTransport([reply(0, bp.C_GET, rest=b"\x01\x05")])
        r = bp.Kb(t).tx(bp.C_GET, [0x05, 0x01])
        self.assertEqual(t.writes, [bp.packet(0, bp.C_GET, [0x05, 0x01])])
        self.assertEqual(len(t.writes[0]), 64)
        self.assertEqual(r[5:7], b"\x01\x05")

    def test_rejected_packet_never_reaches_write(self):
        t = FakeTransport()
        k = bp.Kb(t)
        for cmd, data in ((0x0F, []), (0x0A, []), (bp.C_SET, [3, 0, 3, 0, 0, 0]), (bp.C_WBEGIN, [0]),
                          (bp.C_CREATE, (28000).to_bytes(2, "little")), (bp.C_DELETE, (15).to_bytes(2, "little"))):
            with self.assertRaises(bp.Rejected, msg=hex(cmd)):
                k.tx(cmd, data)
        with self.assertRaises(bp.Rejected):
            k.write_file(28005, b"x")
        self.assertEqual(t.writes, [])

    def test_stale_reports_drained_and_foreign_replies_skipped(self):
        t = FakeTransport([reply(0, bp.C_PING), reply(0, bp.C_GET, rest=b"\x07")], stale=[reply(0, bp.C_GET, rest=b"\x09")])
        r = bp.Kb(t).tx(bp.C_GET, [0x6e, 0])
        self.assertEqual(r[5], 7)

    def test_timeout_returns_none(self):
        self.assertIsNone(bp.Kb(FakeTransport()).tx(bp.C_PING, timeout=0.05))


class Hidraw(unittest.TestCase):
    def test_write_adds_report_id_read_returns_64(self):
        with mock.patch.object(osplat_linux.os, "open", return_value=7) as op, \
             mock.patch.object(osplat_linux.os, "write") as wr, \
             mock.patch.object(osplat_linux.os, "read", return_value=bytes(range(64))) as rd, \
             mock.patch.object(osplat_linux.select, "select", side_effect=[([7], [], []), ([], [], [])]), \
             mock.patch.object(osplat_linux.os, "close") as cl:
            t = osplat_linux.HidrawTransport("/dev/hidrawX")
            t.write(bp.packet(2, bp.C_PING))
            self.assertEqual(t.read(0.02), bytes(range(64)))
            self.assertIsNone(t.read(0))
            t.close()
        op.assert_called_once_with("/dev/hidrawX", os.O_RDWR | os.O_NONBLOCK)
        sent = wr.call_args[0][1]
        self.assertEqual((len(sent), sent[0], sent[1:]), (65, 0, bp.packet(2, bp.C_PING)))
        rd.assert_called_once_with(7, 64)
        cl.assert_called_once_with(7)

    def test_wrong_payload_length_rejected(self):
        with mock.patch.object(osplat_linux.os, "open", return_value=7), \
             mock.patch.object(osplat_linux.os, "write") as wr:
            t = osplat_linux.HidrawTransport("/dev/hidrawX")
            for n in (0, 63, 65):
                with self.assertRaisesRegex(ValueError, f"got {n}"):
                    t.write(bytes(n))
        wr.assert_not_called()

    def test_find_hidraw_picks_interface_1_2(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for name, dev in (("hidraw3", "1-1:1.0"), ("hidraw4", "1-1:1.2")):
                tgt = os.path.join(d, "devices", "usb1", dev, "0003:1B1C:2B31.000" + name[-1])
                os.makedirs(tgt)
                os.makedirs(os.path.join(d, name))
                os.symlink(tgt, os.path.join(d, name, "device"))
            # as in sysfs: hidrawN/device -> .../<usb interface>/<hid device>
            self.assertEqual(osplat_linux.find_hidraw("1.2", d), "/dev/hidraw4")
            with self.assertRaises(FileNotFoundError):
                osplat_linux.find_hidraw("1.3", d)


class LinuxHostCalls(unittest.TestCase):
    """The sysfs reads gamepad.py used to do itself, on a fake sysfs tree."""
    def _files(self, d, files):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(d, rel), "w") as f:
                f.write(text)

    def test_usb_pid(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self._files(d, {"1-1/idVendor": "046d\n", "1-1/idProduct": "2b31\n",
                            "1-2/idVendor": "1b1c\n", "1-2/idProduct": "1b2d\n",
                            "1-3/idVendor": "1b1c\n", "1-3/idProduct": "2b53\n", "usb1/idVendor": "1d6b\n"})
            self.assertEqual(osplat_linux.usb_pid(("2b31", "2b53"), d), "2b53")
            self.assertIsNone(osplat_linux.usb_pid(("2b31",), d))

    def test_pad_present(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self._files(d, {"event3/device/name": "Steam Deck\n"})
            self.assertIsNone(osplat_linux.pad_present(d))
            self._files(d, {"event20/device/name": "Generic X-Box pad\n"})
            self.assertEqual(osplat_linux.pad_present(d), "/dev/input/event20")

    def test_vendor_present(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(osplat_linux.vendor_present(d))
            tgt = os.path.join(d, "devices", "1-1:1.2", "0003:1B1C:2B31.0004")
            os.makedirs(tgt)
            os.makedirs(os.path.join(d, "hidraw4"))
            os.symlink(tgt, os.path.join(d, "hidraw4", "device"))
            self.assertTrue(osplat_linux.vendor_present(d))

    def test_data_dir(self):
        self.assertEqual(osplat_linux.data_dir("/home/u"), "/home/u/.local/share/clipper-gamepad")

    def test_gamepad_names_no_linux_path_or_api(self):
        import re
        with open(os.path.join(HERE, "gamepad.py")) as f:
            hits = [ln for ln in f if re.search(r"/sys|/dev/|hidraw|select\.|Desktop Entry", ln)]
        self.assertEqual(hits, [])


class Selector(unittest.TestCase):
    def _load(self, platform):
        saved = sys.modules.pop("osplat")
        try:
            with mock.patch.object(sys, "platform", platform):
                return importlib.import_module("osplat")
        finally:
            sys.modules["osplat"] = saved

    def test_linux_selects_osplat_linux(self):
        m = self._load("linux")
        self.assertIs(m.open_vendor, osplat_linux.open_vendor)
        self.assertIs(m.find_hidraw, osplat_linux.find_hidraw)

    def test_other_system_fails_plainly(self):
        for plat in ("win32", "darwin"):
            m = self._load(plat)
            for name in m.__all__:
                if callable(getattr(m, name)):
                    with self.assertRaisesRegex(m.Unsupported, "not supported on this system yet"):
                        getattr(m, name)()
            with self.assertRaisesRegex(RuntimeError, "not supported on this system yet"):
                m.open_vendor()
            with mock.patch.object(osplat, "open_vendor", m.open_vendor), \
                 self.assertRaisesRegex(RuntimeError, "not supported on this system yet"):
                bp.Kb()


def _write_calls(tree):
    """-> [(enclosing 'Class.func' or 'func', receiver source)] for every `<x>.write(...)` call."""
    out = []

    def walk(node, scope):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.ClassDef)):
                walk(ch, f"{scope}.{ch.name}" if scope else ch.name)
                continue
            if isinstance(ch, ast.Call) and isinstance(ch.func, ast.Attribute) and ch.func.attr == "write":
                out.append((scope, ast.unparse(ch.func.value)))
            walk(ch, scope)
    walk(tree, "")
    return out


class WhitelistGuard(unittest.TestCase):
    """Kb.tx (after check_packet) is the only code that writes to a device transport."""
    def test_only_kb_tx_writes_to_the_transport(self):
        for path in PRODUCT:
            if not os.path.exists(path):
                continue
            name = os.path.basename(path)
            with open(path) as f:
                src = f.read()
            tree = ast.parse(src)
            calls = _write_calls(tree)
            if name == "bragi_proto.py":
                self.assertEqual(calls, [("Kb.tx", "self._t")], name)
            elif name.startswith("osplat"):
                # a platform module writes only inside its transport's own write(), to the OS handle
                bad = [c for c in calls if not c[0].endswith("Transport.write")]
                self.assertEqual(bad, [], name)
            else:
                bad = [c for c in calls if "_t" == c[1].split(".")[-1] or "transport" in c[1].lower()]
                self.assertEqual(bad, [], name)
            if name not in ("bragi_proto.py",) and not name.startswith("osplat"):
                opened = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and
                          ast.unparse(n.func).split(".")[-1] in ("open_vendor", "HidrawTransport")]
                self.assertEqual(opened, [], f"{name} opens a transport itself")
                self.assertNotIn("._t", src, f"{name} reaches into Kb's transport")

    def test_check_packet_runs_before_write_in_tx(self):
        with open(os.path.join(HERE, "bragi_proto.py")) as f:
            tree = ast.parse(f.read())
        tx = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "tx")
        order = [ast.unparse(n.func) for n in ast.walk(tx) if isinstance(n, ast.Call)]
        self.assertLess(order.index("check_packet"), order.index("self._t.write"))
        self.assertEqual(ast.unparse(tx.body[0].value.func), "check_packet")


if __name__ == "__main__":
    unittest.main()
