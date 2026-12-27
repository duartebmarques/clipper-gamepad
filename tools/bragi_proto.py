"""Bragi v1.5 framing, whitelisted sender and file helpers for the Corsair HE keyboard (stdlib only).
Every packet goes through Kb.tx -> check_packet, which rejects anything outside the whitelist."""
import os, time
import osplat

OWN = range(28100, 28150)                  # layout files: with POOL the only files this tool may create, write or delete
POOL = range(31000, 31128)                 # keyboard-key remap files shared by profiles, and typing maps
PROFILE_REGION = range(28000, 28100)       # profile/keymap files a session may additionally be allowed to write
SET_OK = {(3, 1), (3, 2), (0x011a, 0), (0x011a, 1), (0x011a, 9),
          (0x00fa, 0), (0x00fa, 1), (0x00ec, 0), (0x00ec, 1)}      # Game Mode's actuation and rapid-trigger override
C_SET, C_GET, C_UNBIND, C_WBEGIN, C_WCHUNK, C_READ, C_DESC = 0x01, 0x02, 0x05, 0x06, 0x07, 0x08, 0x09
C_CREATE, C_DELETE, C_OPEN, C_PING, C_SESSION = 0x0B, 0x0C, 0x0D, 0x12, 0x1B
READ_CMDS = {C_GET, 0x03, C_UNBIND, C_READ, C_DESC, C_OPEN, C_PING, C_SESSION}


class Rejected(Exception):
    pass


class Unreadable(RuntimeError):
    """The keyboard gave no clean answer about a file (no reply, an error, a read that stopped): its
    content and even whether it exists are unknown, never "absent" or "empty"."""


def packet(sid, cmd, data=()):
    """64-byte Bragi payload (the transport adds the report id)."""
    pkt = bytes([0, 1, sid, cmd]) + bytes(data)
    if len(pkt) > 64:
        raise ValueError("packet too long")
    return pkt + bytes(64 - len(pkt))


def owned(fid):
    """A file this tool may create, write and delete: in OWN or POOL."""
    return fid in OWN or fid in POOL


def check_packet(cmd, data, open_fid=None, writable=frozenset()):
    """Raise Rejected unless (cmd, data) is whitelisted. open_fid = file currently open for writing;
    writable = extra (profile-region) files this session was explicitly allowed to write."""
    data = bytes(data)
    if cmd == C_SET:
        if len(data) < 6 or (data[0] | data[1] << 8, data[2]) not in SET_OK or any(data[3:6]):
            raise Rejected(f"SET not allowed: {data[:6].hex()}")
    elif cmd in (C_WBEGIN, C_WCHUNK):
        if not (owned(open_fid) or (open_fid in writable and open_fid in PROFILE_REGION)):
            raise Rejected(f"write to file {open_fid} not allowed")
    elif cmd in (C_CREATE, C_DELETE):
        if len(data) < 2 or not owned(int.from_bytes(data[:2], "little")):
            raise Rejected(f"cmd {cmd:#x} only for files {OWN.start}-{OWN.stop - 1} and {POOL.start}-{POOL.stop - 1}")
    elif cmd not in READ_CMDS:
        raise Rejected(f"command {cmd:#x} not allowed")


# Packets of this process that change the keyboard, over all sessions, counted in Kb.tx before they are sent (one whose
# reply or connection is lost may have landed); a run compares them before and after (gamepad.tells_writes).
# files: create, delete, write; props: SET (operating mode, gamepad mode, Game Mode's settings).
WRITES = {"files": 0, "props": 0}


