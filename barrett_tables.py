"""barrett_tables.py - decoders for the Barrett 4050 table-style GET replies.

Each decoder takes the *unescaped* reply payload (see barrett_proto.get_replies) and returns plain
Python objects. Field meanings were verified against .sdrpack XML (see verify_tables.py); fields not
verified are returned as raw hex in a `raw` entry rather than guessed.

Read addresses (group/param):
  04/02 labels            02/0b ALE preset-map "scan tables"   1c/08 channels
  08/20 ALE-2G addresses  08/21 ALE-2G channel presets         08/22 ALE-2G networks
  08/24 ALE-2G messages   08/25 ALE-2G preset maps             29/07 ALE-3G addresses
  1e/02 contacts
"""
from __future__ import annotations


def _cstr(b: bytes) -> str:
    return b.split(b"\0")[0].decode("latin1")


def u16(b, i=0):
    return (b[i] << 8) | b[i + 1]


def u32(b, i=0):
    return int.from_bytes(b[i:i + 4], "big")


# --- labels (04/02): count, then [index][len][text] ------------------------------------------------
def decode_labels(b: bytes):
    out, i = [], 1
    for _ in range(b[0]):
        idx, n = b[i], b[i + 1]
        out.append({"index": idx, "text": b[i + 2:i + 2 + n].decode("latin1")})
        i += 2 + n
    return out


# --- scan tables / ALE preset-map names (02/0b): count, then [index][len][name][antenna][n][n x u16 ch]
def decode_scan_tables(b: bytes):
    out, i = [], 1
    for _ in range(b[0]):
        idx, n = b[i], b[i + 1]
        name = b[i + 2:i + 2 + n].decode("latin1")
        i += 2 + n
        ant, cnt = b[i], b[i + 1]
        chs = [u16(b, i + 2 + 2 * k) for k in range(cnt)]
        i += 2 + 2 * cnt
        out.append({"index": idx, "alias": name, "antenna": ant, "channels": chs})
    return out


# --- channels (1c/08): u16 count, then 20-byte records ---------------------------------------------
MODES = {0: "USB", 1: "LSB", 2: "AM?", 3: "CW"}   # 0,1,3 verified; 2 unverified
POWER = {0: "10W", 1: "30W", 2: "100W"}           # channel power byte [13]; same order as the global list


def decode_channels(b: bytes):
    n = u16(b, 0)
    out = []
    for k in range(n):
        r = b[2 + 20 * k:22 + 20 * k]
        out.append({
            "index": u16(r, 0), "number": u16(r, 2),
            "rx_hz": u32(r, 4), "tx_hz": u32(r, 8),
            "selcall_fmt": r[12],    # confirmed 2026-12-02 by channel edit: 0 None, 1 INT (CCIR/OEM higher)
            "power_idx": r[13],      # confirmed: 0=10W, 1=30W, 2=100W (this radio)
            "mode": r[14], "label": r[15],
            "raw_tail": r[16:20].hex(),  # [19] looks like ALE-2G flag (0 on ch12/15), rest unverified
            "ale2g": bool(r[19]),
        })
    return out


# --- ALE 2G addresses (08/20): count, then 72-byte records ------------------------------------------
def decode_ale_addresses(b: bytes):
    out = []
    for k in range(b[0]):
        r = b[1 + 72 * k:1 + 72 * (k + 1)]
        out.append({
            "index": r[0], "alias": _cstr(r[1:31]), "address": _cstr(r[31:46]),
            "address_type": r[46], "tune_ms": u16(r, 47), "wait_ms": u16(r, 49),
            "preset_map": r[51], "network_map": r[52:72].hex(),
        })
    return out


# --- ALE 2G channel presets (08/21): count, then 14-byte records ------------------------------------
def decode_ale_presets(b: bytes):
    out = []
    for k in range(b[0]):
        r = b[1 + 14 * k:1 + 14 * (k + 1)]
        out.append({"index": r[0], "channel_index": u16(r, 1), "sounding": bool(r[3]),
                    "sounding_address_index": r[4], "interval_s": u16(r, 7), "raw": r[3:].hex()})
    return out


