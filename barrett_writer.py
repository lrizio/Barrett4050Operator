"""barrett_writer.py - build Barrett 4050 SET/GET frames (byte-exact with the official app).

Every frame builder here is tested against frames captured from the official Remote Control app
(see test_writer.py). Frame layout:  00 ff 80 <len> <group> 10 <param> <data...> fe
<len> = length of the UNESCAPED data; payload bytes FB/FE/FF are escaped (barrett_proto.escape).
Only single-byte lengths (<= 0xFF data bytes) are covered by captures so far.
"""
from barrett_proto import escape


def get_frame(group: int, param: int) -> bytes:
    """Read request (type 00, safe)."""
    return bytes([0x00, 0xFF, 0x00, 0x00, group, 0x10, param, 0xFE])


def set_frame(group: int, param: int, data: bytes = b"") -> bytes:
    if len(data) > 0xFF:
        raise ValueError("data longer than 255 bytes: length encoding not captured yet")
    return (bytes([0x00, 0xFF, 0x80, len(data)]) + escape(bytes([group])) + b"" + escape(bytes([param]))
            + escape(data) + bytes([0xFE]))


def u16(n: int) -> bytes:
    return n.to_bytes(2, "big")


def u32(n: int) -> bytes:
    return n.to_bytes(4, "big")


# ---- simple settings (see settings_map.json) -----------------------------------------------------
def set_setting(group: int, param: int, value: int) -> bytes:
    return set_frame(group, param, bytes([value]))


# ---- labels (group 04) ---------------------------------------------------------------------------
def label_write(index: int, text: str) -> bytes:
    t = text.encode("latin1")
    if len(t) > 40:
        raise ValueError("label max 40 chars")
    return set_frame(0x04, 0x04, bytes([index, len(t)]) + t)


def label_delete(index: int) -> bytes:
    return set_frame(0x04, 0x01, bytes([index]))


# ---- channels (group 1c) ------------------------------------------------------------------------
def channel_write(index: int, number: int, rx_hz: int, tx_hz: int, selcall: int = 0, power: int = 1,
                  mode: int = 0, label: int = 0xFF, antenna: int = 0, ale2g: int = 0,
                  tail_mid: bytes = b"\x00\x00") -> bytes:
    """20-byte record. selcall 0=None 1=INT; power 0=10W 1=30W 2=100W; mode 0=USB 1=LSB 3=CW;
    label 0xFF = none. tail = 2 unverified bytes, antenna(?), ale2g flag (last)."""
    rec = (u16(index) + u16(number) + u32(rx_hz) + u32(tx_hz) + bytes([selcall, power, mode, label])
           + tail_mid + bytes([antenna, ale2g]))
    assert len(rec) == 20
    return set_frame(0x1C, 0x00, rec)


def channel_delete(number: int) -> bytes:
    return set_frame(0x1C, 0x01, u16(number))


# ---- contacts (group 1e) ------------------------------------------------------------------------
def contact_write(index: int, first: str, surname: str, ident: int, favourite: bool = False,
                  id_type: int = 0, ale_index: int = 0xFF) -> bytes:
    f, s = first.encode("latin1"), surname.encode("latin1")
    data = (u16(index) + bytes([1 if favourite else 0, len(f)]) + f + bytes([len(s)]) + s + u32(ident)
            + bytes([id_type, ale_index]) + b"\xff\xff\x00\x00")
    return set_frame(0x1E, 0x00, data)


def contact_delete(index: int) -> bytes:
    return set_frame(0x1E, 0x03, u16(index))


# ---- scan tables (group 02) ----------------------------------------------------------------------
def scan_table_write(index: int, name: str, channels: list, antenna: int = 0) -> bytes:
    n = name.encode("latin1")
    data = bytes([index, len(n)]) + n + bytes([antenna, len(channels)]) + b"".join(u16(c) for c in channels)
    return set_frame(0x02, 0x0A, data)


def scan_table_delete(index: int) -> bytes:
    return set_frame(0x02, 0x0D, bytes([index]))