class Kb:
    TIMEOUT = 0.6               # seconds to wait for the reply to one packet
    LISTEN = 0.3                # seconds listen() waits for other programs' packets before the first write

    def __init__(self, transport=None):
        """transport: an object with write(64 B payload), read(timeout) -> 64 B | None, close();
        default: the platform's vendor interface (osplat.open_vendor). Only tx writes to it."""
        self._t = transport if transport is not None else osplat.open_vendor()
        self.sid = 0
        self.open_fid = None
        self.writable = set()
        self.foreign = 0            # packets of another program's session seen on the command channel
        self.sent = 0               # packets sent (the cost of a run: about 0.7-0.9 ms each on the keyboard)
        self.cache = None           # {fid: bytes or None (does not exist)} of one run; None: no cache
        self.known = {}             # {fid: exists} learnt in one run (with the cache only)

    def use_cache(self, cache=None, known=None):
        """Remember what reads and existence probes answered, for one run in which no other program writes (the
        commands check that before their first write); this session's writes and deletes update it, a readback
        (verify) always asks the keyboard. -> the cache, to carry over into the next session of the same run."""
        self.cache = {} if cache is None else cache
        self.known = {} if known is None else known
        return self.cache, self.known

    def forget(self, fid):
        if self.cache is not None:
            self.cache.pop(fid, None)
            self.known.pop(fid, None)

    def allow_write(self, fid):
        """Allow writing one existing profile-region file (a profile or its key-mapping file)."""
        if fid not in PROFILE_REGION:
            raise Rejected(f"file {fid} is outside {PROFILE_REGION.start}-{PROFILE_REGION.stop - 1}")
        self.writable.add(fid)

    def close(self):
        self._t.close()

    def seen(self, r):
        """Count a packet that is not for us: a reply in another session (its id is neither 0 nor ours).
        On hidraw every program that has the interface open gets every reply, so this shows another
        program talking to the keyboard (Web Hub in a browser polls with its own session, observed 2026-12-12)."""
        if r is not None and len(r) > 3 and r[2] not in (0, self.sid):
            self.foreign += 1

    def drain(self):
        while True:
            r = self._t.read(0)
            if r is None:
                return
            self.seen(r)

    def listen(self, seconds=None):
        """Only read, for `seconds` (default LISTEN) -> the number of other sessions' packets seen so far."""
        t, s = time.time(), self.LISTEN if seconds is None else seconds
        self.drain()
        while time.time() - t < s:
            self.seen(self._t.read(0.02))
        return self.foreign

    def tx(self, cmd, data=(), timeout=None):
        check_packet(cmd, data, self.open_fid, self.writable)
        timeout = self.TIMEOUT if timeout is None else timeout
        self.sent += 1
        self.drain()
        if cmd in (C_CREATE, C_DELETE, C_WBEGIN, C_WCHUNK):
            WRITES["files"] += 1
        elif cmd == C_SET:
            WRITES["props"] += 1
        self._t.write(packet(self.sid, cmd, data))
        t, late = time.time(), False
        while not late:
            late = time.time() - t >= timeout       # then one last read: this program may have been held up itself
            r = self._t.read(0.02)                  # while the reply was already waiting
            if r is not None and r[3] == cmd and (r[2] == self.sid or cmd == C_SESSION):
                return r
            self.seen(r)
        return None

    def start(self):
        rnd = os.urandom(4)
        r = self.tx(C_SESSION, [1, *rnd, 0])
        if not (r and r[4] == 0 and r[5:9] == rnd):
            self.foreign += 1 if r else 0       # an answer, but to another program's session start
            raise RuntimeError(f"session start failed: {r}")
        self.sid = r[9]
        return self.sid

    def stop(self):
        self.tx(C_SESSION, [2, 0, 0, 0, 0, self.sid])
        self.sid = 0

    def ok(self, r, what):
        if not r or r[1] or r[4]:
            raise RuntimeError(f"{what} failed: {r[:8].hex(' ') if r else 'timeout'}")
        return r

    def get(self, prop):
        r = self.tx(C_GET, [prop & 0xFF, prop >> 8])
        return r[5:9] if r and not r[1] and not r[4] else None

    def answers(self, prop):
        """True when the keyboard answers a GET of prop, also when it answers that it has none."""
        r = self.tx(C_GET, [prop & 0xFF, prop >> 8])
        return bool(r and not r[1])

    def setprop(self, p, v):
        return self.ok(self.tx(C_SET, [p & 0xFF, p >> 8, v, 0, 0, 0]), f"SET {p:#x}={v}")

    def read_strict(self, fid):
        """-> the file's bytes, or None when the keyboard answers that it does not exist (a clean answer:
        error byte 0, a status); Unreadable when there is no clean answer (no reply, a session error, a
        size or read that fails). With the cache (use_cache) a clean answer is asked once."""
        if self.cache is not None and fid in self.cache:
            return self.cache[fid]
        out = self._read_strict(fid)
        if self.cache is not None:
            self.cache[fid] = out
            self.known[fid] = out is not None
        return out

    def _read_strict(self, fid):
        r = self.tx(C_OPEN, [0, fid & 0xFF, fid >> 8])
        if not r or r[1]:
            self.tx(C_UNBIND, [1, 0])
            raise Unreadable(f"cannot read file {fid}: the keyboard did not answer")
        if r[4]:
            return None
        try:
            d = self.tx(C_DESC, [0])
            if not d or d[1] or d[4]:
                raise Unreadable(f"cannot read file {fid}: the keyboard did not give its size")
            n = int.from_bytes(d[7:11], "little")
            out = b""
            while len(out) < n:
                r = self.tx(C_READ, [0])
                if not r or r[1] or r[4]:
                    raise Unreadable(f"cannot read file {fid}: the read stopped at {len(out)} of {n} bytes")
                out += r[5:64]
            return out[:n]
        finally:
            self.tx(C_UNBIND, [1, 0])

    def read_file(self, fid):
        """-> bytes, or None when the file does not exist or cannot be read (read_strict tells them apart)."""
        try:
            return self.read_strict(fid)
        except Unreadable:
            return None

    def file_exists(self, fid):
        """-> True or False from a clean answer; Unreadable when there is none (never a guess)."""
        if self.cache is not None and fid in self.known:
            return self.known[fid]
        r = self.tx(C_OPEN, [0, fid & 0xFF, fid >> 8])
        self.tx(C_UNBIND, [1, 0])
        if not r or r[1]:
            raise Unreadable(f"cannot tell whether file {fid} exists: the keyboard did not answer")
        if self.cache is not None:
            self.known[fid] = not r[4]
        return not r[4]

    def write_file(self, fid, data):
        """Write a whole file; after a failure the whole write is sent once more (the keyboard declared
        the length in the begin packet, so a second begin starts the file again); RuntimeError if that
        fails too. A file is created only after a clean "does not exist" answer."""
        if not (owned(fid) or (fid in self.writable and fid in PROFILE_REGION)):
            raise Rejected(f"write to file {fid} not allowed")
        self.forget(fid)                        # whatever happens, the keyboard is asked next time
        try:
            self._write_once(fid, data)
        except RuntimeError as first:
            try:
                self._write_once(fid, data)
            except RuntimeError as second:
                raise RuntimeError(f"{first}; sent again: {second}") from second

    def _write_once(self, fid, data):
        self.tx(C_UNBIND, [1, 0])               # close whatever an interrupted write left open
        r = self.tx(C_OPEN, [0, fid & 0xFF, fid >> 8])
        if not r or r[1]:
            self.tx(C_UNBIND, [1, 0])
            raise RuntimeError(f"open {fid} failed: {r[:8].hex(' ') if r else 'timeout'}")
        if r[4]:
            self.tx(C_UNBIND, [1, 0])
            if not owned(fid):
                raise RuntimeError(f"file {fid} missing, refusing to create")
            self.ok(self.tx(C_CREATE, [fid & 0xFF, fid >> 8]), f"create {fid}")
            self.ok(self.tx(C_OPEN, [0, fid & 0xFF, fid >> 8]), f"open {fid}")
        self.open_fid = fid
        try:
            n = len(data)
            self.ok(self.tx(C_WBEGIN, [0, *n.to_bytes(4, "little"), *data[:55]]), f"begin {fid}")
            i = 55
            while i < n:
                self.ok(self.tx(C_WCHUNK, [0, *data[i:i + 59]]), f"chunk {fid}@{i}")
                i += 59
        finally:
            self.open_fid = None
            self.tx(C_UNBIND, [1, 0])

    def delete_file(self, fid):
        self.forget(fid)
        return self.ok(self.tx(C_DELETE, [fid & 0xFF, fid >> 8]), f"delete {fid}")

    def verify(self, fid, want):
        """Read the file back from the keyboard (never from the cache)."""
        self.forget(fid)
        return self.read_file(fid) == want


