"""scope.py - audio spectrum + waterfall of the radio's received audio (8 kHz, 16-bit little-endian PCM from the RTP stream).

This is NOT an RF panadapter: the radio only streams the demodulated audio (about 0-4 kHz), so the scope shows the
audio passband around the tuned frequency. For USB the RF frequency is dial + audio, for LSB dial - audio.
"""
from __future__ import annotations

import numpy as np

SAMPLE_RATE = 8000
NFFT = 1024                 # 7.8 Hz bins
HOP = 320                   # 25 rows per second


class SpectrumEngine:
    """Feed raw PCM bytes; collect() returns new spectrum rows (dB, NFFT/2+1 bins) ready to draw."""

    def __init__(self, nfft: int = NFFT, hop: int = HOP):
        self.nfft, self.hop = nfft, hop
        self._buf = np.zeros(0, dtype=np.float32)
        self._win = np.hanning(nfft).astype(np.float32)
        self._tail = b""

    def feed(self, pcm: bytes) -> None:
        pcm = self._tail + pcm
        n = len(pcm) // 2 * 2
        self._tail = pcm[n:]
        if n:
            self._buf = np.concatenate([self._buf, np.frombuffer(pcm[:n], dtype="<i2").astype(np.float32) / 32768.0])
        if len(self._buf) > SAMPLE_RATE * 4:                 # never lag more than 4 s behind
            self._buf = self._buf[-SAMPLE_RATE * 4:]

    def collect(self) -> list:
        rows = []
        while len(self._buf) >= self.nfft:
            seg = self._buf[:self.nfft] * self._win
            p = np.abs(np.fft.rfft(seg)) ** 2
            rows.append(10.0 * np.log10(p + 1e-12))
            self._buf = self._buf[self.hop:]
        return rows

    @property
    def bin_hz(self) -> float:
        return SAMPLE_RATE / self.nfft


def audio_to_rf_hz(dial_hz: float, audio_hz: float, mode: str) -> float:
    """RF frequency under an audio frequency: USB adds, LSB subtracts, AM/CW/CF treat the dial as the carrier."""
    if mode == "USB":
        return dial_hz + audio_hz
    if mode == "LSB":
        return dial_hz - audio_hz
    return dial_hz + audio_hz


def colour_for(level: float) -> int:
    """0..1 -> 0xRRGGBB (black, blue, cyan, yellow, red)."""
    level = 0.0 if level < 0 else 1.0 if level > 1 else level
    stops = [(0.0, (0, 0, 20)), (0.25, (0, 30, 160)), (0.5, (0, 200, 220)), (0.75, (240, 220, 40)), (1.0, (255, 40, 20))]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if level <= b:
            t = (level - a) / (b - a)
            r, g, bl = (int(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))
            return (r << 16) | (g << 8) | bl
    return 0xFF2814
