# Room Sync (`govee-ledfx-sync` -> `ledfx-room-sync`)

Full Linux audio-reactive lighting & audio-routing setup. Syncs my desk peripherals, room strip, and TV directly to whatever audio is playing through PipeWire + LedFx | controlled with one Fish command (`angelo`).

Built on CachyOS (Arch Linux, KDE Plasma 6 / Wayland, `fish`).

## Hardware

- **Keyboard:** Logitech G Pro Gaming Keyboard (`pro-gaming-keyboard`, OpenRGB ID `1`, 93 pixels)
- **Mouse:** Logitech G502 X PLUS Wireless (`g502-x-plus`, OpenRGB ID `0`, 8 pixels)
- **Motherboard:** ASRock B650M Pro RS WiFi (`asrock-b650m-pro-rs`, OpenRGB ID `2`, 1 pixel)
- **LED Strip:** Govee H6125 (Bluetooth LE via `bleak`)
- **TV:** Philips Ambilight TV (JointSpace API port `1925` + DDP bridge on `4049/udp`)
- **Audio outputs:**
  - `Koptelefoon`: DT 770 Pro (Ryzen HD Audio, `10_00.6` analog stereo)
  - `box`: Bluetooth speaker (`40:C1:F6:92:40:F6`)

## `angelo` CLI usage

```fish
angelo                                   # show overview of commands
angelo color ?                           # list available colors
angelo koptelefoon [noleds] [color] [--bg]
angelo box [noleds] [color] [--bg]
angelo off                               # kill bridges & turn off room lights
  ```
