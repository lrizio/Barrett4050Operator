"""Barrett 4050 Operator - live control of a Barrett 4050 HF SDR over the network.

Tuning (channels, Free Scroll, mode), receiver controls (mute, noise reduction, noise blanker, preamp, AGC, broadcast
filter, audio bandwidth, digital voice), transmit-side settings (power level, timeout, over-beep), scanning, and live
meters (S-meter, supply voltage, current, temperature). Uses the same protocol as the official app.

It never keys the transmitter by itself: there is no PTT and no voice audio here. The ATU Tune button radiates a
carrier for several seconds, so it asks for confirmation first.
"""
from __future__ import annotations

import os
import sys
import traceback
from typing import Callable, List

from PySide6.QtCore import QUrl, QEvent, QObject, Qt, QThread, Signal, QSettings, QTimer
from PySide6.QtGui import QIcon, QDesktopServices, QFont, QImage, QPainter, QColor, QPen
from PySide6.QtWidgets import (QFrame, QSlider, QAbstractSpinBox, QDialog, QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar,
                               QPushButton, QRadioButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import barrett_writer as w
import numpy as np
import audio_out
from updatecheck import UpdateChecker
from widgets import SMeterWidget, TuneKnob
from scope import SpectrumEngine, audio_to_rf_hz, colour_for, SAMPLE_RATE
from barrett_link import LinkError, RadioLink
from radio import (HAM_BANDS_KHZ, CALLING_FREQS, ANT1_TYPES, ANT2_TYPES, LINE_AUDIO, ALARM_MODES, DV_BAUDS, TEMP_UNITS, AUDIO_BW, LEVELS3, MODES, MUTE_TYPES, NR_LEVELS, Operator, SCAN_DWELL_S, SCAN_RATES_MS, SCAN_RESUME,
                   TX_POWERS, TX_TIMEOUTS, s_text, s_units)

VERSION = "0.12.0"
APP_NAME = "Barrett 4050 Operator"
DEFAULT_HOST = ""                                   # blank: type the radio's IP address and press Connect

STYLE = """
QWidget { background:#0b0e13; color:#f1f5fb; font-size:13px; }
QTabWidget::pane { border:2px solid #2a364b; border-radius:6px; background:#070b12; }
QTabBar::tab { color:#fff; padding:8px 20px; margin-right:3px; border:1px solid #1b3560; border-bottom:none;
  border-top-left-radius:9px; border-top-right-radius:9px;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #7aa3e3, stop:0.10 #4f82cb, stop:0.49 #3562a6, stop:0.50 #2a5290, stop:0.88 #2d5596, stop:1 #4373b8); }
QTabBar::tab:selected { border-color:#7d1612;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #ff8a82, stop:0.10 #ee4a42, stop:0.49 #d9322b, stop:0.50 #b81d18, stop:0.88 #d7231e, stop:1 #f2574d); }
QGroupBox { background:#070b12; border:2px solid #2a364b; border-radius:9px; margin-top:14px; padding:12px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left:12px; padding:0 6px; color:#6fa8ff; font-weight:600; }
QPushButton { color:#fff; font-weight:600; padding:6px 14px; border:1px solid #1b3560; border-radius:10px;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #86abe8, stop:0.10 #5a8bd2, stop:0.49 #3a68ae, stop:0.50 #2c5594, stop:0.88 #2d5596, stop:1 #4d7dc2); }
QPushButton:hover { border-color:#8fb4f0;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #9bbcf0, stop:0.10 #6b9be0, stop:0.49 #4676be, stop:0.50 #3862a2, stop:0.88 #3a69b0, stop:1 #5b8bd0); }
QPushButton:pressed { padding-top:8px; padding-bottom:4px;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2a4a80, stop:0.49 #213d6a, stop:0.50 #1a3159, stop:1 #28477a); }
QPushButton:checked { border-color:#0b4a3c;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #6fe0c3, stop:0.10 #32b394, stop:0.49 #1c8a70, stop:0.50 #0f6a56, stop:0.88 #147a64, stop:1 #38b89a); }
QPushButton:disabled { color:#6b7385; border-color:#252b36;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2d3441, stop:0.49 #1f2530, stop:0.50 #191e28, stop:1 #222836); }
QPushButton#danger { border-color:#7d1612;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #ff8a82, stop:0.10 #ee4a42, stop:0.49 #d9322b, stop:0.50 #b81d18, stop:0.88 #d7231e, stop:1 #f2574d); }
QPushButton#danger:pressed { background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #7a1c18, stop:0.5 #5e1511, stop:1 #7a1c18); }
QPushButton#danger:disabled { color:#7d6b6b; border-color:#2a1d21;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #3a2326, stop:0.49 #2c1a1d, stop:0.50 #241619, stop:1 #31201f); }
QFrame#header { border:none; border-bottom:2px solid #28c8e6; border-radius:0;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2f6fc8, stop:1 #0c2a55); }
QLabel, QCheckBox, QRadioButton { background:transparent; }
QFrame#header QLabel, QFrame#header QCheckBox { background:transparent; }
QPushButton#update { color:#1a1200; border-color:#8a6400;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #ffe27a, stop:0.10 #ffc933, stop:0.49 #f0ac00, stop:0.50 #d99200, stop:0.88 #e8a200, stop:1 #ffd24d); }
QLineEdit, QComboBox, QDoubleSpinBox, QTableWidget { background:#02040a; border:2px solid #2a364b; border-radius:6px; padding:2px 4px; selection-background-color:#34426a; }
QHeaderView::section { background:#1d232e; border:1px solid #2b3240; padding:4px; }
QProgressBar { border:2px solid #2a364b; border-radius:6px; text-align:center; background:#02040a; }
QProgressBar::chunk { background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #7be39a, stop:0.5 #3fae5f, stop:1 #2d8a49); border-radius:4px; }
QFrame#freqframe { border:4px outset #6f84ad; border-radius:12px; padding:0px;
  background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2b3a5a, stop:0.5 #18223a, stop:1 #0d1424); }
QLabel#freq { color:#7cf0a3; font-family:Consolas; font-size:46px; font-weight:bold; padding:2px 14px; margin:3px;
  border:3px inset #0a1020; border-radius:7px; background:qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #0b1a1a, stop:0.5 #04100f, stop:1 #010605); }
QRadioButton::indicator { width:13px; height:13px; border:1px solid #6b7385; border-radius:8px; background:#02040a; }
QRadioButton::indicator:checked { background:#3f6fd1; border:2px solid #9fb2d8; }
QCheckBox::indicator { width:14px; height:14px; border:1px solid #6b7385; border-radius:3px; background:#02040a; }
QCheckBox::indicator:checked { background:#2fb594; border:1px solid #a8f0de; }
QLabel#chip { color:#cfe0ff; border:1px solid #2a364b; border-radius:9px; padding:2px 10px; background:#0e1624; }
"""


STEPS_HZ = [("1 Hz", 1), ("10 Hz", 10), ("100 Hz", 100), ("1 kHz", 1000), ("10 kHz", 10000)]
STEPS_HZ_REV = [(hz, txt) for txt, hz in STEPS_HZ]


def parse_frequency(text: str, unit: str) -> int:
    """'7144.5' + 'kHz' -> 7144500 (Hz). Raises ValueError outside 250 kHz - 30 MHz or on bad input."""
    from decimal import Decimal, InvalidOperation
    try:
        v = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError("enter a frequency")
    hz = int((v * (1_000_000 if unit == "MHz" else 1000)).to_integral_value())
    if not 250_000 <= hz <= 30_000_000:
        raise ValueError("frequency must be 250 kHz - 30 MHz")
    return hz


class KeypadDialog(QDialog):
    """On-screen numeric keypad: type a frequency in kHz (or MHz) and press Go."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Enter frequency")
        self.hz = None
        lay = QVBoxLayout(self)
        self.display = QLineEdit()
        self.display.setReadOnly(True)
        self.display.setAlignment(Qt.AlignRight)
        self.display.setFont(QFont("Consolas", 26))
        lay.addWidget(self.display)
        self.unit = QComboBox()
        self.unit.addItems(["kHz", "MHz"])
        row = QHBoxLayout()
        row.addWidget(QLabel("Unit"))
        row.addWidget(self.unit)
        row.addStretch(1)
        lay.addLayout(row)
        g = QGridLayout()
        keys = ["7", "8", "9", "4", "5", "6", "1", "2", "3", ".", "0", "⌫"]
        for i, k in enumerate(keys):
            b = QPushButton(k)
            b.setMinimumSize(70, 56)
            b.setFont(QFont("Segoe UI", 16))
            b.clicked.connect(lambda _=False, k=k: self._key(k))
            g.addWidget(b, i // 3, i % 3)
        lay.addLayout(g)
        self.msg = QLabel("")
        self.msg.setStyleSheet("color:#e0b04a")
        lay.addWidget(self.msg)
        btns = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self.display.setText(""))
        go = QPushButton("Go")
        go.setDefault(True)
        go.clicked.connect(self._go)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        for b in (clear, cancel, go):
            btns.addWidget(b)
        lay.addLayout(btns)

    def _key(self, k: str):
        t = self.display.text()
        if k == "⌫":
            t = t[:-1]
        elif k == "." and "." in t:
            return
        else:
            t += k
        self.display.setText(t)

    def keyPressEvent(self, e):
        txt = e.text()
        if txt and txt in "0123456789.":
            self._key(txt)
        elif e.key() == Qt.Key_Backspace:
            self._key("⌫")
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._go()
        else:
            super().keyPressEvent(e)

    def _go(self):
        try:
            self.hz = parse_frequency(self.display.text(), self.unit.currentText())
        except ValueError as ex:
            self.msg.setText(str(ex))
            return
        self.accept()


LUT = np.array([colour_for(i / 255.0) | 0xFF000000 for i in range(256)], dtype=np.uint32)


class ScopeWidget(QWidget):
    """Spectrum trace (top) + scrolling waterfall (below) of the received audio, 0 to MAX_HZ."""
    MAX_HZ = 4000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 320)
        self.setMouseTracking(True)
        self.engine = SpectrumEngine()
        self.bins = int(self.MAX_HZ / self.engine.bin_hz) + 1
        self.hist = np.zeros((260, self.bins), dtype=np.uint32) + 0xFF000014
        self.trace = np.full(self.bins, -120.0)
        self.floor, self.range_db = -100.0, 50.0
        self.mark_hz = None
        self.dial_hz, self.mode = None, "USB"
        self.paused = False
        self.rows_seen = 0

    def feed(self, pcm: bytes):                    # background thread
        if not self.paused:
            self.engine.feed(pcm)

    def pump(self):                                # GUI thread, ~25 fps
        rows = self.engine.collect()
        if not rows:
            return
        for r in rows:
            r = r[:self.bins]
            self.trace = np.maximum(r, self.trace - 1.5)          # fast attack, slow decay
            lo = float(np.percentile(r, 20))
            if self.rows_seen == 0:
                self.floor = lo + 3                                # first row after (re)start: jump straight to the noise floor
            else:
                self.floor += 0.05 * (lo + 3 - self.floor)         # then follow the quiet part of the band slowly
            idx = np.clip((r - self.floor) / self.range_db * 255.0, 0, 255).astype(np.int32)
            self.hist[:-1] = self.hist[1:]
            self.hist[-1] = LUT[idx]
            self.rows_seen += 1
        self.update()

    def clear(self):
        self.rows_seen = 0
        self.hist[:] = 0xFF000014
        self.trace[:] = -120.0

    def _split(self):
        h = self.height()
        return int(h * 0.32), h

    def paintEvent(self, ev):
        p = QPainter(self)
        w_, h_ = self.width(), self.height()
        top, _ = self._split()
        left, bottom = 40, 22
        pw = w_ - left - 6
        p.fillRect(self.rect(), QColor("#0b0e13"))
        # spectrum
        p.setPen(QColor("#2b3240"))
        p.drawRect(left, 4, pw, top - 8)
        pts = []
        for i in range(self.bins):
            x = left + i * pw / (self.bins - 1)
            y = 4 + (top - 8) * (1 - min(1.0, max(0.0, (self.trace[i] - self.floor) / self.range_db)))
            pts.append((x, y))
        p.setPen(QPen(QColor("#4cd964"), 1))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))
        # waterfall
        img = QImage(self.hist.data, self.bins, self.hist.shape[0], self.bins * 4, QImage.Format_ARGB32).copy()
        p.drawImage(self.rect().adjusted(left, top, -6, -bottom), img)
        # axis
        p.setPen(QColor("#9aa4b5"))
        for hz in range(0, self.MAX_HZ + 1, 500):
            x = left + hz / self.MAX_HZ * pw
            p.drawLine(int(x), top, int(x), top + 4)
            p.drawText(int(x) - 14, h_ - 6, f"{hz / 1000:.1f}k")
            p.setPen(QColor(255, 255, 255, 35))
            p.drawLine(int(x), 4, int(x), h_ - bottom)
            p.setPen(QColor("#9aa4b5"))
        if self.mark_hz is not None:
            x = left + self.mark_hz / self.MAX_HZ * pw
            p.setPen(QColor("#ffd84a"))
            p.drawLine(int(x), 4, int(x), h_ - bottom)
        p.end()

    def mouseMoveEvent(self, ev):
        left, pw = 40, self.width() - 46
        hz = (ev.position().x() - left) / pw * self.MAX_HZ
        self.mark_hz = hz if 0 <= hz <= self.MAX_HZ else None
        self.setToolTip("")
        self.update()
        cb = getattr(self, "on_hover", None)
        if cb:
            cb(self.mark_hz)

    def leaveEvent(self, ev):
        self.mark_hz = None
        self.update()


class Job(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa
            self.failed.emit(f"{e}")


class Bridge(QObject):
    """Moves radio pushes (link thread) onto the GUI thread."""
    changed = Signal(list)


class MainWindow(QMainWindow):
    def __init__(self, status_port: int = 55556, ping_port: int = 55558):
        super().__init__()
        self.status_port, self.ping_port = status_port, ping_port
        self.settings = QSettings("HamProjects", "Barrett4050Operator")
        self.link = None
        self.op: Operator | None = None
        self.job = None
        self.bridge = Bridge()
        self.bridge.changed.connect(self.on_changed)
        self.setWindowTitle(f"{APP_NAME}  v{VERSION}")
        self.resize(1080, 760)
        self._build()
        self._enable(False)

    # ---- construction --------------------------------------------------------------------------------
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)

        top = QHBoxLayout()
        top.addWidget(QLabel("Radio IP:"))
        self.host = QLineEdit(self.settings.value("host", DEFAULT_HOST))
        self.host.setMinimumWidth(130)
        self.host.setMaximumWidth(150)
        self.host.setPlaceholderText("radio IP address")
        top.addWidget(self.host)
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self.toggle_connect)
        top.addWidget(self.btn_connect)
        self.status = QLabel("Not connected")
        top.addWidget(self.status, 1)
        warn = QLabel("Close the official Remote Control app first (one client at a time).")
        warn.setStyleSheet("color:#e0b04a")
        top.addWidget(warn)
        self.btn_update = QPushButton("")                    # amber "UPDATE vX AVAILABLE" button, shown only when a newer release exists
        self.btn_update.setObjectName("update")
        self.btn_update.hide()
        self.btn_update.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._update_url)))
        top.addWidget(self.btn_update)
        self.ck_update = QCheckBox("Check for updates")
        self.ck_update.setToolTip("Once at start-up, ask GitHub whether a newer release exists (nothing is downloaded or installed)")
        self.ck_update.setChecked(self.settings.value("check_updates", True, type=bool))
        self.ck_update.toggled.connect(lambda on: self.settings.setValue("check_updates", on))
        top.addWidget(self.ck_update)
        self._update_url = ""
        self.updater = UpdateChecker(VERSION, self)
        self.updater.found.connect(self._update_found)
        QTimer.singleShot(4000, lambda: self.ck_update.isChecked() and self.updater.start())
        header = QFrame()                                  # blue gradient title strip with a cyan edge (glass look)
        header.setObjectName("header")
        header.setLayout(top)
        v.addWidget(header)

        # ---- display card ----
        card = QGroupBox()
        g = QGridLayout(card)
        self.lbl_freq = QLabel("--.------ MHz")
        self.lbl_freq.setObjectName("freq")
        ff = QFrame()                                      # raised metal bezel around the recessed readout window
        ff.setObjectName("freqframe")
        fl_ = QVBoxLayout(ff)
        fl_.setContentsMargins(0, 0, 0, 0)
        fl_.addWidget(self.lbl_freq)
        g.addWidget(ff, 0, 0)
        self.lbl_chan = QLabel("Channel -")
        self.lbl_chan.setFont(QFont("Segoe UI", 15))
        g.addWidget(self.lbl_chan, 1, 0)
        chips = QHBoxLayout()
        self.chip_mode, self.chip_power, self.chip_band, self.chip_state = (QLabel("-") for _ in range(4))
        for c in (self.chip_mode, self.chip_power, self.chip_band, self.chip_state):
            c.setObjectName("chip")
            chips.addWidget(c)
        chips.addStretch(1)
        g.addLayout(chips, 2, 0)
        self.smeter = SMeterWidget()                       # analog S meter, to the right of the frequency
        g.addWidget(self.smeter, 0, 1, 3, 1, Qt.AlignCenter)
        g.setColumnStretch(1, 1)
        self.lbl_s = QLabel("S-meter -")
        self.lbl_s.setFont(QFont("Consolas", 12))
        self.lbl_s.setAlignment(Qt.AlignCenter)
        g.addWidget(self.lbl_s, 3, 1)
        self.lbl_meters = QLabel("- V   - A   - °C")
        self.lbl_meters.setFont(QFont("Consolas", 12))
        g.addWidget(self.lbl_meters, 3, 0)
        steprow = QHBoxLayout()
        self.btn_keypad = QPushButton("⌨ Keypad")
        self.btn_keypad.setToolTip("Type a frequency directly")
        self.btn_keypad.clicked.connect(self._open_keypad)
        steprow.addWidget(self.btn_keypad)
        steprow.addSpacing(12)
        steprow.addWidget(QLabel("Wheel / step:"))
        self.step_group = QButtonGroup(self)
        self.step_btns = {}
        for txt, hz in STEPS_HZ:
            b = QPushButton(txt)
            b.setCheckable(True)
            b.setChecked(hz == 1000)
            self.step_group.addButton(b)
            self.step_btns[hz] = b
            steprow.addWidget(b)
        steprow.addStretch(1)
        self.ck_listen = QCheckBox("Listen")
        self.ck_listen.setToolTip("Play the radio's received audio on this PC's speakers")
        self.sl_vol = QSlider(Qt.Horizontal)
        self.sl_vol.setRange(0, 100)
        self.sl_vol.setValue(70)
        self.sl_vol.setFixedWidth(90)
        self.ck_listen.toggled.connect(self._listen_toggled)
        self.sl_vol.valueChanged.connect(lambda v: self.listener and self.listener.set_volume(v / 100.0))
        self.cb_out = QComboBox()
        self.cb_out.setMaximumWidth(200)
        for desc, dev in audio_out.output_devices():
            self.cb_out.addItem(desc, dev)
        saved = self.settings.value("audio_device", "")
        if saved and self.cb_out.findText(saved) >= 0:
            self.cb_out.setCurrentIndex(self.cb_out.findText(saved))
        self.cb_out.setToolTip("Sound device used by Listen")
        self.cb_out.activated.connect(self._out_device_changed)
        self.btn_tone = QPushButton("Test tone")
        self.btn_tone.setToolTip("Play a 1 s tone on the selected device (checks your speakers without the radio)")
        self.btn_tone.clicked.connect(self._test_tone)
        self.lbl_level = QLabel("")
        self.lbl_level.setFont(QFont("Consolas", 10))
        for wd in (self.ck_listen, self.sl_vol, self.cb_out, self.btn_tone, self.lbl_level):
            steprow.addWidget(wd)
        self._level_timer = QTimer(self)
        self._level_timer.setInterval(300)
        self._level_timer.timeout.connect(self._show_level)
        self.listener = None
        g.addLayout(steprow, 4, 0, 1, 2)
        self.knob = TuneKnob()                             # on-screen tuning knob: each click moves one step (the selected one)
        g.addWidget(self.knob, 0, 2, 4, 1, Qt.AlignCenter)
        updown = QHBoxLayout()
        self.btn_down, self.btn_up = QPushButton("▼ Down"), QPushButton("Up ▲")
        for b_, sign in ((self.btn_down, -1), (self.btn_up, 1)):
            b_.setAutoRepeat(True)
            b_.setAutoRepeatDelay(400)
            b_.setAutoRepeatInterval(100)
            b_.setToolTip("One step down / up (hold to repeat) - for fine tuning")
            b_.clicked.connect(lambda _=False, sg=sign: self._wheel_tune(sg))
            updown.addWidget(b_)
        g.addLayout(updown, 4, 2)
        self.knob.stepped.connect(self._wheel_tune)
        for hz_, b_ in self.step_btns.items():
            b_.toggled.connect(lambda on, t=dict(STEPS_HZ_REV)[hz_]: on and self.knob.set_label(t))
        self.knob.set_label(dict(STEPS_HZ_REV)[self._step_hz()])
        self._wheel_acc = 0
        self._pending_hz = None
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.setInterval(60)
        self._wheel_timer.timeout.connect(self._send_pending_freq)
        self.lbl_freq.installEventFilter(self)
        v.addWidget(card)

        self.tabs = QTabWidget()
        v.addWidget(self.tabs, 1)
        self._tab_tune()
        self._tab_receiver()
        self._tab_transmit()
        self._tab_scan()
        self._tab_io()
        self._tab_calls()
        self._tab_scope()
        self.statusBar().showMessage(f"{APP_NAME} v{VERSION} - PTT keys only (no voice audio); tune and PTT ask first")

    def _combo(self, items) -> QComboBox:
        cb = QComboBox()
        cb.addItems([str(i) for i in items])
        return cb

    def _tab_tune(self):
        w_ = QWidget()
        h = QHBoxLayout(w_)
        # channel list: its own "Channels" tab (keeps the Tune tab short)
        chw = QWidget()
        left = QVBoxLayout(chw)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter channels (number, kHz, label)…")
        self.filter.textChanged.connect(self._fill_channels)
        left.addWidget(self.filter)
        self.ch_table = QTableWidget(0, 5)
        self.ch_table.setHorizontalHeaderLabels(["Ch", "Rx kHz", "Mode", "Power", "Label"])
        self.ch_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.ch_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.ch_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.ch_table.cellDoubleClicked.connect(self._on_channel_double)
        left.addWidget(self.ch_table, 1)
        nav = QHBoxLayout()
        self.btn_prev = QPushButton("◀ Channel down")
        self.btn_next = QPushButton("Channel up ▶")
        self.btn_sel = QPushButton("Select highlighted")
        self.btn_prev.clicked.connect(lambda: self._do(lambda: self.op.step_channel(-1)))
        self.btn_next.clicked.connect(lambda: self._do(lambda: self.op.step_channel(+1)))
        self.btn_sel.clicked.connect(self._select_highlighted)
        for b in (self.btn_prev, self.btn_next, self.btn_sel):
            nav.addWidget(b)
        left.addLayout(nav)

        right = QVBoxLayout()
        fs = QGroupBox("Free Scroll (VFO)")
        fl = QGridLayout(fs)
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(3)
        self.spin.setRange(250.0, 30000.0)
        self.spin.setValue(7100.0)
        self.spin.setSuffix(" kHz")
        self.spin.setKeyboardTracking(False)
        self.spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin.setFont(QFont("Consolas", 14))
        fl.addWidget(self.spin, 0, 0, 1, 3)
        fl.addWidget(QLabel("Step: use the buttons under the frequency (also the mouse wheel over it)"), 1, 0, 1, 3)
        for col, (txt, sgn) in enumerate([("▼ Down", -1), ("Go", 0), ("▲ Up", +1)]):
            b = QPushButton(txt)
            b.clicked.connect(lambda _=False, s=sgn: self._free_scroll(s))
            fl.addWidget(b, 2, col)
        self.lbl_fs = QLabel("Receive tuning only. Free Scroll never transmits from this app.")
        self.lbl_fs.setWordWrap(True)
        fl.addWidget(self.lbl_fs, 3, 0, 1, 3)
        right.addWidget(fs)

        bg = QGroupBox("Bands - calling frequency")
        bl = QGridLayout(bg)
        self.band_btns = []
        for i, (lab, khz, mode) in enumerate(CALLING_FREQS):
            b = QPushButton(lab)
            b.setCheckable(True)
            self.band_btns.append(b)
            b.setToolTip(f"{khz / 1000:.3f} MHz {mode}")
            b.clicked.connect(lambda _=False, k=khz, m=mode: (self._do(lambda: self.op.go_calling(k, m)), QTimer.singleShot(400, lambda: self.op and self.on_changed(["*"]))))
            bl.addWidget(b, i // 5, i % 5)
        right.addWidget(bg)

        mg = QGroupBox("Mode (current channel, temporary)")
        ml = QHBoxLayout(mg)
        self.mode_group = QButtonGroup(self)
        self.mode_btns = {}
        for m in MODES:
            b = QPushButton(m)
            b.setCheckable(True)
            self.mode_group.addButton(b)
            b.clicked.connect(lambda _=False, m=m: self._do(lambda: self.op.set_mode(w.MODE_CODES[m])))
            ml.addWidget(b)
            if m == "CF":
                b.setToolTip("CF = Custom Filter (your own receive filter shape)")
            self.mode_btns[m] = b
        right.addWidget(mg)

        tg = QGroupBox("Antenna tuner")
        tl = QGridLayout(tg)
        self.btn_tune = QPushButton("ATU Tune…")
        self.btn_tune.setObjectName("danger")
        self.btn_tune.setToolTip("TRANSMITS a carrier - asks for confirmation first")
        self.btn_tune.clicked.connect(self._tune)
        tl.addWidget(self.btn_tune, 0, 0)                  # one third of the row: the same width as Down / Go / Up
        warn_tune = QLabel("TRANSMITS a carrier (asks first)")
        warn_tune.setStyleSheet("color:#e0b04a")
        tl.addWidget(warn_tune, 0, 1, 1, 2)
        for c_ in range(3):
            tl.setColumnStretch(c_, 1)
        right.addWidget(tg)
        right.addStretch(1)
        h.addLayout(right, 2)
        self.tabs.addTab(w_, "Tune")
        self.tabs.addTab(chw, "Channels")

    def _tab_receiver(self):
        w_ = QWidget()
        g = QGridLayout(w_)
        mu = QGroupBox("Mute")
        ml = QGridLayout(mu)
        self.btn_mute = QPushButton("Mute")
        self.btn_mute.setCheckable(True)
        self.btn_mute.clicked.connect(lambda: self._do(self.op.toggle_mute))
        ml.addWidget(self.btn_mute, 0, 0, 1, 2)
        self.cb_mtype = self._combo(MUTE_TYPES.values())
        self.cb_msens = self._combo(LEVELS3)
        self.cb_mssl = self._combo(LEVELS3)
        for r, (lab, cb) in enumerate([("Type", self.cb_mtype), ("Voice sensitivity", self.cb_msens), ("Signal-strength level", self.cb_mssl)], 1):
            ml.addWidget(QLabel(lab), r, 0)
            ml.addWidget(cb, r, 1)
        self.cb_mtype.activated.connect(lambda i: self._do(lambda: self.op.set_mute_type(i + 1)))
        self.cb_msens.activated.connect(lambda i: self._do(lambda: self.op.set_mute_sensitivity(i)))
        self.cb_mssl.activated.connect(lambda i: self._do(lambda: self.op.set_ssl_level(i)))
        g.addWidget(mu, 0, 0)

        nr = QGroupBox("Noise reduction")
        nl = QHBoxLayout(nr)
        self.nr_group = QButtonGroup(self)
        self.nr_btns = []
        for i, name in enumerate(NR_LEVELS):
            b = QRadioButton(name)
            self.nr_group.addButton(b, i)
            b.clicked.connect(lambda _=False, i=i: self._do(lambda: self.op.set_nr(i)))
            nl.addWidget(b)
            self.nr_btns.append(b)
        g.addWidget(nr, 0, 1)

        rf = QGroupBox("Receiver")
        rl = QGridLayout(rf)
        self.ck_nb = QCheckBox("Noise blanker")
        self.ck_pre = QCheckBox("Rx preamp (+5 dB)")
        self.ck_agc = QCheckBox("AGC hang")
        self.ck_bcf = QCheckBox("Broadcast filter")
        self.ck_nb.clicked.connect(lambda c: self._do(lambda: self.op.set_noise_blanker(c)))
        self.ck_pre.clicked.connect(lambda c: self._do(lambda: self.op.set_preamp(c)))
        self.ck_agc.clicked.connect(lambda c: self._do(lambda: self.op.set_agc_hang(c)))
        self.ck_bcf.clicked.connect(lambda c: self._do(lambda: self.op.set_broadcast_filter(c)))
        for i, c in enumerate((self.ck_nb, self.ck_pre, self.ck_agc, self.ck_bcf)):
            rl.addWidget(c, i // 2, i % 2)
        self.cb_bw = self._combo(AUDIO_BW)
        self.cb_bw.activated.connect(lambda i: self._do(lambda: self.op.set_audio_bandwidth(i)))
        rl.addWidget(QLabel("Audio bandwidth"), 2, 0)
        rl.addWidget(self.cb_bw, 2, 1)
        g.addWidget(rf, 1, 0)

        dv = QGroupBox("Digital voice")
        dl = QVBoxLayout(dv)
        self.btn_enc = QPushButton("Encoding")
        self.btn_enc.setCheckable(True)
        self.btn_enc.clicked.connect(lambda: self._do(self.op.toggle_encoding))
        dl.addWidget(self.btn_enc)
        dl.addWidget(QLabel("Switches the radio into Digital mode (needs the DV/SDV module)."))
        g.addWidget(dv, 1, 1)
        g.setRowStretch(2, 1)
        self.tabs.addTab(w_, "Receiver")

    def _tab_transmit(self):
        w_ = QWidget()
        v = QVBoxLayout(w_)
        gb = QGroupBox("Transmit settings")
        g = QGridLayout(gb)
        self.cb_txp = self._combo(TX_POWERS)
        self.cb_txt = self._combo(TX_TIMEOUTS)
        self.ck_beep = QCheckBox("Tx-over beep (short tone when you release PTT)")
        self.cb_txp.activated.connect(lambda i: self._do(lambda: self.op.set_tx_power(i)))
        self.cb_txt.activated.connect(lambda i: self._do(lambda: self.op.set_tx_timeout(i)))
        self.ck_beep.clicked.connect(lambda c: self._do(lambda: self.op.set_over_beep(c)))
        g.addWidget(QLabel("Global Tx power level"), 0, 0)
        g.addWidget(self.cb_txp, 0, 1)
        g.addWidget(QLabel("Tx timeout"), 1, 0)
        g.addWidget(self.cb_txt, 1, 1)
        g.addWidget(self.ck_beep, 2, 0, 1, 2)
        v.addWidget(gb)
        pg = QGroupBox("PTT - keys the transmitter")
        pl = QVBoxLayout(pg)
        self.ck_ptt_ok = QCheckBox("I confirm a dummy load or a suitable antenna is connected and the frequency is clear")
        self.btn_ptt = QPushButton("HOLD TO TRANSMIT")
        self.btn_ptt.setObjectName("danger")
        self.btn_ptt.setEnabled(False)
        self.ck_ptt_ok.toggled.connect(self.btn_ptt.setEnabled)
        self.btn_ptt.pressed.connect(self._ptt_down)
        self.btn_ptt.released.connect(self._ptt_up)
        pl.addWidget(self.ck_ptt_ok)
        pl.addWidget(self.btn_ptt)
        v.addWidget(pg)
        note = QLabel("This app sends no voice audio (that needs a live audio stream): PTT keys the transmitter only, so SSB stays "
                      "silent and AM gives a carrier. The radio is un-keyed when you let go, when the window closes or after "
                      "30 seconds. Use the radio's microphone or handset for voice.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#e0b04a")
        v.addWidget(note)
        self.lbl_tx = QLabel("")
        self.lbl_tx.setFont(QFont("Consolas", 12))
        v.addWidget(self.lbl_tx)
        v.addStretch(1)
        self.tabs.addTab(w_, "Transmit")

    def _tab_scope(self):
        w_ = QWidget()
        v = QVBoxLayout(w_)
        self.scope = ScopeWidget()
        self.scope.on_hover = self._scope_hover
        v.addWidget(self.scope, 1)
        row = QHBoxLayout()
        self.btn_scope_pause = QPushButton("Pause")
        self.btn_scope_pause.setCheckable(True)
        self.btn_scope_pause.toggled.connect(lambda on: setattr(self.scope, "paused", on))
        self.cb_range = self._combo(["30 dB", "40 dB", "50 dB", "60 dB", "70 dB"])
        self.cb_range.setCurrentIndex(2)
        self.cb_range.activated.connect(lambda i: setattr(self.scope, "range_db", 30.0 + 10 * i))
        row.addWidget(self.btn_scope_pause)
        row.addWidget(QLabel("Range"))
        row.addWidget(self.cb_range)
        self.lbl_scope = QLabel("")
        self.lbl_scope.setFont(QFont("Consolas", 12))
        row.addWidget(self.lbl_scope, 1)
        v.addLayout(row)
        note = QLabel("Audio spectrum of the received signal (0-4 kHz around the dial frequency), not an RF panadapter: the radio streams "
                      "only its demodulated audio. If the radio is muted the audio stops. Hover for the RF frequency under the pointer.")
        note.setWordWrap(True)
        v.addWidget(note)
        self.tabs.addTab(w_, "Scope")
        self._scope_timer = QTimer(self)
        self._scope_timer.setInterval(40)
        self._scope_timer.timeout.connect(self.scope.pump)
        self.tabs.currentChanged.connect(self._scope_tab_changed)

    def _scope_tab_changed(self, i: int):
        on = self.tabs.widget(i) is self.scope.parentWidget() and self.op is not None
        self._scope_active(on)

    def _scope_active(self, on: bool):
        self._scope_on = on and self.op is not None
        if self._scope_on:
            self.scope.clear()
            self._scope_timer.start()
        else:
            self._scope_timer.stop()
        self._audio_update()

    def _out_device_changed(self, i: int):
        self.settings.setValue("audio_device", self.cb_out.currentText())
        was = self.ck_listen.isChecked()
        if self.listener:
            self.listener.stop()
            self.listener = None
        if was:
            self._listen_toggled(True)

    def _test_tone(self):
        if self.listener is None:
            self.listener = audio_out.make_listener(self.cb_out.currentData())
            if self.listener is None:
                self.statusBar().showMessage("No audio output device available.", 6000)
                return
        if not self.listener.running:
            self.listener.set_volume(self.sl_vol.value() / 100.0)
            self.listener.start()
            QTimer.singleShot(1800, lambda: self.listener and not self.ck_listen.isChecked() and self.listener.stop())
        self.listener.test_tone()

    def _show_level(self):
        L = self.listener
        if self.ck_listen.isChecked() and L and L.running:
            self.lbl_level.setText(f"audio {L.level_db:4.0f} dBFS")
        else:
            self.lbl_level.setText("")

    def _listen_toggled(self, on: bool):
        if on:
            self._level_timer.start()
        else:
            self._level_timer.stop()
            self.lbl_level.setText("")
        if on and self.listener is None:
            self.listener = audio_out.make_listener(self.cb_out.currentData())
            if self.listener is None:
                self.statusBar().showMessage("No audio output device available.", 6000)
                self._set(self.ck_listen, lambda: self.ck_listen.setChecked(False))
                return
        if self.listener:
            self.listener.set_volume(self.sl_vol.value() / 100.0)
            self.listener.start() if on else self.listener.stop()
        self._audio_update()

    def _audio_feed(self, pcm: bytes):                    # background thread: one stream, two consumers
        if getattr(self, "_scope_on", False):
            self.scope.feed(pcm)
        if self.listener and self.ck_listen.isChecked():
            self.listener.feed(pcm)

    def _audio_update(self):
        """The radio's audio stream runs only while something needs it (Scope tab open and/or Listen ticked)."""
        if not self.op or not self.link:
            return
        want = getattr(self, "_scope_on", False) or self.ck_listen.isChecked()
        try:
            if want:
                self.link.start_audio(self._audio_feed)
            else:
                self.link.stop_audio()
        except (OSError, LinkError) as e:
            self.statusBar().showMessage(f"Audio stream not started: {e}", 6000)

    def _scope_hover(self, hz):
        if hz is None or not self.op or self.op.state.freq_hz is None:
            self.lbl_scope.setText("")
            return
        mode = w.CODE_MODES.get(self.op.state.mode, "USB")
        rf = audio_to_rf_hz(self.op.state.freq_hz, hz, mode)
        self.lbl_scope.setText(f"audio {hz:6.0f} Hz   RF {rf / 1000:,.3f} kHz")

    def _tab_calls(self):
        w_ = QWidget()
        v = QVBoxLayout(w_)
        gb = QGroupBox("Call")
        g = QGridLayout(gb)
        self.cb_call = QComboBox()
        self.cb_call.addItems(["Selcall", "Beacon", "Telcall", "Pagecall", "Status call", "GPS request"])
        self.cb_contact = QComboBox()
        self.cb_contact.activated.connect(self._pick_contact)
        self.ed_id = QLineEdit()
        self.ed_id.setPlaceholderText("selcall ID (4-6 digits)")
        self.ed_id.setMaxLength(6)
        self.ed_text = QLineEdit()
        self.ed_text.setMaxLength(32)
        self.cb_call.currentTextChanged.connect(self._call_kind_changed)
        for r, (lab, wd) in enumerate([("Call type", self.cb_call), ("Contact", self.cb_contact), ("Selcall ID", self.ed_id),
                                       ("", self.ed_text)]):
            g.addWidget(QLabel(lab), r, 0)
            g.addWidget(wd, r, 1)
        self.lbl_text = g.itemAtPosition(3, 0).widget()
        self.ck_call_ok = QCheckBox("I confirm a dummy load or a suitable antenna is connected and the frequency is clear")
        self.btn_call = QPushButton("PLACE CALL  (TRANSMITS)")
        self.btn_call.setObjectName("danger")
        self.btn_call.setEnabled(False)
        self.ck_call_ok.toggled.connect(self.btn_call.setEnabled)
        self.btn_call.clicked.connect(self._place_call)
        self.btn_hang = QPushButton("Hang up")
        self.btn_hang.clicked.connect(self._hang_up)
        g.addWidget(self.ck_call_ok, 4, 0, 1, 2)
        g.addWidget(self.btn_call, 5, 0, 1, 2)
        g.addWidget(self.btn_hang, 6, 0, 1, 2)
        v.addWidget(gb)
        self.lbl_call = QLabel("")
        v.addWidget(self.lbl_call)
        note = QLabel("Every call transmits for about ten seconds on the current channel. The radio ends the call by itself; Hang up "
                      "sends a hang-up to the selected ID. Calls are sent with the radio's own settings (selcall self-ID, power). Group calls: an ID ending in 0 calls a whole group (6800 = every 68xx radio, 6830 = every 683x; the radio must have group/all-call enabled).")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch(1)
        self.tabs.addTab(w_, "Calls")
        self._call_kind_changed("Selcall")

    def _call_kind_changed(self, kind: str):
        need = kind in ("Telcall", "Pagecall")
        self.ed_text.setVisible(need)
        self.lbl_text.setVisible(need)
        self.lbl_text.setText("Phone number" if kind == "Telcall" else "Message")
        self.ed_text.setPlaceholderText("digits (up to 14)" if kind == "Telcall" else "up to 32 characters")

    def _pick_contact(self, i: int):
        if i >= 1 and self.op:
            self.ed_id.setText(str(self.op.contacts[i - 1]["id"]))

    def _call_id(self) -> int:
        t = self.ed_id.text().strip()
        if not t.isdigit():
            raise ValueError("enter the selcall ID (digits)")
        return int(t)

    def _place_call(self):
        kind = self.cb_call.currentText()
        self._do(lambda: self.op.place_call(kind, self._call_id(), self.ed_text.text(), confirmed=self.ck_call_ok.isChecked()))

    def _hang_up(self):
        self._do(lambda: self.op.place_call("Hang-up", self._call_id(), confirmed=self.ck_call_ok.isChecked()))

    def _tab_scan(self):
        w_ = QWidget()
        v = QVBoxLayout(w_)
        gb = QGroupBox("Scan")
        g = QGridLayout(gb)
        self.btn_scan = QPushButton("Start scan")
        self.btn_scan.setCheckable(True)
        self.btn_scan.clicked.connect(self._toggle_scan)
        g.addWidget(self.btn_scan, 0, 0, 1, 2)
        self.cb_table = QComboBox()
        self.cb_rate = self._combo([f"{m} ms" for m in SCAN_RATES_MS])
        self.cb_dwell = self._combo([f"{s} s" for s in SCAN_DWELL_S])
        self.cb_resume = self._combo(SCAN_RESUME)
        rows = [("Scan table", self.cb_table), ("Scan rate", self.cb_rate), ("Dwell time", self.cb_dwell), ("Resume time", self.cb_resume)]
        for r, (lab, cb) in enumerate(rows, 1):
            g.addWidget(QLabel(lab), r, 0)
            g.addWidget(cb, r, 1)
        self.cb_table.activated.connect(self._on_table)
        self.cb_rate.activated.connect(lambda i: self._do(lambda: self.op.set_scan_rate(i)))
        self.cb_dwell.activated.connect(lambda i: self._do(lambda: self.op.set_scan_dwell(i)))
        self.cb_resume.activated.connect(lambda i: self._do(lambda: self.op.set_scan_resume(i)))
        v.addWidget(gb)
        self.lbl_scan = QLabel("")
        v.addWidget(self.lbl_scan)
        note = QLabel("Scanning retunes the receiver through the selected scan table (receive only). Stop it to return "
                      "to the channel you were on.")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch(1)
        self.tabs.addTab(w_, "Scan")

    def _tab_io(self):
        w_ = QWidget()
        v = QVBoxLayout(w_)
        gb = QGroupBox("Antennas")
        g = QGridLayout(gb)
        self.cb_ant1 = QComboBox()
        self.cb_ant1.addItems(list(ANT1_TYPES.values()))
        self.cb_ant2 = QComboBox()
        self.cb_ant2.addItems(list(ANT2_TYPES.values()))
        self.cb_ant1.activated.connect(lambda i: self._do(lambda: self.op.set_ant1(list(ANT1_TYPES)[i])))
        self.cb_ant2.activated.connect(lambda i: self._do(lambda: self.op.set_ant2(list(ANT2_TYPES)[i])))
        g.addWidget(QLabel("Antenna 1 type"), 0, 0)
        g.addWidget(self.cb_ant1, 0, 1)
        g.addWidget(QLabel("Antenna 2 type"), 1, 0)
        g.addWidget(self.cb_ant2, 1, 1)
        v.addWidget(gb)
        gb = QGroupBox("Audio, serial and alarm")
        g = QGridLayout(gb)
        self.cb_line = self._combo(LINE_AUDIO)
        self.cb_alarm = self._combo(ALARM_MODES)
        self.cb_dv = QComboBox()
        self.cb_dv.addItems(list(DV_BAUDS.values()))
        self.cb_temp = self._combo(TEMP_UNITS)
        self.ck_rec = QCheckBox("Audio recording")
        self.ck_async = QCheckBox("Serial asynchronous indications")
        self.cb_line.activated.connect(lambda i: self._do(lambda: self.op.set_line_audio(i)))
        self.cb_alarm.activated.connect(lambda i: self._do(lambda: self.op.set_alarm(i)))
        self.cb_dv.activated.connect(lambda i: self._do(lambda: self.op.set_dv_baud(list(DV_BAUDS)[i])))
        self.cb_temp.activated.connect(lambda i: self._do(lambda: self.op.set_temp_unit(i)))
        self.ck_rec.clicked.connect(lambda c: self._do(lambda: self.op.set_recording(c)))
        self.ck_async.clicked.connect(lambda c: self._do(lambda: self.op.set_serial_async(c)))
        rows = [("Line audio", self.cb_line), ("External alarm", self.cb_alarm), ("DV baud rate", self.cb_dv),
                ("Temperature unit", self.cb_temp)]
        for r, (lab, wd) in enumerate(rows):
            g.addWidget(QLabel(lab), r, 0)
            g.addWidget(wd, r, 1)
        g.addWidget(self.ck_rec, 4, 0, 1, 2)
        g.addWidget(self.ck_async, 5, 0, 1, 2)
        v.addWidget(gb)
        gb = QGroupBox("System")
        sl = QVBoxLayout(gb)
        self.lbl_sys = QLabel("")
        sl.addWidget(self.lbl_sys)
        v.addWidget(gb)
        note = QLabel("Not editable here: date/time, network and serial connection settings, Rx/Tx configuration, security.")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch(1)
        self.tabs.addTab(w_, "I/O && System")

    # ---- connection ----------------------------------------------------------------------------------
    def _enable(self, on: bool):
        for i in range(self.tabs.count()):
            self.tabs.widget(i).setEnabled(on)
        self.btn_connect.setText("Disconnect" if on else "Connect")

    def toggle_connect(self):
        if self.link and self.link.connected:
            self._scope_timer.stop()
            if self.listener:
                self.listener.stop()
            self._set(self.ck_listen, lambda: self.ck_listen.setChecked(False))
            self.link.close()
            self.link = self.op = None
            self.status.setText("Not connected")
            self._enable(False)
            return
        host = self.host.text().strip()
        if not host:
            self.statusBar().showMessage("Type the radio's IP address first (Settings, Network on the radio shows it).", 8000)
            return
        self.settings.setValue("host", host)
        link = RadioLink(host, self.status_port, self.ping_port)

        def work():
            link.connect()
            op = Operator(link, lambda names: self.bridge.changed.emit(list(names)))
            op.load()
            return op

        def done(op):
            self.link, self.op = link, op
            self.status.setText(f"Connected: {op.state.serial}  ({op.state.firmware})")
            self._fill_channels()
            self._fill_tables()
            self.on_changed(["*"])
            self._enable(True)
            self.btn_connect.setEnabled(True)

        def failed(msg):
            link.close()
            self.btn_connect.setEnabled(True)
            QMessageBox.warning(self, APP_NAME, f"{msg}\n\nIs the official Remote Control app still open? The radio allows one client at a time.")

        self.btn_connect.setEnabled(False)
        self.job = Job(work)
        self.job.done.connect(done)
        self.job.failed.connect(failed)
        self.job.start()

    # ---- helpers -------------------------------------------------------------------------------------
    def _do(self, fn: Callable[[], None]):
        """Run one control action; show errors in the status bar and re-sync the widgets shortly after."""
        if not self.op:
            return
        try:
            fn()
        except (LinkError, ValueError, PermissionError) as e:
            self.statusBar().showMessage(f"Not done: {e}", 6000)
        QTimer.singleShot(400, lambda: self.on_changed(["*"]))

    def _fill_channels(self):
        if not self.op:
            return
        q = self.filter.text().strip().lower()
        self.ch_table.setRowCount(0)
        for c in self.op.channels:
            row = [str(c["number"]), f"{c['rx_hz'] / 1000:.3f}", w.CODE_MODES.get(c["mode"], "?"),
                   ["10 W", "30 W", "100 W"][c["power_idx"]] if c["power_idx"] < 3 else "?", self.op.labels.get(c["label"], "")]
            if q and not any(q in x.lower() for x in row):
                continue
            r = self.ch_table.rowCount()
            self.ch_table.insertRow(r)
            for i, x in enumerate(row):
                self.ch_table.setItem(r, i, QTableWidgetItem(x))

    def _fill_tables(self):
        self.cb_table.clear()
        self.cb_table.addItem("(none selected)")
        for s in self.op.scan_tables:
            self.cb_table.addItem(f"{s['alias']}  ({len(s['channels'])} ch)")

    def _on_channel_double(self, row, _col):
        self._do(lambda: self.op.select_channel(int(self.ch_table.item(row, 0).text())))

    def _select_highlighted(self):
        rows = self.ch_table.selectionModel().selectedRows()
        if rows:
            self._on_channel_double(rows[0].row(), 0)

    def _free_scroll(self, sign: int):
        cur = round(self.spin.value() * 1000)
        hz = cur + sign * self._step_hz()
        hz = max(250_000, min(30_000_000, hz))
        self.spin.setValue(hz / 1000.0)
        self._do(lambda: self.op.set_frequency(hz))

    def _step_hz(self) -> int:
        return next((hz for hz, b in self.step_btns.items() if b.isChecked()), 1000)

    def _open_keypad(self):
        if not self.op:
            return
        dlg = KeypadDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.hz:
            self._set(self.spin, lambda: self.spin.setValue(dlg.hz / 1000.0))
            self._do(lambda: self.op.set_frequency(dlg.hz))

    def eventFilter(self, obj, ev):
        if obj is self.lbl_freq and ev.type() == QEvent.Wheel:
            self._wheel_acc += ev.angleDelta().y()
            notches = int(self._wheel_acc / 120)
            if notches:
                self._wheel_acc -= notches * 120
                self._wheel_tune(notches)
            return True
        return super().eventFilter(obj, ev)

    def _wheel_tune(self, notches: int):
        """Scroll wheel over the frequency: +/- one step per notch; sends are batched (60 ms) so fast spinning stays smooth."""
        if not self.op:
            return
        base = self._pending_hz if self._pending_hz is not None else self.op.state.freq_hz
        if base is None:
            return
        hz = max(250_000, min(30_000_000, base + notches * self._step_hz()))
        self._pending_hz = hz
        self.lbl_freq.setText(f"{hz / 1e6:.6f} MHz")
        self._wheel_timer.start()

    def _send_pending_freq(self):
        hz, self._pending_hz = self._pending_hz, None
        if hz is not None and self.op:
            self._set(self.spin, lambda: self.spin.setValue(hz / 1000.0))
            self._do(lambda: self.op.set_frequency(hz))

    def _ptt_down(self):
        if not self.op:
            return
        try:
            self.op.ptt_press(confirmed=self.ck_ptt_ok.isChecked())
        except (LinkError, PermissionError) as e:
            self.statusBar().showMessage(f"Not done: {e}", 6000)

    def _ptt_up(self):
        if self.op:
            self.op.ptt_release()

    def _toggle_scan(self):
        on = self.btn_scan.isChecked()
        if on and self.op.state.scan_table in (None, 255):
            self.btn_scan.setChecked(False)
            self.statusBar().showMessage("Choose a scan table first (Scan tab).", 6000)
            return
        c = self.op.channel_info()
        if on and (c is None or self.op.state.freq_hz != c["rx_hz"]):
            self.btn_scan.setChecked(False)
            self.statusBar().showMessage("Scan only works from a channel: select a channel first (Free Scroll scans run away).", 8000)
            return
        self._do(lambda: self.op.set_scan(on))

    def _on_table(self, i: int):
        if i >= 1:
            self._do(lambda: self.op.set_scan_table(self.op.scan_tables[i - 1]["index"]))

    def _tune(self):
        ans = QMessageBox.warning(
            self, "ATU tune transmits",
            "The antenna tuner needs RF: pressing OK makes the radio TRANSMIT a carrier at the channel's power for several "
            "seconds.\n\nOnly continue with a suitable antenna or dummy load connected and a clear frequency.\n\nTransmit now?",
            QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel)
        if ans == QMessageBox.Ok:
            self._do(lambda: self.op.tune(confirmed=True))

    # ---- state -> widgets ----------------------------------------------------------------------------
    def _set(self, widget, fn):
        widget.blockSignals(True)
        fn()
        widget.blockSignals(False)

    def on_changed(self, names: List[str]):
        if not self.op:
            return
        s = self.op.state
        if s.freq_hz is not None:
            self.lbl_freq.setText(f"{s.freq_hz / 1e6:.6f} MHz")
            k = s.freq_hz / 1000.0
            bi = next((i for i, (lo, hi) in enumerate(HAM_BANDS_KHZ) if lo <= k <= hi), -1)
            self.chip_band.setText(("Band " + CALLING_FREQS[bi][0]) if bi >= 0 else "outside amateur bands")
            if "freq_hz" in names or "*" in names:
                self._set(self.spin, lambda: self.spin.setValue(s.freq_hz / 1000.0))
        c = self.op.channel_info()
        label = self.op.labels.get(c["label"], "") if c else ""
        self.lbl_chan.setText((f"Channel {s.channel}" + (f"  ·  {label}" if label else "")) if s.channel is not None and c and s.freq_hz == c["rx_hz"] else "Free Scroll")
        if s.freq_hz is not None:                                   # highlight the band the radio is on
            k = s.freq_hz / 1000.0
            idx = next((i for i, (lo, hi) in enumerate(HAM_BANDS_KHZ) if lo <= k <= hi), -1)
            for i, b in enumerate(self.band_btns):
                if b.isChecked() != (i == idx):
                    self._set(b, lambda b=b, on=(i == idx): b.setChecked(on))
        if s.mode is not None:
            m = w.CODE_MODES.get(s.mode, "?")
            self.chip_mode.setText(m)
            if m in self.mode_btns:
                self._set(self.mode_btns[m], lambda: self.mode_btns[m].setChecked(True))
        if s.tx_power is not None and 0 <= s.tx_power < 3:
            self.chip_power.setText("Tx power " + ["10 W", "30 W", "100 W"][s.tx_power])
        bits = []
        if s.mute:
            bits.append("MUTE")
        if s.scanning:
            bits.append("SCANNING")
        self.chip_state.setText(" · ".join(bits) if bits else "Rx")
        if s.dbm is not None:
            self.smeter.set_dbm(s.dbm)
            self.lbl_s.setText(s_text(s.dbm))
        if s.supply_v is not None:
            self.lbl_meters.setText(f"{s.supply_v:4.1f} V (Rx)   {s.current_a:4.2f} A   {s.temp_c} °C   Tx {s.tx_v:.1f} V")
            self.lbl_tx.setText(f"Supply {s.supply_v:.1f} V   current {s.current_a:.2f} A   temperature {s.temp_c} °C")
        if s.in_call and not s.transmitting:
            self.chip_state.setText("IN CALL")
        if s.transmitting:
            self.chip_state.setText("TRANSMITTING" + (f"  {s.power_w} W" if s.power_w else ""))
        # receiver tab
        if s.mute is not None:
            self._set(self.btn_mute, lambda: self.btn_mute.setChecked(bool(s.mute)))
            self.btn_mute.setText("Mute: ON" if s.mute else "Mute: off")
        if s.mute_type in MUTE_TYPES:
            self._set(self.cb_mtype, lambda: self.cb_mtype.setCurrentIndex(s.mute_type - 1))
        for cb, val in ((self.cb_msens, s.mute_sens), (self.cb_mssl, s.ssl_level), (self.cb_bw, s.bw), (self.cb_txp, s.tx_power),
                        (self.cb_txt, s.tx_timeout), (self.cb_rate, s.scan_rate), (self.cb_dwell, s.scan_dwell),
                        (self.cb_resume, s.scan_resume)):
            if val is not None and 0 <= val < cb.count():
                self._set(cb, lambda cb=cb, val=val: cb.setCurrentIndex(val))
        if s.nr is not None and 0 <= s.nr < 4:
            self._set(self.nr_btns[s.nr], lambda: self.nr_btns[s.nr].setChecked(True))
        for ck, val in ((self.ck_nb, s.nb), (self.ck_pre, s.preamp), (self.ck_agc, s.agc_hang), (self.ck_bcf, s.bcf), (self.ck_beep, s.over_beep)):
            if val is not None:
                self._set(ck, lambda ck=ck, val=val: ck.setChecked(bool(val)))
        if s.encoding is not None:
            self._set(self.btn_enc, lambda: self.btn_enc.setChecked(bool(s.encoding)))
            self.btn_enc.setText("Encoding: ON (Digital)" if s.encoding else "Encoding: off")
        # scan tab
        if s.scanning is not None:
            self._set(self.btn_scan, lambda: self.btn_scan.setChecked(bool(s.scanning)))
            self.btn_scan.setText("Stop scan" if s.scanning else "Start scan")
        if s.scan_table is not None:
            idxs = [t["index"] for t in self.op.scan_tables]
            pos = idxs.index(s.scan_table) + 1 if s.scan_table in idxs else 0
            self._set(self.cb_table, lambda: self.cb_table.setCurrentIndex(pos))
            self.lbl_scan.setText("" if pos else "No scan table selected - choose one to scan.")
        # calls tab
        if "*" in names and self.cb_contact.count() == 0 or len(self.op.contacts) + 1 != self.cb_contact.count():
            self.cb_contact.clear()
            self.cb_contact.addItem("(type an ID)")
            for c in self.op.contacts:
                self.cb_contact.addItem(f"{c['id']}  {c['first']} {c['surname']}".rstrip())
        self.lbl_call.setText("CALL IN PROGRESS" if s.in_call else "")
        # I/O tab
        for cb, table, val in ((self.cb_ant1, ANT1_TYPES, s.ant1), (self.cb_ant2, ANT2_TYPES, s.ant2),
                               (self.cb_dv, DV_BAUDS, s.dv_baud)):
            if val in table:
                self._set(cb, lambda cb=cb, table=table, val=val: cb.setCurrentIndex(list(table).index(val)))
        for cb, val in ((self.cb_line, s.line_audio), (self.cb_alarm, s.alarm), (self.cb_temp, s.temp_unit)):
            if val is not None and 0 <= val < cb.count():
                self._set(cb, lambda cb=cb, val=val: cb.setCurrentIndex(val))
        for ck, val in ((self.ck_rec, s.recording), (self.ck_async, s.serial_async)):
            if val is not None:
                self._set(ck, lambda ck=ck, val=val: ck.setChecked(bool(val)))
        self.lbl_sys.setText(f"Serial {s.serial}    Firmware {s.firmware}")

    def _update_found(self, version: str, url: str):
        self._update_url = url
        self.btn_update.setText(f"UPDATE v{version} AVAILABLE")
        self.btn_update.show()

    def closeEvent(self, e):
        if self.link:
            self.link.close()
        super().closeEvent(e)


def resource_path(name: str) -> str:
    """A bundled data file (icon.png): next to main.py when run from source, inside the exe's temp folder when frozen."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def hide_console():
    """Started with python.exe (needed: the firewall only allows it to receive the radio's UDP audio) a console window appears; hide it."""
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)
        except Exception:
            pass


def main():
    hide_console()
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(resource_path("icon.png")))
    app.setStyleSheet(STYLE)
    win = MainWindow(int(os.environ.get("BARRETT_STATUS_PORT", 55556)), int(os.environ.get("BARRETT_PING_PORT", 55558)))
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
