# Fichero Printer for Home Assistant

Print text and images on **Fichero / AiYin D11-family Bluetooth thermal label printers** (also sold under other names, e.g. Crafts&Co) straight from Home Assistant. No phone app, no cloud, no tracking.

- Guided setup wizard: finds the printer over Bluetooth, reads model and battery, asks which paper is loaded, prints a test label
- Two paper types: **sticker labels** (fixed length) and **normal paper** (continuous, length follows the content)
- Print **text** and **images**, from services, automations, scripts or a dashboard text box
- Works with the Bluetooth adapter of your Home Assistant host **and** ESPHome Bluetooth proxies
- Battery and status sensors, an **Online** sensor (on while the printer is switched on and in range, off after about a minute of silence) and a **Printing** sensor (on while a job runs, handy for dashboard animations)

> Status: early (0.1). Built from the open [Fichero protocol research](https://github.com/0xMH/fichero-printer). Tested on the hardware listed under *Tested hardware*. Reports from other models are welcome.

## Install

### HACS (custom repository)

1. HACS → Integrations → ⋮ → **Custom repositories**
2. Add `https://github.com/Finkelrf/fichero-pinter-ha`, category **Integration**
3. Install **Fichero Printer**, restart Home Assistant

### Manual

Copy `custom_components/fichero` into your Home Assistant `config/custom_components/` and restart.

## Tested hardware

| Printer | Model string | Head | Notes |
|---|---|---|---|
| Crafts&Co label printer | `D1_LJ20C_KS`, firmware V3.1.10 | 384 dots (48 mm) | Lujiang protocol family, via an ESPHome Bluetooth proxy, 15 x 50 mm stickers |
| Fichero / AiYin D11s | `D11s` | 96 dots (12 mm) | AiYin protocol family, based on the public protocol research, not re-tested here |

The integration picks the start/stop commands for the printer family from the model name. The Bluetooth adapter of a Linux host may refuse these dual-mode (Bluetooth Classic + LE) printers; an ESPHome Bluetooth proxy worked reliably.

## Requirements

- A Bluetooth adapter on the Home Assistant host, or an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html), within about 10 m of the printer
- Home Assistant running in Docker: use host networking and mount `/run/dbus:/run/dbus:ro` so the Bluetooth integration can reach BlueZ
- Close the manufacturer's phone app. The printer accepts one Bluetooth connection at a time

## Setup wizard

1. Switch the printer on. Home Assistant often discovers it by itself. Otherwise: Settings → Devices & services → Add integration → **Fichero Printer**
2. Pick the printer. If it is not listed, choose "My printer is not listed" and pick it from all nearby Bluetooth devices
3. Press Submit to connect. Home Assistant reads model, firmware and battery
4. Choose **Paper type** (Sticker labels or Normal paper), **label length** and **print darkness**
5. Optionally print a test label

Change paper, darkness or the status check interval later under the device's **Configure** button.

## Printing

### From the dashboard

The device has a **Label text** box and a **Print label** button. Type, press the button. For fixed texts such as today's date, wrap the `fichero.print_text` service in a script, e.g. `text: "{{ now().strftime('%d/%m/%Y') }}"`.

### Services

`fichero.print_text`

```yaml
action: fichero.print_text
data:
  text: "Kitchen spices"
  copies: 2
```

| Field | Meaning |
|---|---|
| `device_id` | Which printer. Optional with a single printer |
| `text` | Text to print, new lines allowed |
| `font_size` | Dots. `0` (default) picks the largest size that fits |
| `align` | `left`, `center`, `right` |
| `orientation` | `landscape` (along the roll) or `portrait` (across the paper). Default: portrait on wide print heads (192+ dots), landscape on narrow ones |
| `copies` | 1 to 20 |
| `paper_type`, `label_length_mm`, `density` | Override the saved setting for this print |

`fichero.print_image`: give **one** of `image` (media browser / upload), `path` or `url`.

```yaml
action: fichero.print_image
data:
  path: /config/www/label.png
  dither: false
```

| Field | Meaning |
|---|---|
| `image` | Pick or upload in the media browser |
| `path` | File inside an allowed directory (`allowlist_external_dirs`, `/config/www` etc.) |
| `url` | Image to download, max 10 MB |
| `fit` | `width` fills the width and crops the end, `contain` shrinks the whole picture |
| `rotate` | 0, 90, 180, 270 degrees clockwise |
| `dither` | Grey levels as dots. Turn off for logos and QR codes |

Images are scaled to the print head and printed black and white. The head is 96 dots (12 mm) on the D11s and 384 dots (48 mm) on the Crafts&Co label printer (`D1_LJ20C_KS`); the wizard suggests 384 for printers it does not recognise as D11-type.

### Sticker labels: feed and alignment

After each sticker the printer feeds a few extra dots so the label clears the tear edge. The default (70 dots, 8 dots = 1 mm) was calibrated on the Crafts&Co printer with 15 x 50 mm stickers (23 mm pitch). If successive prints creep **up** the sticker, raise **Feed after each label** in the integration options; if they creep **down**, lower it. Set the label length to the sticker height only (15 mm for the stickers above), not the pitch.

## Troubleshooting

- **Connect times out although the printer is close**: check the Bluetooth proxy's Wi-Fi. A proxy with high ping (100 ms+) fails GATT connections; set `wifi: power_save_mode: none` in its ESPHome config.
- **Printer turns off during a job**: it has an auto-off timer and a flat battery also resets it.
- **Not found / cannot connect**: printer off, asleep (it powers off by itself), too far, or connected to the phone app
- **Docker**: needs `network_mode: host` and the `/run/dbus` mount
- **Nothing prints but no error**: wrong paper type. Sticker labels need *Sticker labels*, plain rolls *Normal paper*
- Enable debug logs:

```yaml
logger:
  logs:
    custom_components.fichero: debug
```

## Development

Tests run in Docker, nothing is installed on the host:

```bash
docker build -f Dockerfile.test -t fichero-test .
docker run --rm -v "$PWD":/repo fichero-test pytest
```

`tools/hwtest.py` prints through an ESPHome Bluetooth proxy without Home Assistant, for protocol experiments:

```bash
export FICHERO_PROXY_HOST=<proxy ip> FICHERO_MAC=<printer address>
docker run --rm --network host -e FICHERO_PROXY_HOST -e FICHERO_MAC -v "$PWD":/repo fichero-test \
  python tools/hwtest.py text "Hello" --head 384 --orientation portrait --length-mm 15 --dialect lujiang
```

`custom_components/fichero/protocol.py` has no Home Assistant imports and documents the byte-level protocol in code.

## Credits

Protocol knowledge from [0xMH/fichero-printer](https://github.com/0xMH/fichero-printer) (MIT), reverse-engineered from the vendor APK and verified on hardware. This project is an independent implementation and is not affiliated with Fichero, AiYin, LuckPrinter or Crafts&Co.

## License

MIT