# --- ALE 2G networks (08/22): count, then 48-byte records -------------------------------------------
def decode_ale_networks(b: bytes):
    out = []
    for k in range(b[0]):
        r = b[1 + 48 * k:1 + 48 * (k + 1)]
        out.append({"index": r[0], "alias": _cstr(r[1:31]), "address": _cstr(r[31:46]),
                    "slot_pad": r[46], "preset_map": r[47]})
    return out


# --- ALE 2G preset maps (08/25): count, then 45-byte records ----------------------------------------
def decode_ale_preset_maps(b: bytes):
    out = []
    for k in range(b[0]):
        r = b[1 + 45 * k:1 + 45 * (k + 1)]
        out.append({"index": r[0], "alias": _cstr(r[2:32]), "map": r[32:45].hex()})  # r[1] is a zero pad
    return out


# --- ALE preset messages (08/24): count, then [index][len][text] ------------------------------------
def decode_messages(b: bytes):
    out, i = [], 1
    for _ in range(b[0]):
        idx, n = b[i], b[i + 1]
        out.append({"index": idx, "text": b[i + 2:i + 2 + n].decode("latin1")})
        i += 2 + n
    return out


# --- ALE 3G addresses (29/07): u16 count, then 36-byte records --------------------------------------
def decode_ale3g_addresses(b: bytes):
    n = u16(b, 0)
    out = []
    for k in range(n):
        r = b[2 + 36 * k:2 + 36 * (k + 1)]
        out.append({"index": r[0], "address": u32(r, 1), "alias": _cstr(r[5:31]),
                    "tune_s": r[35], "raw_flags": r[31:35].hex()})
    return out


# --- contacts (1e/02): u16 count, then records:
#   u16 index, favourite, len+first, len+surname, u32 id, id_type_byte, ale_index (0xFF = none), 4 bytes ff ff 00 00
def decode_contacts(b: bytes):
    n = u16(b, 0)
    i, out = 2, []
    for _ in range(n):
        idx = u16(b, i)
        fav = b[i + 2]
        l1 = b[i + 3]
        first = b[i + 4:i + 4 + l1].decode("latin1")
        j = i + 4 + l1
        l2 = b[j]
        sur = b[j + 1:j + 1 + l2].decode("latin1")
        j += 1 + l2
        ident = u32(b, j)
        out.append({"index": idx, "favourite": bool(fav), "first": first, "surname": sur, "id": ident,
                    "id_type": b[j + 4], "ale_address_index": None if b[j + 5] == 0xFF else b[j + 5],
                    "raw_tail": b[j + 6:j + 10].hex()})
        i = j + 10
    return out


def decode_all(replies: dict):
    """replies: barrett_proto.get_replies() result. Returns every table decoded."""
    G = lambda g, p: replies[(g, p)][0][1] if (g, p) in replies else None
    spec = {
        "labels": ((0x04, 0x02), decode_labels),
        "scan_tables": ((0x02, 0x0B), decode_scan_tables),
        "channels": ((0x1C, 0x08), decode_channels),
        "ale2g_addresses": ((0x08, 0x20), decode_ale_addresses),
        "ale2g_presets": ((0x08, 0x21), decode_ale_presets),
        "ale2g_networks": ((0x08, 0x22), decode_ale_networks),
        "ale2g_messages": ((0x08, 0x24), decode_messages),
        "ale2g_preset_maps": ((0x08, 0x25), decode_ale_preset_maps),
        "ale3g_addresses": ((0x29, 0x07), decode_ale3g_addresses),
        "contacts": ((0x1E, 0x02), decode_contacts),
    }
    return {k: (fn(G(*addr)) if G(*addr) is not None else None) for k, (addr, fn) in spec.items()}
