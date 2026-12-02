# Barrett 4050 Operator

A free Windows control panel for the **Barrett 4050 HF SDR transceiver** over your network. **[Website and screenshots](https://lrizio.github.io/Barrett4050Operator/)** ·
**[Download for Windows](https://github.com/lrizio/Barrett4050Operator/releases/latest)** · [Disclaimer](DISCLAIMER.md) · MIT licence

It does what the radio's own front panel does and a few things more: tune with a keypad, step buttons, the mouse wheel or an on-screen **tuning knob**, band calling-frequency
buttons, receiver controls, scanning, calls (Beacon, Selcall, Telcall, Pagecall, status, GPS request, hang-up), an analog **S meter**, an **audio spectrum and
waterfall** of what the radio is receiving, and **Listen** (the radio's received audio on your PC speakers). It talks to the radio directly over
Ethernet or WiFi with the same protocol as the official *Barrett 4000 Series HF Remote Control* app, which it replaces (the radio accepts one control
client at a time).

![Barrett 4050 Operator](docs/screenshot.png)

**Unofficial.** This is an independent hobby project, not made or endorsed by Barrett Communications. The radio's network protocol was worked out by
observing the official app, and only one radio (a 4050 with firmware 1.10.4) has been tried. **It can transmit** (PTT, antenna-tuner TUNE, calls):
read the [disclaimer](DISCLAIMER.md) and use a dummy load while you try things out.

## Running

* Download `Barrett4050Operator-0.12.0-windows.zip` from the [latest release](https://github.com/lrizio/Barrett4050Operator/releases/latest), unzip, run
  `Barrett4050Operator.exe` (not code-signed, so Windows SmartScreen may warn: *More info*, then *Run anyway*). Windows will ask once to allow network
  access: allow it, the radio's audio stream needs it.
* From source: `pip install -r requirements.txt`, then `python main.py`. (Run it with `python.exe`, not `pythonw.exe`, or Windows Firewall blocks the audio.)
* Close the official Remote Control app, type the radio's IP address (Settings, Network on the radio shows it) and press **Connect**.

The **Barrett 4050 Operator User Guide.pdf** is in the download zip.

## Safety

* No voice audio is sent to the radio. **PTT** only keys the transmitter (SSB stays silent, AM gives a carrier) behind a confirmation tick, with a 30 second
  watchdog. **ATU Tune** and every **call** transmit and ask for confirmation first.
* Every write the program can send is on a fixed allow-list; programming, ALE, security, zeroise and similar are refused before anything leaves the PC.

## Network use and privacy

No telemetry, no server of its own. The only internet request is an optional update check at start-up (one small request to GitHub's public "latest
release" record; GitHub sees your IP address). Untick **Check for updates** at the top of the window to turn it off. Settings are kept in the Windows
registry for the current user (`HKCU\Software\HamProjects\Barrett4050Operator`). The radio itself is contacted on TCP ports 55556 and 55558 and sends
its audio to a UDP port the program opens.

## Licence

MIT, see [LICENSE](LICENSE).
