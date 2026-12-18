# HC33 port: Heltec HT-HC33 + ESPHome + HaLow + OpenMANET

Handoff from a claude.ai chat. Read this, then read the repo's own `CLAUDE.md`,
`PATCHES.md`, `docs/ESPHOME_COMPAT.md` and `docs/HARDWARE.md` before editing anything.

## Goal

1. Get the Heltec HT-HC33 (ESP32-S3 + OV3660 camera + MM6108 HaLow) working in ESPHome.
2. Make the HaLow radio work through this fork's `halow:` component.
3. Eventually have it talk to an OpenMANET network (see "OpenMANET context").

Priority order: camera on 2.4 GHz Wi-Fi first, HaLow second. HaLow is the
experimental part and must not block the camera.

## Status (2026-12-15)

Tested on ESPHome 2026.11.3, ESP-IDF 5.5.6, MM-IoT-SDK `96d9bf4`, one HT-HC33 board
(silkscreen "V1.0"). Everything here is one board on one bench, not a test campaign.

Working:
- **Compile error fixed** (`CONFIG_MBEDTLS_ECP_C`, PATCHES.md item 22).
- **Camera on Wi-Fi.** Heltec's `pins_arduino.h` matched the diagram's pins except the
  camera has **PWDN on GPIO20 and no reset pin**. With `power_down_pin: GPIO20` the OV3660
  initialises and streams about 2 fps at 640x480. ESPHome warns that GPIO20 is the
  USB-Serial-JTAG pin; the USB-C port on this board is a CP210x bridge, so it is harmless here.
- **HaLow join.** The component associates with a plain HaLow AP (WPA3-SAE, US), gets an IP
  by DHCP, registers mDNS and reports RSSI. Needed three fixes: the `mmnetif` crash patch
  (PATCHES.md item 24), a working BCF (below), and an AP on its own routed subnet.
- **Channel scan while disconnected** (PATCHES.md item 23), so the radio can report what
  is on the air when the configured network is out of range.

Findings worth knowing:
- **A Wi-Fi client uplink cannot be bridged.** An AP interface bridged onto a LAN whose
  uplink is a Wi-Fi station gets associated clients but no DHCP: the upstream AP drops frames
  from MACs other than the station's. Give the HaLow AP its own subnet and DHCP and route
  or NAT it (Home Assistant then needs a route in, or MQTT).
- **The BCF matters.** With the default `bcf_mf16858.mbin` the RSSI read about -93 dBm next
  to an AP that saw the board at -30 dBm; with `bcf_mf08551.mbin` it read about -48 dBm.
- **Serial logging.** ESPHome's default logger for this board is `USB_SERIAL_JTAG`.
  `hardware_uart: UART0` did not make app logs appear on the CP210x COM port (only the ROM
  boot banner does); cause not found. Use the network log.
- **The component is station-only.** Heltec's Arduino stack (`ESP_HaLow`) documents AP and
  802.11s mesh modes for this board; the Morse ESP-IDF port documents AP mode. Neither was
  tested here. Joining an OpenMANET mesh from this component is not expected to work.

Not done or not verified: camera and HaLow together in one firmware; a soak longer than
a few minutes; reaching the device from Home Assistant over HaLow; throughput; whether
`bcf_mf08551` is the right file for a V1.0 unit (Heltec's `boards.txt` maps `HT-HC33` to it
and `HT-HC33-V2` to `bcf_HC01_V2_L`); TX power and regulatory compliance with that BCF.

### Heltec's BCF (fetched at build time since 2026-12-17)

`bcf_mf08551` is not in Morse's SDK. Heltec ships it inside `tools/bcf/libbcf_mf08551.a` in
`HelTecAutomation/ESP_HaLow` (their repo lists `LicenseRef-MorseMicroBDL`; read it before
redistributing the file, which is why it is not committed here). The raw 352-byte `.mbin`
is embedded in the library. Extract it, check the hash, and copy it into the SDK's `bcfs`
folder, then set `bcf_file: bcf_mf08551.mbin`:

```python
import hashlib, sys
d = open("libbcf_mf08551.a", "rb").read()
i = d.find(b"\x00\x80\x04\x00MMBC")
b = d[i:i + 352]
if i < 0 or len(b) != 352 or not hashlib.sha256(b).hexdigest().startswith("dd44f6b976d88ef6"):
    sys.exit("MISMATCH")
open("bcf_mf08551.mbin", "wb").write(b)
```