# ---- byte layouts (docs/protocol.md) ----
AMAP_V3 = b"\x75\x00\x00\x00"
OPT_PRESS_RELEASE = 0x41                     # trigger on press, stop on release (observed working)
PROFILE_FIELDS = (6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28)   # LE16 file ids in a profile file
AMAP_OFS, LIGHTING_OFS, KEYMAP_OFS, ACTUATION_OFS = 6, 12, 14, 24


R_KEYBOARD, R_GAMEPAD = 1, 5                  # remap types: KEYBOARD_KEYS, GAMEPAD_BUTTON


def remap_file(rtype, value):
    """Remap file for one target. Type 5 (GAMEPAD_BUTTON): the gamepad control code as LE16.
    Type 1 (KEYBOARD_KEYS): a count and that many HID usage ids: one (observed: a user's remap file = `... 01 52`, Up), or
    for a tuple of two, a modifier and a key pressed together, `... 02 e0 1f` = left Ctrl + 2 (from the format as Web
    Hub's code has it; a count of 2 was not yet seen on the keyboard)."""
    head = bytes([0x6e, 0x07, rtype, 0, 0, 0, 0, 0])
    if rtype == R_GAMEPAD and isinstance(value, int) and 0 <= value <= 0xFFFF:
        return head + value.to_bytes(2, "little")
    codes = value if isinstance(value, tuple) else (value,)
    if rtype == R_KEYBOARD and len(codes) == (2 if isinstance(value, tuple) else 1) and all(0 <= c <= 0xFF for c in codes):
        return head + bytes([len(codes), *codes])
    raise ValueError(f"no remap file for type {rtype} value {value}")