# =====================================================================================================
# Whole-table writes ("pack upload"). Captured 2026-12-02 from the official app's
# "Edit Current ALE 2G Pack -> complete transaction": the app sends
#     23/03 = 1            begin transaction
#     <table blocks>       channels, contacts, ALE tables, ALE-3G tables ...
#     <settings>           one 80 01 frame per ALE/3G setting
#     23/03 = 0            end transaction
# Block frames use type 0x80 with a 1-byte length when the data is <= 0xFF bytes, else type 0x84 with a
# 2-byte big-endian length:   00 ff 84 <len_hi> <len_lo> <group> 10 <param> <escaped data> fe
# ACK is c0 (the radio acknowledges each block before the next is sent).
# =====================================================================================================
def block_frame(group: int, param: int, data: bytes) -> bytes:
    if len(data) <= 0xFF:
        return set_frame(group, param, data)
    if len(data) > 0xFFFF:
        raise ValueError("block too large")
    return (bytes([0x00, 0xFF, 0x84]) + len(data).to_bytes(2, "big") + bytes([group, 0x10, param])
            + escape(data) + bytes([0xFE]))


def begin_transaction() -> bytes:
    return set_setting(0x23, 0x03, 1)


def end_transaction() -> bytes:
    return set_setting(0x23, 0x03, 0)


def _cs(s: str, n: int) -> bytes:
    b = s.encode("latin1")
    if len(b) >= n:
        raise ValueError(f"{s!r} too long for a {n}-byte field")
    return b + bytes(n - len(b))


def encode_channel_table(channels: list) -> bytes:
    """Channels block 1c/08. 19-byte records (no ALE flag - ALE membership is the 08/21 preset table)."""
    out = u16(len(channels))
    for c in channels:
        out += (u16(c["index"]) + u16(c["number"]) + u32(c["rx_hz"]) + u32(c["tx_hz"])
                + bytes([c["selcall_fmt"], c["power_idx"], c["mode"], c["label"]]) + b"\x00\x00\x00")
    return out


def encode_contacts(contacts: list) -> bytes:
    out = u16(len(contacts))
    for c in contacts:
        f, s = c["first"].encode("latin1"), c["surname"].encode("latin1")
        ale = 0xFF if c["ale_address_index"] is None else c["ale_address_index"]
        out += (u16(c["index"]) + bytes([1 if c["favourite"] else 0, len(f)]) + f + bytes([len(s)]) + s
                + u32(c["id"]) + bytes([c["id_type"], ale]) + bytes.fromhex(c["raw_tail"]))
    return out


def encode_ale_addresses(addrs: list) -> bytes:
    out = bytes([len(addrs)])
    for a in addrs:
        out += (bytes([a["index"]]) + _cs(a["alias"], 30) + _cs(a["address"], 15) + bytes([a["address_type"]])
                + u16(a["tune_ms"]) + u16(a["wait_ms"]) + bytes([a["preset_map"]]) + bytes.fromhex(a["network_map"]))
    return out


def encode_ale_presets(presets: list) -> bytes:
    """14-byte records: index, u16 channel_index, then 11 bytes (sounding, sounding addr idx, 2 unknown,
    u16 interval, 5 pad) kept as the decoded `raw` hex so a read-modify-write is lossless."""
    out = bytes([len(presets)])
    for p in presets:
        out += bytes([p["index"]]) + u16(p["channel_index"]) + bytes.fromhex(p["raw"])
    return out


def encode_ale_networks(nets: list) -> bytes:
    out = bytes([len(nets)])
    for n in nets:
        out += bytes([n["index"]]) + _cs(n["alias"], 30) + _cs(n["address"], 15) + bytes([n["slot_pad"], n["preset_map"]])
    return out


def encode_ale_preset_maps(maps: list) -> bytes:
    out = bytes([len(maps)])
    for m in maps:
        out += bytes([m["index"], 0]) + _cs(m["alias"], 30) + bytes.fromhex(m["map"])
    return out


