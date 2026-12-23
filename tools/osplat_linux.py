"""Linux side of the platform seam: finds the keyboard's vendor interface through sysfs and talks
to it through hidraw; USB identity, the gamepad's evdev node, the data folder, desktop shortcuts
and notifications. Builds no packets: tools/bragi_proto.py's Kb.tx is the only caller of
Transport.write, after its whitelist check. Importing this module touches no device."""
import glob, os, pathlib, select, shutil, stat, subprocess

__all__ = ["find_hidraw", "HidrawTransport", "open_vendor", "usb_pid", "vendor_present", "vendor_holders",
           "pad_present", "data_dir", "install_shortcuts", "uninstall_shortcuts", "notify",
           "permission_hint"]
REPORT_LEN = 64                         # hidraw: the device has no numbered reports, 64 B each way
VENDOR = "1b1c"
VENDOR_IFACE = "1.2"                    # USB interface 2: the Bragi command channel
DESKTOP_NAME = "clipper-gamepad-toggle.desktop"
permission_hint = "install the udev rule udev/70-clipper.rules, see README"


def find_hidraw(iface=VENDOR_IFACE, root="/sys/class/hidraw"):
    for h in sorted(glob.glob(root + "/hidraw*")):
        p = os.path.realpath(h + "/device")
        if VENDOR.upper() in p.upper() and p.split("/")[-2].endswith(":" + iface):
            return "/dev/" + os.path.basename(h)
    raise FileNotFoundError(f"keyboard interface {iface} not found")


class HidrawTransport:
    """write(64-byte payload) sends report id 0 + payload; read(timeout) -> 64 bytes or None."""
    def __init__(self, node):
        self._fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)

    def write(self, payload):
        if len(payload) != REPORT_LEN:
            raise ValueError(f"payload must be {REPORT_LEN} bytes, got {len(payload)}")
        os.write(self._fd, b"\0" + bytes(payload))

    def read(self, timeout):
        if select.select([self._fd], [], [], timeout)[0]:
            return os.read(self._fd, REPORT_LEN)
        return None

    def close(self):
        os.close(self._fd)


def open_vendor():
    return HidrawTransport(find_hidraw(VENDOR_IFACE))


def usb_pid(pids, root="/sys/bus/usb/devices"):
    """-> the first of pids (lower-case hex strings) a connected 1b1c device has, else None."""
    for d in sorted(glob.glob(root + "/*")):
        try:
            with open(d + "/idVendor") as f:
                if f.read().strip() != VENDOR:
                    continue
            with open(d + "/idProduct") as f:
                p = f.read().strip()
            if p in pids:
                return p
        except OSError:
            pass
    return None


def vendor_present(root="/sys/class/hidraw"):
    try:
        find_hidraw(VENDOR_IFACE, root)
        return True
    except FileNotFoundError:
        return False


def vendor_holders(proc="/proc", node=None):
    """Other processes that have the keyboard's command interface open -> ["<name> (pid N)", ...].
    Only processes this user may look into are seen (every process for root); [] when the interface is
    not there. Reads /proc only."""
    try:
        node = node or find_hidraw()
    except FileNotFoundError:
        return []
    out = []
    for d in sorted(glob.glob(proc + "/[0-9]*"), key=lambda p: int(os.path.basename(p))):
        pid = int(os.path.basename(d))
        if pid == os.getpid():
            continue
        try:
            fds = os.listdir(d + "/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(f"{d}/fd/{fd}") == node:
                    with open(d + "/comm") as f:
                        out.append(f"{f.read().strip()} (pid {pid})")
                    break
            except OSError:
                continue
    return out


def pad_present(root="/sys/class/input"):
    """-> the evdev node of the keyboard's gamepad (kernel xpad names it "Generic X-Box pad"), else None."""
    for d in sorted(glob.glob(root + "/event*")):
        try:
            with open(d + "/device/name") as f:
                if "Generic X-Box" in f.read():
                    return "/dev/input/" + os.path.basename(d)
        except OSError:
            pass
    return None


def data_dir(home=None):
    return os.path.join(home or os.path.expanduser("~"), ".local", "share", "clipper-gamepad")


# ---------------------------------------------------------------- desktop shortcuts
def desktop_quote(arg):
    """Quote one Exec argument per the Desktop Entry spec."""
    if not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    return '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'


def desktop_entry(script):
    exe = " ".join(desktop_quote(a) for a in ("python3", script, "toggle", "--notify"))
    return ("[Desktop Entry]\nType=Application\nName=Clipper gamepad mode\n"
            "Comment=Toggle the Corsair keyboard between keyboard and analog gamepad mode\n"
            f"Exec={exe}\nIcon=input-gaming\nTerminal=false\nCategories=Utility;Game;\n")


def shortcut_paths(home):
    paths = [os.path.join(home, ".local", "share", "applications", DESKTOP_NAME)]
    if os.path.isdir(os.path.join(home, "Desktop")):
        paths.append(os.path.join(home, "Desktop", DESKTOP_NAME))
    return paths


def install_shortcuts(script, home=None):
    """Write a desktop entry that runs `<script> toggle --notify`; -> the paths written."""
    text = desktop_entry(script)
    paths = shortcut_paths(home or os.path.expanduser("~"))
    for p in paths:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        pathlib.Path(p).write_text(text, encoding="utf-8")   # no .write( here: see test_osplat's guard
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
    return paths


def uninstall_shortcuts(home=None):
    """-> the paths removed."""
    home = home or os.path.expanduser("~")
    gone = []
    for p in (os.path.join(home, ".local", "share", "applications", DESKTOP_NAME),
              os.path.join(home, "Desktop", DESKTOP_NAME)):
        if os.path.exists(p):
            os.remove(p)
            gone.append(p)
    return gone


def notify(msg):
    exe = shutil.which("notify-send")
    if exe:
        subprocess.run([exe, "-a", "Clipper gamepad", "-i", "input-gaming", "Clipper gamepad", msg],
                       check=False, timeout=10)
