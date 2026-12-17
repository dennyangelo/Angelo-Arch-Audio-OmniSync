# Arch Linux / CachyOS music-reactive ambilight & RGB sync for Logitech, ASRock, Govee H6125 & Philips Ambilight via PipeWire, LedFx & OpenRGB. (`arch-poormans-audiosync-ambilight`)

Full Linux audio-reactive lighting & audio-routing setup. Syncs desk peripherals, room LED strip, motherboard, and TV directly to whatever audio is playing through PipeWire + LedFx, controlled with one Fish command (`angelo`).

Built on Arch Linux (CachyOS), `fish`).

## What `angelo` actually does

Run `angelo box <color>` and everything fires up in one go:

1. Connects directly to your Bluetooth speaker (`box`) or headphones (`koptelefoon`).
2. Turns on your **Govee H6125** LED strip over **BLE** and switches it to the chosen audio-reactive color preset.
3. Wakes your **Philips Ambilight TV** over the network using **WoL (Wake-on-LAN)** *(make sure your TV is hooked up with an ethernet cable)* and drops Ambilight straight into music-reactive mode with the full matching color palette.
4. Syncs your **Logitech keyboard, mouse, and motherboard** via OpenRGB + LedFx.

A lot of time went into tuning the animations so they stay clean, tight, and actually reactive to the music—not just random flickering. One command turns your entire room into one synced setup in whatever color you want.

### Quick options & examples

* **Full room sync:**

  ```fish
  angelo box yellow
  ```
* **Desk only (`noleds`):** Keeps the Govee strip and Ambilight TV off, only lights up your keyboard & mouse (handy when you just want audio + desk).

  ```fish
  angelo box noleds
  ```
* **Dark-room visibility (`--bg`):** Can't see your keys when the LEDs dip during silence? Add `--bg` to keep a subtle background color on so your keyboard never hits 0% opacity in the dark.

  ```fish
  angelo box noleds yellow --bg
  ```
* **Turn everything off:**

  ```fish
  angelo off
  ```

## Hardware

* **Keyboard:** Logitech G Pro Gaming Keyboard (`pro-gaming-keyboard`, OpenRGB ID `1`, 93 pixels)
* **Mouse:** Logitech G502 X PLUS Wireless (`g502-x-plus`, OpenRGB ID `0`, 8 pixels)
* **Motherboard:** ASRock B650M Pro RS WiFi (`asrock-b650m-pro-rs`, OpenRGB ID `2`, 1 pixel)
* **LED Strip:** Govee H6125 (Bluetooth LE via `bleak`)
* **TV:** Philips Ambilight TV (Wake-on-LAN over ethernet, JointSpace API port `1925` + DDP bridge on `4049/udp`, IPs `192.168.2.30` / `192.168.2.20`)
* **Audio outputs:**
  * `koptelefoon`: DT 770 Pro (Ryzen HD Audio, `10_00.6` analog stereo)
  * `box`: Bluetooth speaker (`40:C1:F6:92:40:F6`)

## How it works

```text
Audio (browser / system)
        │
        ▼
PipeWire null sink: LedFx_Bus  ──►  active output (DT 770 Pro or BT speaker)
        │
        ▼
LedFx (127.0.0.1:8888)
  ├─► OpenRGB SDK server (127.0.0.1:6742)
  │     ├─► Logitech G502 X PLUS (id 0)
  │     ├─► Logitech G Pro Gaming Keyboard (id 1)
  │     └─► ASRock B650M Pro RS WiFi (id 2)
  ├─► Govee H6125 BLE bridge (govee_ledfx.py via ~/govee-env)
  └─► Philips Ambilight DDP bridge (philips_ambilight_ddp.py)
```

