"""audio_out.py - plays the radio's received audio (8 kHz, 16-bit little-endian mono PCM) on the PC speakers.

AudioBuffer is a small thread-safe jitter buffer (pure Python, testable without sound hardware); Listener wraps it with a
QAudioSink in pull mode. The buffer is capped (~0.4 s) so latency cannot build up, and it pads with silence when the
network stalls so the sound device never stops.
"""
from __future__ import annotations

import threading

SAMPLE_RATE = 8000
BYTES_PER_SEC = SAMPLE_RATE * 2
MAX_BUFFER_S = 0.4
PREFILL_S = 0.06


class AudioBuffer:
    def __init__(self):
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._primed = False

    def write(self, pcm: bytes) -> None:
        with self._lock:
            self._buf += pcm
            cap = int(MAX_BUFFER_S * BYTES_PER_SEC)
            if len(self._buf) > cap:                       # too far behind: drop the oldest audio, down to ~0.15 s
                keep = int(0.15 * BYTES_PER_SEC)           # (one rare small glitch instead of a continuous stream of clicks)
                del self._buf[:len(self._buf) - keep]

    def read(self, n: int) -> bytes:
        """Always returns exactly n bytes (silence when starved); waits for a small prefill after an underrun."""
        with self._lock:
            if not self._primed and len(self._buf) >= int(PREFILL_S * BYTES_PER_SEC):
                self._primed = True
            if not self._primed:
                return b"\x00" * n
            out = bytes(self._buf[:n])
            del self._buf[:n]
            if len(out) < n:
                out += b"\x00" * (n - len(out))
                self._primed = False
            return out

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()
            self._primed = False

    def __len__(self) -> int:
        return len(self._buf)


def output_devices():
    """[(description, QAudioDevice)] of every audio output, default first."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
    except ImportError:
        return []
    default = QMediaDevices.defaultAudioOutput()
    devs = list(QMediaDevices.audioOutputs())
    devs.sort(key=lambda d: d.id() != default.id())
    return [(d.description(), d) for d in devs]


def make_listener(device=None):
    """Returns a Listener bound to `device` (default output when None), or None when Qt Multimedia / a device is unavailable."""
    try:
        from PySide6.QtCore import QIODevice
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
    except ImportError:
        return None
    dev = device if device is not None else QMediaDevices.defaultAudioOutput()
    if dev.isNull():
        return None

    class _Pull(QIODevice):
        def __init__(self, buf):
            super().__init__()
            self.buf = buf

        def readData(self, maxlen):
            return self.buf.read(maxlen)

        def writeData(self, data):
            return 0

        def bytesAvailable(self):
            return 10 ** 6 + super().bytesAvailable()

        def isSequential(self):
            return True

    class Listener:
        def __init__(self):
            fmt = QAudioFormat()
            fmt.setSampleRate(SAMPLE_RATE)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.Int16)
            self.buffer = AudioBuffer()
            self._io = _Pull(self.buffer)
            self._io.open(QIODevice.ReadOnly)
            self.sink = QAudioSink(dev, fmt)
            self.sink.setBufferSize(int(0.1 * BYTES_PER_SEC))
            self.volume = 0.7
            self.running = False
            self.level_db = -120.0

        def start(self):
            self.buffer.clear()
            self.sink.setVolume(self.volume)
            self.sink.start(self._io)
            self.running = True

        def stop(self):
            self.sink.stop()
            self.running = False

        def set_volume(self, v: float):
            self.volume = max(0.0, min(1.0, v))
            self.sink.setVolume(self.volume)

        def feed(self, pcm: bytes):
            if self.running:
                self.buffer.write(pcm)
                n = len(pcm) // 2
                if n:
                    import array
                    a = array.array("h", pcm[:n * 2])
                    rms = (sum(x * x for x in a) / n) ** 0.5
                    self.level_db = 20.0 * __import__("math").log10(max(rms, 1.0) / 32768.0)

        def test_tone(self, seconds: float = 1.0, hz: float = 440.0):
            """Queue a tone so the PC's sound path can be checked without the radio."""
            import math, struct
            n = int(seconds * SAMPLE_RATE)
            self.buffer.write(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * hz * i / SAMPLE_RATE))) for i in range(n)))

    return Listener()