def encode_messages(msgs: list) -> bytes:
    out = bytes([len(msgs)])
    for m in msgs:
        t = m["text"].encode("latin1")
        out += bytes([m["index"], len(t)]) + t
    return out


def encode_ale3g_addresses(addrs: list) -> bytes:
    out = u16(len(addrs))
    for a in addrs:
        out += (bytes([a["index"]]) + u32(a["address"]) + _cs(a["alias"], 26) + bytes.fromhex(a["raw_flags"])
                + bytes([a["tune_s"]]))
    return out


# ---- ALE settings (group 08; each is preceded by the context write 29/26 = 5) -----------------------------
def ale_context() -> bytes:
    return set_setting(0x29, 0x26, 5)


def set_ale_state(value: int) -> bytes:
    """0 = Disabled, 1 = ALE 2G (3G/3G+ values not captured). Param byte 0xFE is escaped by set_frame."""
    return set_frame(0x26, 0xFE, bytes([value]))


# ---- encoders for the READ (GET) table formats (used by the simulator and for round-trip tests) -------
def encode_labels(labels: list) -> bytes:
    out = bytes([len(labels)])
    for l in labels:
        t = l["text"].encode("latin1")
        out += bytes([l["index"], len(t)]) + t
    return out


def encode_scan_tables(tables: list) -> bytes:
    out = bytes([len(tables)])
    for t in tables:
        n = t["alias"].encode("latin1")
        out += bytes([t["index"], len(n)]) + n + bytes([t["antenna"], len(t["channels"])])
        out += b"".join(u16(c) for c in t["channels"])
    return out


def encode_channel_get_table(channels: list) -> bytes:
    """Read-format channel table: 20-byte records (the 4th tail byte is the ALE-2G flag)."""
    out = u16(len(channels))
    for c in channels:
        out += (u16(c["index"]) + u16(c["number"]) + u32(c["rx_hz"]) + u32(c["tx_hz"])
                + bytes([c["selcall_fmt"], c["power_idx"], c["mode"], c["label"]])
                + bytes.fromhex(c["raw_tail"][:6]) + bytes([1 if c.get("ale2g") else 0]))
    return out


def channel_select(number: int) -> bytes:
    """Select the current channel (receiver retune only). Captured: 00 ff 80 02 03 10 01 00 12 fe = channel 18."""
    return set_frame(0x03, 0x01, u16(number))


# =====================================================================================================
# OPERATING commands (live control). Every builder below is tested against bytes captured from the official app
# (tests/test_operating_frames.py). None of them transmits, except tune(), which starts an ATU tune cycle.
# =====================================================================================================
MODE_CODES = {"USB": 0, "LSB": 1, "CF": 2, "CW": 3, "AM": 4}      # captured 2026-12-02
CODE_MODES = {v: k for k, v in MODE_CODES.items()}


def nr_set(level: int) -> bytes:                # 0 Off, 1 Low, 2 Med, 3 High
    return set_frame(0x09, 0x05, bytes([level]))


def mute_toggle() -> bytes:
    return set_frame(0x09, 0x01, b"")


def mute_type_set(t: int) -> bytes:             # 1 Voice, 2 SSL, 3 Call
    return set_frame(0x09, 0x03, bytes([t]))


def mute_sensitivity_set(v: int) -> bytes:      # 0 Low, 1 Med, 2 High
    return set_frame(0x09, 0x02, bytes([v]))


def mute_ssl_level_set(v: int) -> bytes:        # 0 Low, 1 Med, 2 High
    return set_frame(0x09, 0x04, bytes([v]))


def noise_blanker_set(on: bool) -> bytes:
    return set_frame(0x09, 0x06, bytes([1 if on else 0]))


def rx_preamp_set(on: bool) -> bytes:
    return set_frame(0x03, 0x11, bytes([1 if on else 0]))


def broadcast_filter_set(on: bool) -> bytes:
    return set_frame(0x03, 0x12, bytes([1 if on else 0]))