The SDK folder is wiped when it is re-downloaded (this happened on the ESPHome 2026.12.1
update), so a hand-copied file does not last. `components/halow/bcf_fetch.py` now provides
`bcf_mf08551.mbin` at build time (PATCHES.md item 25): from the SDK folder if present, else
from `<config>/bcf/bcf_mf08551.mbin` (survives SDK re-downloads and is in HA backups), else
downloaded from a pinned Heltec commit (the maintainer's fork first) and SHA-256 verified. The snippet above remains the
manual fallback. The file is deliberately not committed to this repo (see the licence note in
`bcf_fetch.py`). Not verified in a real ESPHome build yet.

## Immediate blocker: SDK compile error (resolved, see Status)

Building a config with `halow:` fails in Morse's SDK shim, not in this repo's code:

```
mm-iot-esp32/framework/mm_shims/crypto_mbedtls_mm.c
  :1125  error: implicit declaration of function 'mbedtls_pk_ec'
  :1125  error: passing argument 2 of 'mbedtls_ecp_gen_key' makes pointer from integer
  :1154  error: initialization of 'mbedtls_ecp_keypair *' from 'int'
  :1651  error: implicit declaration of function 'mbedtls_ecp_muladd'
```

What has been tried (all produced the same error):
- Original `sweitzja/esphome-halow`, ESP-IDF 5.5.6 (ESPHome default at the time).
- Same, with `framework: version: 5.5.2` pinned. Headers in use were 5.5.2's, still failing.
  So the IDF patch version is not the cause.
- `DefeatedWarrior/esphome-halow` fork (pins SDK commit `96d9bf4`, morselib 2.10.4).
  Same first error. Unclear whether the old SDK checkout at
  `/root/.esphome/mm-iot-esp32` was deleted before this build, and whether a leftover
  `version: 5.5.2` pin was still in the YAML (the toolchain folder `esp-14.2.0_20251107`
  suggests it was).

Working hypothesis (unconfirmed): the sdkconfig that ESPHome generates leaves out mbedTLS
elliptic-curve features that the shim calls, so the headers do not declare
`mbedtls_pk_ec` / `mbedtls_ecp_muladd`. The fork was only verified on ESPHome 2026.9.1.

Next steps, in order:
1. Confirm the SDK checkout is at `96d9bf4`:
   `cd /root/.esphome/mm-iot-esp32 && git log -1 --format=%h`. Delete the folder and rebuild
   if not.
2. Make sure there is no `version:` pin under `esp32: framework:`.
3. Find the generated sdkconfig for this build and inspect the mbedTLS options:
   `grep -E "MBEDTLS_(ECP|ECDH|PK_|DEPRECATED)" <sdkconfig>`.
   Also check the headers: `grep -n "mbedtls_pk_ec\|muladd"` in the IDF framework's
   `components/mbedtls/mbedtls/include/mbedtls/{pk,ecp}.h`, and note whether they sit
   inside an `#if`.
4. Depending on what that shows: either add `sdkconfig_options` to enable the missing
   mbedTLS features, or patch the shim (this fork already patches SDK files, see
   `PATCHES.md`, so follow its existing mechanism). Do not hand-edit files under
   `~/.esphome` as a permanent fix since the SDK gets re-downloaded.
5. Record the ESPHome version used (builder footer) in `PATCHES.md`. If the root cause is a
   newer-ESPHome break, consider an upstream issue/PR.

Unknown: the ESPHome version in the builder. Ask the user if you need it.

## Hardware: Heltec HT-HC33 (silkscreen "HT-HC33 V1.0")

- ESP32-S3R8 (8 MB octal PSRAM), 16 MB flash, micro-SD, USB-C, USER and RST buttons.
- HaLow module HT-HC01 (MM6108). One U.FL connector next to it.
- OV3660 camera on a 24-pin 0.5 mm FFC with a latch (close the latch after inserting).
- Bought on Amazon, $34.90. Check the module is the 915 MHz (US) variant.
- Antenna: attach the HaLow antenna before any HaLow firmware runs.
- V2 of the board exists (higher TX power, extra 2.4 GHz U.FL). The user has V1.0, so
  V2 docs may not apply.

> **Correction (2026-12-14):** Heltec's text source,
> `HelTecAutomation/ESP_HaLow` -> `variants/HT-HC33/pins_arduino.h`, matches every
> camera and HaLow pin below except two: the camera has **PWDN on GPIO20 and no reset
> pin** (`RESET_GPIO_NUM -1`). The diagram's "ResetB 41" and "no PWDN" were wrong or
> misread. The camera build gets `power_down_pin: GPIO20`. That file is for the current
> board; the user has V1.0, so V1.0-specific differences remain unchecked.
>
> **Verified:** with `power_down_pin: GPIO20` and no reset pin, the camera initialises on
> ESPHome 2026.11.3 (previously `ESP_ERR_NOT_SUPPORTED`, which the driver also returns when
> no sensor answers on I2C) and streams about 2 fps at 640x480 over Wi-Fi.
>
> **Serial logging:** ESPHome's default logger for this board is `USB_SERIAL_JTAG`.
> Setting `hardware_uart: UART0` did not make app logs appear on the CP210x COM port
> (only the ROM boot banner does), cause not yet found. Use the network log.

### Pin map (transcribed from Heltec's "HT-HC33 Pin Layout" diagram, J1 left, J2 right)

Camera (parallel DVP):

| Signal | GPIO | Signal | GPIO |
|---|---|---|---|
| XCLK | 47 | Y2 (D0) | 17 |
| PCLK | 21 | Y3 (D1) | 13 |
| VSYNC | 40 | Y4 (D2) | 12 |
| HREF | 39 | Y5 (D3) | 14 |
| SIO_D (SDA) | 45 | Y6 (D4) | 18 |
| SIO_C (SCL) | 42 | Y7 (D5) | 46 |
| ResetB | 41 | Y8 (D6) | 48 |
| (no PWDN pin shown) | | Y9 (D7) | 38 |

HaLow module (SPI to MM6108), the values for the `halow:` pin options:

| Option | GPIO | Diagram label |
|---|---|---|
| cs_pin | 2 | SPI_CS |
| mosi_pin | 3 | SPI_MOSI |
| clk_pin | 4 | SPI_CLK |
| miso_pin | 5 | SPI_MISO |
| irq_pin | 6 | SPI_INT |
| busy_pin | 7 | MM_BUSY |
| reset_pin | 8 | MM_RST |
| wake_pin | 9 | MM_WAKE |

SD card: GPIO10 (CS), 11 (MOSI), 15 (CLK), 16 (MISO). No conflicts with camera or HaLow.
Other: USER button GPIO0, ADC_IN GPIO1, GPIO43/44 are U1CTS/U1RTS on the header.
Strapping note: GPIO45 and GPIO46 are ESP32-S3 strapping pins but are used for SDA and a
camera data line per Heltec's own wiring. If boot is flaky with the camera attached,
look here first.

The pin map comes from a diagram image. If anything fails mysteriously, re-check pins
against the original at https://heltec.org/project/ht-hc33 before suspecting anything else.
Heltec's Arduino examples (`halowCameraWebServer`) should contain a text version of the
camera pins to cross-check.

## What is and isn't known

Known / likely:
- The camera and I2C config in `hc33-cam.yaml` follows ESPHome's `esp32_camera` docs
  (needs `i2c_id`, PSRAM). ESPHome supports the OV3660.
- The fork's `halow:` component is station-mode only, MM6108 only, and defaults to the
  Quectel/Seeed BCF `bcf_mf16858.mbin`.

Unverified, do not assume:
- **BCF file:** the default BCF is for a different module. The correct one for the
  HT-HC01 should come from Heltec's HaLow framework or Morse's firmware repo. A wrong BCF
  can mean wrong RF calibration/power. Find the right one before transmitting for long.
  **Lead (from a web read of Heltec's repo; the files themselves not checked):**
  `HelTecAutomation/ESP_HaLow/boards.txt` sets `HT-HC33.build.bcf_lib=bcf_mf08551` and
  `HT-HC33-V2.build.bcf_lib=bcf_HC01_V2_L`. The pinned SDK (`96d9bf4`) ships no
  `bcf_mf08551` (it has `mf28551`, `mf08651_us/jp`, `mf16858`, and others). Heltec
  also uses morselib 1.15.x, so a Heltec BCF may not match this SDK's firmware 1.17.6 (the
  firmware and BCF must come from the same SDK version, see CLAUDE.md). Which entry matches
  the user's "HT-HC33 V1.0" silkscreen is not confirmed.
- That the HC33 works with this component at all (author tested only XIAO ESP32-S3 +
  Seeed Wio-WM6180, and has not re-tested the fork on hardware).
- That the HaLow radio can join OpenMANET (see below).
- Heltec says video is limited on this board, so expect stills/low-rate MJPEG. Peak
  TCP is about 6.5 Mbps per Heltec.
- Power save is disabled by the component (MM6108 BUSY pin firmware bug).

## OpenMANET context

- OpenMANET nodes: HT-HD01 V2 running OpenMANET 1.8.1 (OpenWrt 24.10, kernel 6.6.138,
  hostname `ht-hd01-v2-df5f`), plus a Pi 3B + WM1302 HAT + Wio-WM6108 node.
- OpenMANET's HaLow side is an 802.11s mesh. This component is a plain HaLow **station**
  and does not speak 802.11s. Joining requires some node to expose a normal HaLow AP.
  Open question: does any OpenMANET node (or a separate HaLow AP) do that?
- OpenMANET gives each mesh point its own DHCP scope and a 2.4/5 GHz SSID, so the HC33 can
  join on 2.4 GHz and ESPHome works that way today (this is the fallback path).
- The Mesh Gate NATs the mesh upstream, so Home Assistant cannot connect inward to the
  ESPHome native API across it. Use MQTT, or put HA on the mesh, or route properly. The
  fork's README documents the same NAT/bridging problem (it disables masquerade on a
  HaLowLink 2).

