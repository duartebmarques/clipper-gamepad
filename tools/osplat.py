"""Platform selector: the only place that checks the operating system. Shared code (bragi_proto,
gamepad) asks this module for the device transport and every other host call; one module per
system implements them (osplat_linux.py; another system gets its own osplat_<name>.py, nothing
shared changes). Interface: open_vendor, usb_pid, vendor_present, vendor_holders, pad_present, data_dir,
install_shortcuts, uninstall_shortcuts, notify, permission_hint; Unsupported on other systems."""
import sys


class Unsupported(RuntimeError):
    """This system has no platform module yet; the text is a whole sentence for the user."""


if sys.platform.startswith("linux"):
    from osplat_linux import *          # noqa: F401,F403
    from osplat_linux import __all__    # noqa: F401
else:
    __all__ = ["open_vendor", "usb_pid", "vendor_present", "vendor_holders", "pad_present", "data_dir",
               "install_shortcuts", "uninstall_shortcuts", "notify", "permission_hint"]
    permission_hint = ""

    def _unsupported(*_a, **_k):
        raise Unsupported(f"not supported on this system yet ({sys.platform}); Linux only for now")

    open_vendor = usb_pid = vendor_present = vendor_holders = pad_present = data_dir = _unsupported
    install_shortcuts = uninstall_shortcuts = notify = _unsupported
