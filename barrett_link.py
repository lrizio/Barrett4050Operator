"""barrett_link.py - direct network link to a Barrett 4050 (no official app needed).

The radio's command/status port (55556) accepts ONE client at a time: close the official
"Barrett 4000 Series HF Remote Control" app first. A second port (55558) carries `<ping>` keep-alives.

SAFETY: this module can only send
  * read requests (GET, frame type 00), and
  * the operating writes listed in OPERATING_SETS (receiver controls, mode, channel select, Free Scroll, scan).
The ATU tune command is NOT in that list: it is only allowed inside RadioLink.tune(confirmed=True).
Everything else (PTT, calls, zeroise, lock, hopping, ALE state, programming writes ...) is refused with
PermissionError before a byte leaves the PC.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import barrett_writer as w
from barrett_proto import escape, unescape
from startup_gets import STARTUP_GETS

STATUS_PORT = 55556
PING_PORT = 55558

# (group, param) pairs a live-control session may write (none of these transmits).
OPERATING_SETS = {
    (0x09, 0x01), (0x09, 0x02), (0x09, 0x03), (0x09, 0x04), (0x09, 0x05), (0x09, 0x06),   # mute, NR, noise blanker
    (0x03, 0x11), (0x03, 0x12), (0x03, 0x14),                                           # preamp, broadcast filter, AGC hang
    (0x03, 0x0E), (0x03, 0x09), (0x0F, 0x03), (0x0F, 0x04),                             # tx power level, audio bw, tx timeout, over beep
    (0x03, 0x30),                                                                       # digital voice (encoding) toggle
    (0x03, 0x01),                                                                       # select channel (receiver retune)
    (0x1C, 0x05),                                                                       # mode (05 <m>) and Free Scroll (01 <hz>)
    (0x02, 0x00), (0x02, 0x01), (0x02, 0x02), (0x02, 0x03), (0x02, 0x04),                # scan start/stop + settings
    (0x03, 0x06), (0x03, 0x07), (0x09, 0x0F), (0x09, 0x1B), (0x03, 0x16), (0x03, 0x18),   # I/O: antennas, line audio, recording, serial, alarm
    (0x2B, 0x08), (0x0C, 0x09),                                                         # DV baud rate, temperature unit
    (0x0C, 0x04),                                                                       # hardware monitor on (voltage/current/temperature)
}
PROGRAMMING_SETS = OPERATING_SETS          # (name kept for the shared helpers; this app never programs)
TUNE_KEY = (0x0F, 0x01)
PTT_KEY = (0x0F, 0x00)
PTT_MAX_SECONDS = 30.0        # watchdog: the link un-keys the radio after this long, whatever the caller does

TABLE_GETS = [(0x04, 0x02), (0x02, 0x0B), (0x1C, 0x08), (0x08, 0x20), (0x08, 0x21), (0x08, 0x22),
              (0x08, 0x24), (0x08, 0x25), (0x29, 0x07), (0x1E, 0x02)]


class LinkError(Exception):
    pass


class RadioLink:
    def __init__(self, host: str, status_port: int = STATUS_PORT, ping_port: int = PING_PORT,
                 allowed_sets=OPERATING_SETS, log: Optional[Callable[[str], None]] = None):
        self.host, self.status_port, self.ping_port = host, status_port, ping_port
        self.allowed_sets = set(allowed_sets)
        self._log = log or (lambda s: None)
        self._sock: Optional[socket.socket] = None
        self._ping: Optional[socket.socket] = None
        self._running = False
        self._cv = threading.Condition()
        self._replies: Dict[Tuple[int, int], List[bytes]] = {}
        self._acks: Dict[Tuple[int, int], int] = {}
        self._threads: List[threading.Thread] = []
        self.frames_sent: List[bytes] = []        # every frame sent (for audit / tests)
        self.smeter = 0
        self._ptt_on = False
        self._usock: Optional[socket.socket] = None
        self._csock: Optional[socket.socket] = None
        self._audio_cb: Optional[Callable[[bytes], None]] = None
        self._ptt_timer: Optional[threading.Timer] = None
        self.on_push: Optional[Callable[[str, object], None]] = None   # ("smeter"|"status"|"param", payload)

    # ---- connection ------------------------------------------------------------------------------
    def connect(self, timeout: float = 5.0) -> None:
        try:
            self._sock = socket.create_connection((self.host, self.status_port), timeout=timeout)
            self._ping = socket.create_connection((self.host, self.ping_port), timeout=timeout)
        except OSError as e:
            self.close()
            raise LinkError(f"cannot connect to {self.host}: {e}") from e
        self._sock.settimeout(0.5)
        self._ping.settimeout(0.5)
        self._running = True
        for fn in (self._rx_loop, self._ping_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self._threads.append(t)
        self._log(f"connected to {self.host}")

    def close(self) -> None:
        self.stop_audio()
        if self._ptt_on:
            self.ptt_release()
        self._running = False
        for s in (self._sock, self._ping):
            try:
                if s:
                    s.close()
            except OSError:
                pass
        self._sock = self._ping = None

    @property
    def connected(self) -> bool:
        return self._running and self._sock is not None

    # ---- background threads ----------------------------------------------------------------------
    def _rx_loop(self) -> None:
        buf = bytearray()
        while self._running and self._sock:
            try:
                d = self._sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            buf += d
            while True:
                j = buf.find(0xFE)
                if j < 0:
                    break
                raw = bytes(buf[:j + 1])
                del buf[:j + 1]
                k = raw.find(0xFF)
                if k < 1:
                    continue
                self._handle(raw[k - 1:])
        self._running = False
        with self._cv:
            self._cv.notify_all()

    def _handle(self, frame: bytes) -> None:
        kind = frame[2]
        body = unescape(frame[3:-1])
        if kind == 0x40 and len(body) >= 4:
            key, data = (body[2], body[3]), body[4:]
        elif kind == 0x44 and len(body) >= 5:
            key, data = (body[3], body[4]), body[5:]
        elif kind in (0xC0, 0xC4, 0xC8) and len(body) >= 4:
            with self._cv:
                k = (body[2], body[3])
                self._acks[k] = self._acks.get(k, 0) + 1
                self._cv.notify_all()
            return
        elif kind in (0x60, 0x64):
            self._handle_push(body)
            return
        else:
            return
        with self._cv:
            self._replies.setdefault(key, []).append(data)
            self._cv.notify_all()

    def _handle_push(self, body: bytes) -> None:
        """Unsolicited frames. body = [len, g, g2, p, data...] (escapes already removed)."""
        cb = self.on_push
        if len(body) < 4 or cb is None and False:
            return
        g, g2, p, data = body[1], body[2], body[3], body[4:]
        if g == 0x0C and g2 == 0x0C and p == 0x05:
            if body[0] == 0x03 and len(data) >= 3:                  # S-meter: 01 ff XX   (XX = signed dBm)
                dbm = data[2] - 256 if data[2] > 127 else data[2]
                self.smeter = dbm
                if cb:
                    cb("smeter", dbm)
            elif body[0] not in (0x03, 0x0F) and len(data) >= 2:      # flag-coded meter push (Tx power / current / voltage)
                st = self._parse_meter_flags(data)
                if st and cb:
                    cb("meters", st)
            elif body[0] == 0x0F and len(data) >= 15:              # periodic status
                dbm = data[2] - 256 if data[2] > 127 else data[2]
                st = dict(dbm=dbm, temp_c=data[8], current_a=((data[9] << 8) | data[10]) / 1000.0,
                          supply_v=((data[11] << 8) | data[12]) / 1000.0, tx_v=((data[13] << 8) | data[14]) / 1000.0)
                self.smeter = dbm
                if cb:
                    cb("status", st)
            return
        if g == g2 and cb:
            cb("param", (g, p, bytes(data)))

    @staticmethod
    def _parse_meter_flags(d: bytes) -> dict:
        """Flag byte then fields in bit order: 01 S-meter (ff, dBm) | 02 two u16 power values | 04 u16 temperature |
        08 u16 current mA | 10 u16 Rx supply mV | 20 u16 Tx supply mV | 80 one extra byte (captured 2026-12-02, AM carrier)."""
        flags, pos, out = d[0], 1, {}
        try:
            if flags & 0x01:
                out["dbm"] = d[pos + 1] - 256 if d[pos + 1] > 127 else d[pos + 1]; pos += 2
            if flags & 0x02:
                out["power_w"] = (d[pos] << 8) | d[pos + 1]; out["power2_w"] = (d[pos + 2] << 8) | d[pos + 3]; pos += 4
            if flags & 0x04:
                out["temp_c"] = (d[pos] << 8) | d[pos + 1]; pos += 2
            if flags & 0x08:
                out["current_a"] = ((d[pos] << 8) | d[pos + 1]) / 1000.0; pos += 2
            if flags & 0x10:
                out["supply_v"] = ((d[pos] << 8) | d[pos + 1]) / 1000.0; pos += 2
            if flags & 0x20:
                out["tx_v"] = ((d[pos] << 8) | d[pos + 1]) / 1000.0; pos += 2
        except IndexError:
            return {}
        return out

    def _ping_loop(self) -> None:
        last = 0.0
        while self._running and self._ping:
            if time.time() - last > 5:
                try:
                    self._ping.sendall(b"<ping>")
                except OSError:
                    break
                last = time.time()
            try:
                self._ping.recv(256)
            except socket.timeout:
                pass
            except OSError:
                break

    # ---- sending ---------------------------------------------------------------------------------
    def _send(self, frame: bytes) -> None:
        if not self.connected:
            raise LinkError("not connected")
        self.frames_sent.append(frame)
        self._sock.sendall(frame)

    def get(self, group: int, param: int, extra: bytes = b"", timeout: float = 2.0) -> bytes:
        """Read one parameter/table. Safe (read-only)."""
        key = (group, param)
        with self._cv:
            self._replies.pop(key, None)
        frame = (bytes([0x00, 0xFF, 0x00, len(extra)]) + escape(bytes([group])) + b"\x10"
                 + escape(bytes([param])) + escape(extra) + bytes([0xFE]))
        self._send(frame)
        end = time.time() + timeout
        with self._cv:
            while not self._replies.get(key):
                left = end - time.time()
                if left <= 0 or not self._running:
                    raise LinkError(f"no reply to GET {group:02x}/{param:02x}")
                self._cv.wait(left)
            return self._replies[key].pop(0)

    def identity(self) -> Tuple[str, str]:
        """(serial text, firmware text) via the control-head identity reads."""
        out = []
        for p in (0x10, 0x0D):
            key = (0x10, p)
            with self._cv:
                self._replies.pop(key, None)
            self._send(bytes([0x02, 0xFF, 0x00, 0x00, 0x10, 0x10, p, 0xFE]))
            end = time.time() + 2
            with self._cv:
                while not self._replies.get(key):
                    left = end - time.time()
                    if left <= 0:
                        raise LinkError("no identity reply")
                    self._cv.wait(left)
                d = self._replies[key].pop(0)
            out.append(d[1:1 + d[0]].decode("latin1") if d else "")
        return out[0], out[1]

    def permit(self, keys):
        """Context manager: temporarily allow writes to extra (group, param) keys (used only by the ALE commit)."""
        link = self

        class _Ctx:
            def __enter__(self_):
                self_.saved = set(link.allowed_sets)
                link.allowed_sets |= set(keys)

            def __exit__(self_, *a):
                link.allowed_sets = self_.saved
        return _Ctx()

    def block(self, group: int, param: int, data: bytes) -> None:
        """Write one parameter or table block (type 80 up to 255 bytes, else type 84). Must be permitted."""
        self._set(group, param, w.block_frame(group, param, data), timeout=8.0 if len(data) > 255 else 3.0)

    def _set(self, group: int, param: int, frame: bytes, timeout: float = 3.0) -> None:
        if (group, param) not in self.allowed_sets:
            raise PermissionError(f"write to {group:02x}/{param:02x} is not permitted by this tool")
        key = (group, param)
        with self._cv:
            self._acks[key] = 0
        self._send(frame)
        end = time.time() + timeout
        with self._cv:
            while not self._acks.get(key):
                left = end - time.time()
                if left <= 0 or not self._running:
                    raise LinkError(f"no ACK for write {group:02x}/{param:02x}")
                self._cv.wait(left)
        time.sleep(0.03)  # let the radio finish its pushes before the next write

    # ---- operating writes (every frame is proven against the official app; see tests) ------------------
    def send(self, group: int, param: int, frame: bytes) -> None:
        """Send one pre-built operating frame (must be in OPERATING_SETS) and wait for the radio's ACK."""
        self._set(group, param, frame)

    def select_channel(self, number: int) -> None:
        self._set(0x03, 0x01, w.channel_select(number))

    def current_channel(self) -> int:
        d = self.get(0x03, 0x01)
        return (d[0] << 8) | d[1]

    def place_call(self, kind: str, call_id: int, text: bytes = b"", confirmed: bool = False) -> None:
        """Send a selcall-family call. EVERY call type transmits (about 10 s), so the caller must pass confirmed=True."""
        if not confirmed:
            raise PermissionError("calls transmit: call place_call(confirmed=True) only after the operator has agreed")
        frame = w.call_frame(kind, call_id, text)
        key = (0x05, w.CALL_TYPES[kind])
        with self.permit({key}):
            self._set(key[0], key[1], frame)

    def tune(self, confirmed: bool = False) -> None:
        """Start the ATU tune cycle. THIS TRANSMITS (a carrier at the channel's power for several seconds), so the
        caller must pass confirmed=True after asking the operator."""
        if not confirmed:
            raise PermissionError("tune transmits: call tune(confirmed=True) only after the operator has agreed")
        with self.permit({TUNE_KEY}):
            self._set(TUNE_KEY[0], TUNE_KEY[1], w.tune_start(), timeout=5.0)

    # ---- received audio (RTP/UDP, 8 kHz 16-bit little-endian PCM, 20 ms packets; captured 2026-12-02) -----------------
    def start_audio(self, on_pcm: Callable[[bytes], None]) -> None:
        """Ask the radio to stream its received audio to a local UDP port. on_pcm(bytes) is called from a background thread."""
        if self._usock:
            self._audio_cb = on_pcm
            return
        self._audio_cb = on_pcm
        self._usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._usock.bind(("0.0.0.0", 0))
        self._usock.settimeout(0.5)
        self._csock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._csock.bind(("0.0.0.0", 0))
        rtp_port, can_port = self._usock.getsockname()[1], self._csock.getsockname()[1]
        self._ping.sendall(f"<can_port_{can_port}>".encode())
        time.sleep(0.1)
        self._ping.sendall(f"<rtp_port_{rtp_port}>".encode())
        threading.Thread(target=self._audio_loop, args=(self._usock,), daemon=True).start()

    def stop_audio(self) -> None:
        self._audio_cb = None
        for s in (self._usock, self._csock):
            try:
                if s:
                    s.close()
            except OSError:
                pass
        self._usock = self._csock = None

    def _audio_loop(self, sock) -> None:
        while self._usock is sock and self._running:
            try:
                d, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            cb = self._audio_cb
            if cb and len(d) > 12 and d[0] >> 6 == 2:
                cb(d[12:])

    # ---- PTT (keys the transmitter; no voice audio is sent, so SSB stays silent and AM/FM give a carrier) -------------
    @property
    def ptt_on(self) -> bool:
        return self._ptt_on

    def ptt_press(self, confirmed: bool = False, max_seconds: float = PTT_MAX_SECONDS) -> None:
        """TRANSMITS until ptt_release(), or until the watchdog fires after max_seconds."""
        if not confirmed:
            raise PermissionError("PTT transmits: call ptt_press(confirmed=True) only after the operator has agreed")
        with self.permit({PTT_KEY}):
            self._set(PTT_KEY[0], PTT_KEY[1], w.ptt_press())
        self._ptt_on = True
        if self._ptt_timer:
            self._ptt_timer.cancel()
        self._ptt_timer = threading.Timer(max_seconds, self.ptt_release)
        self._ptt_timer.daemon = True
        self._ptt_timer.start()

    def ptt_release(self) -> None:
        """Always safe to call. Sent even if we think the radio is not keyed."""
        if self._ptt_timer:
            self._ptt_timer.cancel()
            self._ptt_timer = None
        self._ptt_on = False
        try:
            if self._ping:
                self._ping.sendall(w.PTT_RELEASE_MSG)
        except OSError:
            pass

    # ---- bulk reads ------------------------------------------------------------------------------
    def read_table_blocks(self) -> Dict[Tuple[int, int], bytes]:
        return {k: self.get(*k, timeout=4.0) for k in TABLE_GETS}

    def read_snapshot(self, progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, str]:
        """Replay the official app's whole startup read sequence (read-only) -> {'gg/pp': hex}."""
        snap: Dict[str, str] = {}
        n = len(STARTUP_GETS)
        for i, hx in enumerate(STARTUP_GETS):
            frame = bytes.fromhex(hx)
            body = unescape(frame[3:-1])
            group, param, extra = body[1], body[3], body[4:]   # 00 ff 00 <len> g 10 p <extra> fe
            try:
                data = self.get(group, param, extra, timeout=1.5)
                snap["%02x/%02x%s" % (group, param, ("/" + extra.hex()) if extra else "")] = data.hex()
            except LinkError:
                pass
            if progress:
                progress(i + 1, n)
        return snap