## Test plan

1. `hc33-cam.yaml` with the camera blocks commented out: confirm it joins the OpenMANET
   2.4 GHz SSID. (No pin numbers needed.)
2. Enable i2c + camera. With `scan: true` the log should show the OV3660 at 0x3C.
3. Then `hc33-halow-test.yaml` (no camera): confirm the build, the boot, MM6108 firmware
   load, then press the scan button and see whether any HaLow AP is found.
4. Only then think about OpenMANET compatibility and combining camera + HaLow.

## Conventions

- Keep camera work and HaLow work in separate YAMLs until both are proven.
- Never invent GPIO numbers or BCF filenames. Say when something is a guess.
- Secrets used by the example YAMLs: `wifi_ssid`, `wifi_password`, `halow_ssid`,
  `halow_password`.
- The user runs ESPHome in the Home Assistant builder (container paths like `/data/cache`
  and `/root/.esphome`). Commands for diagnosing builds should be runnable there.

## Warning: back up flash before the first ESPHome install (2026-12-17)

Heltec's factory partition table for the HT-HC33 (`variants/HT-HC33/partitions.csv`
in `HelTecAutomation/ESP_HaLow`) includes partitions that ESPHome's default
layout does not know about: `fr` at 0x7B0000 (0x20000), `key_data` at 0x7D0000
(0x2000, type 0x40) and `user_data` at 0x7D2000 (0x1E000, type 0x41).

