# Disclaimer

Barrett 4050 Operator is a free, non-commercial hobby project written by an amateur radio operator for other radio users. By downloading, installing or
using it you accept the terms below. If you do not accept them, do not use the software.

## No warranty

The software and its documentation are provided **"as is" and "as available"**, without warranty of any kind, express or implied, including fitness for
a particular purpose, accuracy, reliability, availability or non-infringement. The full terms are in the [MIT License](LICENSE).

## Limitation of liability

To the maximum extent permitted by law, the author and contributors are not liable for any direct, indirect, incidental, special, consequential or
other loss or damage arising from the use of, or inability to use, the software. This includes loss of data or radio settings, damage to the
transceiver, antennas, tuners, amplifiers or other equipment, unintended transmissions, interference, licence infringements, injury or property
damage. You use it entirely at your own risk. Nothing here excludes any right that cannot be excluded under the consumer law that applies to you.

## It can transmit

The program can key the transmitter (PTT), start the antenna tuner's tune cycle (which radiates a carrier) and send selective calls (Beacon, Selcall,
Telcall, Pagecall, status, GPS request, hang-up), all of which put a signal on air. Check frequency, mode, power, antenna and band before you transmit,
use a dummy load while testing, and never transmit into a missing or unsuitable antenna. The confirmation ticks, the 30 second PTT watchdog and the
allow-list of commands are safety nets, not guarantees. You are solely responsible for everything your station transmits and for operating within your
licence and the regulations of your country. It must **not** be used for safety-of-life purposes, and it does not send emergency calls.

## Unofficial and lightly tested

This is an independent project. It is **not made, supported or endorsed by Barrett Communications**; Barrett and the radio's model names are trademarks of
their owners and are used only to identify compatible hardware. The radio's network protocol was worked out by watching how the official app talks to the
radio and may be incomplete or wrong for other models and firmware versions. It has been tried on one Barrett 4050 (firmware 1.10.4) and never on a
real antenna tuner, GPS or ALE link. Settings it changes are not restored automatically: note down anything you care about first.

## One client at a time

The radio accepts a single control connection. While this program is connected the official app and other control programs cannot connect, and
vice versa. Closing this program (or pressing Disconnect) frees the radio.

## Third-party software

It is built with open-source libraries (Python, PySide6/Qt, NumPy). Their licences apply to them.

## Network use and privacy

* The program collects no telemetry or personal data and has no server of its own. Its only internet use is an optional update check: shortly after it
  starts it makes one small request to GitHub's public "latest release" record for this project (GitHub sees your IP address, as for any web request) and
  shows a notice if a newer version exists. Nothing is downloaded or installed. Untick **Check for updates** to turn it off. The author receives nothing
  from your copy.
* It connects to the radio you name (TCP 55556/55558) and receives the radio's audio on a local UDP port. Settings (last radio address, audio device,
  update-check choice) are stored in the Windows registry for your user account.

## Unsigned software

The Windows program is not code-signed, so Windows SmartScreen may warn you the first time you run it. Only download it from this project's official
GitHub page. If you prefer, run it directly from the source code.

## Changes

These terms may be updated with new releases. The version included with the release you downloaded applies to that release.