def lighting_effects(b):
    """Effect file ids of a lighting list file: `69 6c`, count LE16, then per layer [flags, 0, effect file id LE16]
    (the research notes); [] for bytes of another form."""
    if b is None or b[:2] != b"\x69\x6c":
        return []
    n = int.from_bytes(b[2:4], "little")
    return [f for f in (field(b, 6 + 4 * i) for i in range(min(n, len(b) // 4))) if f]


def remap_target(d):
    """(remap type, value) of a file as remap_file writes it, or None for any other bytes."""
    if d is None or len(d) < 10 or d[:2] != b"\x6e\x07":
        return None
    if d[2] == R_GAMEPAD and len(d) == 10:
        return R_GAMEPAD, int.from_bytes(d[8:10], "little")
    if d[2] == R_KEYBOARD and d[8] in (1, 2) and len(d) == 9 + d[8]:
        return R_KEYBOARD, d[9] if d[8] == 1 else tuple(d[9:])
    return None


def assignment_map(pairs, keep=()):
    """v3 assignment map: the entries `keep` [(key, [(flag, fid, options, delay)])] verbatim, then one
    action per (key index, remap file id) in pairs with flag 0, options 0x41, delay 0."""
    amap = bytearray(AMAP_V3)
    entries = list(keep) + [(key, [(0, fid, OPT_PRESS_RELEASE, 0)]) for key, fid in pairs]
    for key, acts in entries:
        amap += bytes([key, len(acts)])
        for flag, fid, opts, delay in acts:
            amap += flag.to_bytes(2, "little") + fid.to_bytes(2, "little") + opts.to_bytes(4, "little") + delay.to_bytes(2, "little")
    return bytes(amap)


def parse_assignment_map(b):
    """v3 assignment map -> [(key, [(flag, file id, options, delay)])]; ValueError if not v3 or truncated."""
    if b[:4] != AMAP_V3:
        raise ValueError(f"not a v3 assignment map (header {b[:4].hex()})")
    out, i = [], 4
    while i < len(b):
        if i + 2 > len(b):
            raise ValueError("truncated assignment map")
        key, n = b[i], b[i + 1]
        i += 2
        acts = []
        for _ in range(n):
            if i + 10 > len(b):
                raise ValueError("truncated assignment map")
            acts.append((int.from_bytes(b[i:i + 2], "little"), int.from_bytes(b[i + 2:i + 4], "little"),
                         int.from_bytes(b[i + 4:i + 8], "little"), int.from_bytes(b[i + 8:i + 10], "little")))
            i += 10
        out.append((key, acts))
    return out


def keymap_file(orig, keys, released=(), fn_keys=(), fn_released=()):
    """Key-mapping file from the profile's current one: bit0 (KEY_FUNCTION_ENABLED) cleared for each
    assigned key, set again for each key in `released`, bit1 (the Fn function) cleared for each key in
    `fn_keys` (an FN-flag assignment, as Web Hub's v3 writer does) and set again for each key in
    `fn_released`; every other byte stays as it is.
    (Web Hub's v3 writer also rewrites every non-zero byte to 0x3f; this tool does not, so the
    profile's other keys and their Fn/modifier flags are left exactly as the user had them.)"""
    km = bytearray(orig)
    for key in list(keys) + list(released) + list(fn_keys) + list(fn_released):
        if 2 + key >= len(km) or km[2 + key] == 0:
            raise ValueError(f"key index {key} is not a key of this keyboard")
    for key in released:
        km[2 + key] |= 1
    for key in fn_released:
        km[2 + key] |= 2
    for key in keys:
        km[2 + key] &= ~1
    for key in fn_keys:
        km[2 + key] &= ~2
    return bytes(km)


def actuation_entries(b):
    """Primary actuation file: 3 header bytes (byte 2 = entry count), then per key
    [key index][flags][distance in 0.1 mm] -> {key index: offset of its distance byte};
    ValueError if the bytes do not have that form."""
    if len(b) < 3 or (len(b) - 3) % 3 or b[2] != (len(b) - 3) // 3:
        raise ValueError(f"not a primary actuation file ({len(b)} bytes, header {b[:3].hex()})")
    return {b[i]: i + 2 for i in range(3, len(b), 3)}


def actuation_file(orig, keys, distance):
    """The profile's actuation file with `distance` for each of `keys` that it lists; every other
    byte stays. -> (bytes, [keys the file does not list])."""
    pos = actuation_entries(orig)
    a = bytearray(orig)
    for key in keys:
        if key in pos:
            a[pos[key]] = distance
    return bytes(a), [key for key in keys if key not in pos]


def profile_file(orig, amap_fid, cookie=None):
    p = bytearray(orig)
    p[6:8] = amap_fid.to_bytes(2, "little")
    if cookie is not None:
        p[2:6] = int(cookie).to_bytes(4, "little")
    return bytes(p)


def parse_profiles_list(b):
    """File 15: [header LE16][count LE16][file id LE16 x count] -> list of profile file ids."""
    if len(b) < 4:
        raise ValueError("profiles list too short")
    n = int.from_bytes(b[2:4], "little")
    if len(b) < 4 + 2 * n:
        raise ValueError("profiles list truncated")
    return [int.from_bytes(b[4 + 2 * i:6 + 2 * i], "little") for i in range(n)]


def profile_refs(p):
    """All non-zero file ids a profile file references (fixed fields + the 4 after the name)."""
    offs = list(PROFILE_FIELDS)
    if len(p) >= 32:
        name_end = 33 + int.from_bytes(p[30:32], "little")
        offs += [name_end + 2 * i for i in range(4)]
    ids = [int.from_bytes(p[o:o + 2], "little") for o in offs if o + 2 <= len(p)]
    return [f for f in ids if f]


def field(p, ofs):
    return int.from_bytes(p[ofs:ofs + 2], "little") if len(p) >= ofs + 2 else 0