Observed on one unit: after flashing ESPHome builds, a flash read showed 0x7B0000-0x7CFFFF
blank (0xFF) and 0x7D0000 onward holding an ESPHome application image
(app descriptor strings for the ESPHome version, project name, and IDF version). Heltec's
Arduino library, reflashed afterwards, then printed "Please provide a correct license!"
in a loop and did nothing else. The most likely explanation is that the ESPHome install
overwrote the factory data in `key_data`; this is an inference, not proven, because
no flash image from before the first ESPHome install exists to compare.

- Before the first ESPHome install on any HC33, read the whole flash and keep the file:
  `esptool --chip esp32s3 --port <port> --baud 115200 read_flash 0 0x800000 hc33_full_backup.bin`
  (use 115200; 460800 gave corrupt-data errors on the CP210x bridge). Do not commit or share the file.
- Do not use "Erase All Flash" on this board.
- Not verified: whether ESPHome can be given a custom partition table that leaves
  0x7B0000-0x7F0000 alone. That is the lead to try on a fresh unit.
- Not verified: how Heltec's closed library decides the license is valid, and whether
  Heltec can reissue the data.

## ESPHome 2026.12 needs a pinned ESP-IDF (2026-12-17)

ESPHome 2026.12.1 defaults to ESP-IDF 6.1.1 (2026.11.3 used 5.5.6). Morse's SDK does not build on it
(`mbedtls/aes.h` missing; PATCHES.md item 26). Every HC33 YAML needs
`esp32: framework: version: 5.5.6` under `type: esp-idf`. The camera-only config does not use the
Morse SDK and was not tested on IDF 6.
