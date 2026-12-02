"""barrett_proto.py - frame helpers + offline loader for Barrett 4050 relay captures.

Frames: 00 ff <type> ... fe.  GET request type 00; replies 40 (short) / 44 (long, 2-byte length).
"""
import re

SMETER_PREFIXES = (bytes.fromhex("00ff60030c0c05"), bytes.fromhex("00ff600f0c0c05"))


def split_frames(buf: bytes):
    """Split a byte stream into 00 ff <type> ... fe frames. Payload bytes FB/FE/FF are escaped
    (see unescape), so a raw 0xFE only ever appears as the frame terminator."""
    out, i, n = [], 0, len(buf)
    while i < n - 3:
        if buf[i + 1] != 0xFF:
            i += 1
            continue
        j = buf.find(bytes([0xFE]), i + 3)
        if j < 0:
            break
        out.append(bytes(buf[i:j + 1]))
        i = j + 1
    return out


def load_log(path, until=None):
    """Return list of (t, direction, frame) from a relay_capture.log."""
    res = []
    streams = {"C2R": bytearray(), "R2C": bytearray()}
    for ln in open(path):
        p = ln.split(" ", 3)
        if len(p) < 4 or p[1] != "55556" or p[2] not in streams:
            continue
        t = float(p[0])
        if until is not None and t > until:
            break
        buf = streams[p[2]]
        buf += bytes.fromhex(p[3].strip())
        fr = split_frames(bytes(buf))
        consumed = sum(len(f) for f in fr)
        del buf[:consumed]
        for f in fr:
            res.append((t, p[2], f))
    return res


ESC = {0x1B: 0xFB, 0x1E: 0xFE, 0x1F: 0xFF}


def unescape(data: bytes) -> bytes:
    """Payload escaping: FB 1B -> FB, FB 1E -> FE, FB 1F -> FF (frame bytes FF/FE are reserved)."""
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == 0xFB and i + 1 < len(data) and data[i + 1] in ESC:
            out.append(ESC[data[i + 1]])
            i += 2
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def escape(data: bytes) -> bytes:
    out = bytearray()
    for x in data:
        if x in (0xFB, 0xFE, 0xFF):
            out += bytes([0xFB, {0xFB: 0x1B, 0xFE: 0x1E, 0xFF: 0x1F}[x]])
        else:
            out.append(x)
    return bytes(out)


def get_replies(frames):
    """Map (group, param[, subindex]) -> payload bytes from 0x40/0x44 replies."""
    d = {}
    for t, dr, f in frames:
        if dr != "R2C" or f[2] not in (0x40, 0x44):
            continue
        if f[2] == 0x40:
            g, p, data = f[5], f[6], f[7:-1]
        else:
            g, p, data = f[6], f[7], f[8:-1]
        d.setdefault((g, p), []).append((t, unescape(data)))
    return d