def agc_hang_set(on: bool) -> bytes:
    return set_frame(0x03, 0x14, bytes([1 if on else 0]))


def tx_power_level_set(idx: int) -> bytes:      # 0 = 10 W, 1 = 30 W, 2 = 100 W (this radio)
    return set_frame(0x03, 0x0E, bytes([idx]))


def audio_bandwidth_set(idx: int) -> bytes:     # 0 = 300-2700, 1 = 3000, 2 = 3200, 3 = 3400 Hz
    return set_frame(0x03, 0x09, bytes([idx]))


def tx_timeout_set(idx: int) -> bytes:          # 0 = off, 1..3 = minutes
    return set_frame(0x0F, 0x03, bytes([idx]))


def tx_over_beep_set(on: bool) -> bytes:
    return set_frame(0x0F, 0x04, bytes([1 if on else 0]))


def encoding_toggle() -> bytes:
    return set_frame(0x03, 0x30, b"")


def mode_set(mode: int) -> bytes:               # temporary mode of the current channel
    return set_frame(0x1C, 0x05, bytes([0x05, mode]))


def frequency_set(hz: int) -> bytes:            # Free Scroll
    return set_frame(0x1C, 0x05, b"" + u32(hz))


def scan_set(on: bool) -> bytes:
    return set_frame(0x02, 0x00, bytes([1 if on else 2]))


def scan_dwell_set(idx: int) -> bytes:          # seconds - 1
    return set_frame(0x02, 0x01, bytes([idx]))


def scan_rate_set(idx: int) -> bytes:           # index into 300/500/700/1000/1500/2000/5000 ms
    return set_frame(0x02, 0x02, bytes([idx]))


def scan_resume_set(idx: int) -> bytes:         # 0 Off, 1, 2, 3, 5, 10, 15, 20, 30 min
    return set_frame(0x02, 0x03, bytes([idx]))


def scan_table_select(idx: int) -> bytes:       # scan-table index; 0xFF = unassigned
    return set_frame(0x02, 0x04, bytes([idx]))


def tune_start() -> bytes:
    """STARTS A REAL ATU TUNE CYCLE: the transmitter radiates at the channel's power for several seconds."""
    return set_frame(0x0F, 0x01, b"")


def hardware_monitor_on() -> bytes:
    """Official app sends 00 ff 80 01 0c 10 04 01 fe right after connecting; the radio then reports supply voltage,
    current and temperature (and again whenever they change)."""
    return set_frame(0x0C, 0x04, b"")


# ---- I/O & system settings (single-byte SETs; addresses identical to the GETs) ------------------------
def byte_set(group: int, param: int, value: int) -> bytes:
    return set_frame(group, param, bytes([value]))


def ptt_press() -> bytes:
    """KEYS THE TRANSMITTER (captured 2026-12-02). Release is the text message <ptt_released> on the ping port."""
    return set_frame(0x0F, 0x00, b"\x01")


PTT_RELEASE_MSG = b"<ptt_released>"


# ---- calls (captured 2026-12-02; EVERY call transmits). SET 05/<type> data: 00 <u32 id> <n> <n text bytes> 00 00 00 00
CALL_TYPES = {"Selcall": 0x00, "Beacon": 0x04, "Telcall": 0x05, "Hang-up": 0x06, "Pagecall": 0x07,
              "Status call": 0x08, "GPS request": 0x0E}


def call_frame(kind: str, call_id: int, text: bytes = b"") -> bytes:
    """TRANSMITS. Telcall text = digit VALUES 0-9 (not ASCII); Pagecall text = ASCII (max 32)."""
    if not 1 <= call_id <= 999999:
        raise ValueError("selcall ID must be 1-999999")
    if len(text) > 32:
        raise ValueError("text too long")
    return set_frame(0x05, CALL_TYPES[kind], b"\x00" + call_id.to_bytes(4, "big") + bytes([len(text)]) + text + b"\x00" * 4)
