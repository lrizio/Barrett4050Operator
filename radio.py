"""radio.py - live state and controls of a Barrett 4050 (Qt-free; the GUI subscribes to `on_change`).

State is read once on connect (GETs), then kept current from the radio's own pushes, so changes made on the
front panel or by another program show up too. Every control method sends one proven frame and waits for the ACK;
the displayed value changes when the radio confirms it with a push (or on the follow-up read).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, fields
from typing import Callable, Dict, List, Optional

import barrett_tables as t
import barrett_writer as w
from barrett_link import LinkError, RadioLink

# option lists (index = the value the radio uses)
NR_LEVELS = ["Off", "Low", "Med", "High"]
MUTE_TYPES = {1: "Voice", 2: "SSL", 3: "Call"}
LEVELS3 = ["Low", "Med", "High"]
TX_POWERS = ["10 W", "30 W", "100 W"]                  # this radio's list (Australian variant)
AUDIO_BW = ["300-2700 Hz", "300-3000 Hz", "300-3200 Hz", "300-3400 Hz"]
TX_TIMEOUTS = ["Off", "1 min", "2 min", "3 min"]
SCAN_RATES_MS = [300, 500, 700, 1000, 1500, 2000, 5000]
SCAN_DWELL_S = list(range(1, 11))                      # stored as seconds - 1
SCAN_RESUME = ["Off", "1 min", "2 min", "3 min", "5 min", "10 min", "15 min", "20 min", "30 min"]
ANT1_TYPES = {1: "910 Mobile Antenna", 2: "911 Auto Tuner", 3: "2019/4045/4047/4049 Auto Tuner", 4: "2018 Loop Antenna",
              5: "4075 Linear", 6: "4075 Linear with ATU", 7: "4011/4015 Auto Tuner", 8: "4017 Auto Tuner", 9: "OEM Tuner"}
ANT2_TYPES = {9: "OEM Tuner", 10: "Disabled", 14: "411 Auto Tuner"}      # values captured from the official app
LINE_AUDIO = ["Unmuted", "Follows Mute"]
ALARM_MODES = ["Latched", "Pulsed"]
DV_BAUDS = {2: "1200", 3: "2400"}
TEMP_UNITS = ["Celsius", "Fahrenheit"]
MODES = list(w.MODE_CODES)                              # USB LSB CF CW AM

HAM_BANDS_KHZ = [(1800, 2000), (3500, 3900), (7000, 7300), (10100, 10150), (14000, 14350),
                 (18068, 18168), (21000, 21450), (24890, 24990), (28000, 29700)]


# One calling frequency per amateur band: (label, kHz, mode). Edit here to change them.
CALLING_FREQS = [("160 m", 1840, "LSB"), ("80 m", 3600, "LSB"), ("40 m", 7090, "LSB"), ("30 m", 10106, "CW"),
                 ("20 m", 14200, "USB"), ("17 m", 18130, "USB"), ("15 m", 21200, "USB"), ("12 m", 24950, "USB"),
                 ("10 m", 28400, "USB")]


def s_units(dbm: float) -> str:
    """Official-app style S reading: S9 = -73 dBm, 6 dB per S-unit; above S9 shown as S9+dB."""
    s = 9 + (dbm + 73) / 6.0
    return f"S{max(0, round(s))}"


def s_text(dbm: float) -> str:
    return f"{s_units(dbm)}  ({dbm:.0f} dBm)"


@dataclass
class RadioState:
    serial: str = ""
    firmware: str = ""
    channel: Optional[int] = None
    mode: Optional[int] = None
    freq_hz: Optional[int] = None
    mute: Optional[bool] = None
    mute_type: Optional[int] = None
    mute_sens: Optional[int] = None
    ssl_level: Optional[int] = None
    nr: Optional[int] = None
    nb: Optional[bool] = None
    preamp: Optional[bool] = None
    agc_hang: Optional[bool] = None
    bcf: Optional[bool] = None
    bw: Optional[int] = None
    encoding: Optional[bool] = None
    tx_power: Optional[int] = None
    tx_timeout: Optional[int] = None
    over_beep: Optional[bool] = None
    scanning: Optional[bool] = None
    scan_rate: Optional[int] = None
    scan_dwell: Optional[int] = None
    scan_resume: Optional[int] = None
    scan_table: Optional[int] = None
    dbm: Optional[int] = None
    temp_c: Optional[int] = None
    current_a: Optional[float] = None
    supply_v: Optional[float] = None
    tx_v: Optional[float] = None
    transmitting: Optional[bool] = None
    in_call: Optional[bool] = None
    power_w: Optional[int] = None
    ant1: Optional[int] = None
    ant2: Optional[int] = None
    line_audio: Optional[int] = None
    recording: Optional[bool] = None
    serial_async: Optional[bool] = None
    alarm: Optional[int] = None
    dv_baud: Optional[int] = None
    temp_unit: Optional[int] = None


# (field, group, param, extra, decoder) - used for the initial read and for pushes (extra only matters for reads)
def _b(d): return d[0]
def _bool(d): return bool(d[0])
def _u16(d): return (d[0] << 8) | d[1]


READS = [
    ("nr", 0x09, 0x05, b"", _b), ("mute", 0x09, 0x10, b"", _bool), ("mute_type", 0x09, 0x03, b"", _b),
    ("mute_sens", 0x09, 0x02, b"", _b), ("ssl_level", 0x09, 0x04, b"", _b), ("nb", 0x09, 0x06, b"", _bool),
    ("preamp", 0x03, 0x11, b"", _bool), ("agc_hang", 0x03, 0x14, b"", _bool), ("bcf", 0x03, 0x12, b"", _bool),
    ("tx_power", 0x03, 0x0E, b"", _b), ("bw", 0x03, 0x09, b"", _b), ("tx_timeout", 0x0F, 0x03, b"", _b),
    ("over_beep", 0x0F, 0x04, b"", _bool), ("encoding", 0x03, 0x2F, b"", lambda d: d[0] == 2),
    ("channel", 0x03, 0x01, b"", _u16), ("mode", 0x1C, 0x05, b"\x05", lambda d: d[1]),
    ("scanning", 0x02, 0x00, b"", lambda d: d[0] == 1), ("scan_dwell", 0x02, 0x01, b"", _b),
    ("ant1", 0x03, 0x06, b"", _b), ("ant2", 0x03, 0x07, b"", _b), ("line_audio", 0x09, 0x0F, b"", _b),
    ("recording", 0x09, 0x1B, b"", _bool), ("serial_async", 0x03, 0x16, b"", _bool), ("alarm", 0x03, 0x18, b"", _b),
    ("dv_baud", 0x2B, 0x08, b"", _b), ("temp_unit", 0x0C, 0x09, b"", _b),
    ("scan_rate", 0x02, 0x02, b"", _b), ("scan_resume", 0x02, 0x03, b"", _b), ("scan_table", 0x02, 0x04, b"", _b),
]
PUSH_FIELDS = {(g, p): (f, dec) for f, g, p, _x, dec in READS if (g, p) != (0x1C, 0x05)}


class Operator:
    def __init__(self, link: RadioLink, on_change: Optional[Callable[[List[str]], None]] = None):
        self.link = link
        self.state = RadioState()
        self.channels: List[dict] = []
        self.scan_tables: List[dict] = []
        self.labels: Dict[int, str] = {}
        self.contacts: List[dict] = []
        self.on_change = on_change or (lambda names: None)
        self._lock = threading.Lock()
        link.on_push = self._on_push

    # ---- state --------------------------------------------------------------------------------------
    def _set_fields(self, **kw) -> None:
        changed = []
        with self._lock:
            for k, v in kw.items():
                if getattr(self.state, k) != v:
                    setattr(self.state, k, v)
                    changed.append(k)
        if changed:
            self.on_change(changed)

    def load(self) -> None:
        """Read identity, the channel table and every control's current value."""
        self.state.serial, self.state.firmware = self.link.identity()
        self.channels = sorted(t.decode_channels(self.link.get(0x1C, 0x08, timeout=4.0)), key=lambda c: c["number"])
        try:
            self.labels = {l["index"]: l["text"] for l in t.decode_labels(self.link.get(0x04, 0x02, timeout=3.0))}
        except LinkError:
            self.labels = {}
        try:
            self.scan_tables = sorted(t.decode_scan_tables(self.link.get(0x02, 0x0B, timeout=3.0)), key=lambda s: s["index"])
        except LinkError:
            self.scan_tables = []
        try:
            self.contacts = sorted(t.decode_contacts(self.link.get(0x1E, 0x02, timeout=3.0)), key=lambda c: c["index"])
        except (LinkError, IndexError, KeyError):
            self.contacts = []
        vals = {}
        for f, g, p, extra, dec in READS:
            try:
                vals[f] = dec(self.link.get(g, p, extra, timeout=2.0))
            except (LinkError, IndexError):
                pass
        self._set_fields(serial=self.state.serial, firmware=self.state.firmware, **vals)
        self._update_freq_from_channel()
        self._send((0x0C, 0x04), w.hardware_monitor_on())         # as the official app does: enables voltage/current/temp reports

    def channel_info(self, number: Optional[int] = None) -> Optional[dict]:
        number = self.state.channel if number is None else number
        return next((c for c in self.channels if c["number"] == number), None)

    def _update_freq_from_channel(self) -> None:
        c = self.channel_info()
        if c and self.state.channel is not None:
            self._set_fields(freq_hz=c["rx_hz"])

    # ---- pushes from the radio -----------------------------------------------------------------------
    def _on_push(self, kind: str, payload) -> None:
        if kind == "smeter":
            self._set_fields(dbm=payload)
        elif kind == "status":
            self._set_fields(dbm=payload["dbm"], temp_c=payload["temp_c"], current_a=payload["current_a"],
                             supply_v=payload["supply_v"], tx_v=payload["tx_v"])
        elif kind == "meters":
            self._set_fields(**{k: v for k, v in payload.items() if hasattr(self.state, k)})
        elif kind == "param":
            g, p, data = payload
            try:
                if (g, p) == (0x1C, 0x05) and data:
                    if data[0] == 0x05 and len(data) >= 2:
                        self._set_fields(mode=data[1])
                    elif data[0] == 0x01 and len(data) >= 5:
                        self._set_fields(freq_hz=int.from_bytes(data[1:5], "big"))
                elif (g, p) == (0x0F, 0x00) and data:                    # transmit state: 01 = keyed, 00 = receive
                    self._set_fields(transmitting=data[0] == 1, **({} if data[0] == 1 else {"power_w": 0}))
                elif (g, p) == (0x05, 0x18) and data:                  # call in progress (01) / finished (00)
                    self._set_fields(in_call=data[0] == 1)
                elif (g, p) == (0x03, 0x01) and len(data) >= 2:
                    self._set_fields(channel=_u16(data))
                    self._update_freq_from_channel()
                elif (g, p) in PUSH_FIELDS and data:
                    f, dec = PUSH_FIELDS[(g, p)]
                    self._set_fields(**{f: dec(data)})
            except IndexError:
                pass

    def refresh(self) -> None:
        """Re-read everything (e.g. after a scan or if a push was missed)."""
        vals = {}
        for f, g, p, extra, dec in READS:
            try:
                vals[f] = dec(self.link.get(g, p, extra, timeout=2.0))
            except (LinkError, IndexError):
                pass
        self._set_fields(**vals)
        self._update_freq_from_channel()

    # ---- controls (each sends one frame and waits for the ACK) -------------------------------------------
    def _send(self, key, frame) -> None:
        self.link.send(key[0], key[1], frame)

    def set_nr(self, level: int): self._send((9, 5), w.nr_set(level))
    def toggle_mute(self): self._send((9, 1), w.mute_toggle())
    def set_mute_type(self, v: int): self._send((9, 3), w.mute_type_set(v))
    def set_mute_sensitivity(self, v: int): self._send((9, 2), w.mute_sensitivity_set(v))
    def set_ssl_level(self, v: int): self._send((9, 4), w.mute_ssl_level_set(v))
    def set_noise_blanker(self, on: bool): self._send((9, 6), w.noise_blanker_set(on))
    def set_preamp(self, on: bool): self._send((3, 0x11), w.rx_preamp_set(on))
    def set_broadcast_filter(self, on: bool): self._send((3, 0x12), w.broadcast_filter_set(on))
    def set_agc_hang(self, on: bool): self._send((3, 0x14), w.agc_hang_set(on))
    def set_tx_power(self, idx: int): self._send((3, 0x0E), w.tx_power_level_set(idx))
    def set_audio_bandwidth(self, idx: int): self._send((3, 9), w.audio_bandwidth_set(idx))
    def set_tx_timeout(self, idx: int): self._send((0xF, 3), w.tx_timeout_set(idx))
    def set_over_beep(self, on: bool): self._send((0xF, 4), w.tx_over_beep_set(on))
    def toggle_encoding(self): self._send((3, 0x30), w.encoding_toggle())
    def set_mode(self, mode: int): self._send((0x1C, 5), w.mode_set(mode))

    def set_frequency(self, hz: int) -> None:
        if not (250_000 <= hz <= 30_000_000):
            raise ValueError("frequency must be 250 kHz - 30 MHz")
        self._send((0x1C, 5), w.frequency_set(hz))

    def go_calling(self, khz: int, mode: str) -> None:
        """Free Scroll to a band's calling frequency and set its usual mode (receive only)."""
        self.set_frequency(khz * 1000)
        self.set_mode(w.MODE_CODES[mode])

    def select_channel(self, number: int) -> None:
        if self.channel_info(number) is None:
            raise ValueError(f"channel {number} is not programmed")
        self._send((3, 1), w.channel_select(number))

    def step_channel(self, direction: int) -> None:
        nums = [c["number"] for c in self.channels]
        if not nums:
            return
        cur = self.state.channel
        i = nums.index(cur) if cur in nums else (0 if direction > 0 else len(nums) - 1)
        self.select_channel(nums[(i + direction) % len(nums)] if cur in nums else nums[i])

    def set_scan(self, on: bool): self._send((2, 0), w.scan_set(on))
    def set_scan_dwell(self, idx: int): self._send((2, 1), w.scan_dwell_set(idx))
    def set_scan_rate(self, idx: int): self._send((2, 2), w.scan_rate_set(idx))
    def set_scan_resume(self, idx: int): self._send((2, 3), w.scan_resume_set(idx))
    def set_scan_table(self, idx: int): self._send((2, 4), w.scan_table_select(idx))

    # I/O & system
    def set_ant1(self, v: int):
        if v not in ANT1_TYPES:
            raise ValueError("unknown antenna 1 type")
        self._send((3, 6), w.byte_set(3, 6, v))

    def set_ant2(self, v: int):
        if v not in ANT2_TYPES:
            raise ValueError("unknown antenna 2 type")
        self._send((3, 7), w.byte_set(3, 7, v))

    def set_line_audio(self, v: int): self._send((9, 0x0F), w.byte_set(9, 0x0F, v))
    def set_recording(self, on: bool): self._send((9, 0x1B), w.byte_set(9, 0x1B, int(on)))
    def set_serial_async(self, on: bool): self._send((3, 0x16), w.byte_set(3, 0x16, int(on)))
    def set_alarm(self, v: int): self._send((3, 0x18), w.byte_set(3, 0x18, v))
    def set_temp_unit(self, v: int): self._send((0x0C, 9), w.byte_set(0x0C, 9, v))

    def set_dv_baud(self, v: int):
        if v not in DV_BAUDS:
            raise ValueError("unknown DV baud rate")
        self._send((0x2B, 8), w.byte_set(0x2B, 8, v))

    def place_call(self, kind: str, call_id: int, text: str = "", confirmed: bool = False) -> None:
        """TRANSMITS. kind: Selcall, Beacon, Telcall (text = phone digits), Pagecall (text = message), Status call, GPS request, Hang-up."""
        if kind == "Telcall":
            digits = text.replace(" ", "").replace("-", "")
            if not digits.isdigit() or not 1 <= len(digits) <= 14:
                raise ValueError("phone number: 1-14 digits")
            raw = bytes(int(ch) for ch in digits)
        elif kind == "Pagecall":
            if not text or len(text) > 32 or any(not 0x20 <= ord(ch) < 0x7F for ch in text):
                raise ValueError("pagecall message: 1-32 printable ASCII characters")
            raw = text.encode("ascii")
        else:
            raw = b""
        self.link.place_call(kind, call_id, raw, confirmed)

    def ptt_press(self, confirmed: bool = False): self.link.ptt_press(confirmed)
    def ptt_release(self): self.link.ptt_release()

    def tune(self, confirmed: bool = False) -> None:
        """TRANSMITS (ATU tune cycle). Only with confirmed=True."""
        self.link.tune(confirmed)

    # ---- helpers -----------------------------------------------------------------------------------------
    @staticmethod
    def in_ham_band(freq_hz: int) -> bool:
        k = freq_hz / 1000.0
        return any(lo <= k <= hi for lo, hi in HAM_BANDS_KHZ)