* **Single OpenRGB instance:** `openrgb.service` (`systemd --user`) runs the SDK server on port `6742`. The duplicate `~/.config/autostart/OpenRGB.desktop` entry is removed so OpenRGB doesn't scan devices twice (`0..5`).
* **Auto-recovery:** If a USB device is replugged or port `6742` stops responding, `angelo` restarts OpenRGB cleanly, waits until `6742` is listening, and re-runs `sync_openrgb_ids.py` to match the live OpenRGB IDs in `~/.ledfx/config.json`.
* **Golden config:** `~/.ledfx/config.json.golden` is restored before LedFx starts so broken sessions don't stick around.
* **Background glow (`--bg`):** Sets `background_color` to `#808080` (`background_brightness: 0.4`) on active virtuals so LEDs don't go dead black during silence.
* **Audio routing:** `route_yt_bus.sh` runs in a background loop while LedFx is active to keep browser/system streams routed through `LedFx_Bus`.

## `angelo` CLI usage

```fish
angelo                                   # show overview of commands
angelo color ?                           # list available colors
angelo koptelefoon [noleds] [color] [--bg]
angelo box [noleds] [color] [--bg]
angelo off                               # kill bridges & turn off room lights
```

* **Modes:** `koptelefoon`, `box`, `off`
* **Flags:**
  * `noleds` / `nolights`: desk peripherals only (Govee & TV off)
  * `--bg` / `bg`: subtle gray background glow (`#808080` at `0.4`)
* **Colors:** `rood`/`red`, `oranje`/`orange`, `geel`/`yellow`, `groen`/`green`, `cyaan`/`cyan`, `blauw`/`blue`, `paars`/`purple`, `roze`/`pink`
* Invalid flags or typos exit immediately and print the valid options.

## Repo structure

| Path | What it does |
| --- | --- |
| `install.sh` | Installs system deps (`pacman`), `~/govee-env` + `bleak`, PipeWire `LedFx_Bus` config, copies scripts & golden config, sets up `systemd --user` units, removes duplicate `OpenRGB.desktop` |
| `fish/angelo.fish` | Main CLI wrapper (installed to `~/.config/fish/functions/angelo.fish`) |
| `sync_openrgb_ids.py` | Syncs live OpenRGB device IDs into LedFx config, forces `Direct` mode, applies colors & `--bg` to active virtuals |
| `govee_ledfx.py` | Govee H6125 BLE bridge (runs inside `~/govee-env`) |
| `philips_ambilight_ddp.py` | Philips Ambilight TV DDP receiver/bridge (`4049/udp`) |
| `scripts/route_yt_bus.sh` | Keeps audio routed into `LedFx_Bus` |
| `config/ledfx_config.json` | Golden LedFx config (copied to `~/.ledfx/config.json.golden`) |
| `systemd/openrgb.service` | `systemd --user` unit for OpenRGB SDK server (`6742`) |
| `systemd/ledfx.service` | `systemd --user` unit for LedFx (`8888`) |
| `autostart/OpenRGB.desktop` | Backup copy of the removed duplicate autostart entry |

## Install on a fresh machine

```fish
git clone https://github.com/dennyangelo/arch-poormans-audiosync-ambilight.git ~/govee-ledfx-sync
cd ~/govee-ledfx-sync
chmod +x install.sh
./install.sh
```

After installing:

1. Pair the Bluetooth speaker (`40:C1:F6:92:40:F6`) once if you use `angelo box`.
2. Make sure `ledfx` is installed (`angelo` checks `PATH`, Flatpak, and `~/govee-env`).
3. Make sure your Philips Ambilight TV is connected via ethernet for Wake-on-LAN, and verify the IP (`192.168.2.30` / `192.168.2.20`) matches your local network.

## Troubleshooting

* **Keyboard resets to default Logitech wave after unplugging:** run `angelo <mode> [color] [--bg]` — it checks Direct mode on device `1` and restarts OpenRGB cleanly if the handle went stale.
* **Duplicate OpenRGB devices (`0..5`):** check `pgrep -af openrgb` and `ls ~/.config/autostart/` to make sure only `openrgb.service` is launching it.
* **OpenRGB timeout:** verify port `6742` is listening with `ss -tulpn | grep 6742`.
* **Colors or `--bg` not updating:** check `python3 ~/govee-ledfx-sync/sync_openrgb_ids.py status orange --bg` to confirm LedFx responds on `127.0.0.1:8888`.
