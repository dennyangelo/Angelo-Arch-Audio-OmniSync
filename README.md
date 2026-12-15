# Govee H6125 + LedFx Audio Sync (CachyOS / PipeWire)

Volledige audio-reactieve lichtsync tussen **LedFx**, **OpenRGB** (Logitech G Pro toetsenbord & G502 X Plus muis) en een **Govee H6125** RGBIC LED-strip op CachyOS / Arch Linux.

## Directe installatie (vanaf 0)

```bash
git clone [https://github.com/dennyangelo/govee-ledfx-sync.git](https://github.com/dennyangelo/govee-ledfx-sync.git) && cd govee-ledfx-sync && chmod +x install.sh && ./install.sh
```

Controleer daarna op elk moment de status met `./install.sh --check`.

## Meegeleverde exacte hardware-instellingen
- `config/ledfx_config.json` & `config/ledfx_stock.json`: Exacte LedFx virtuals, effecten en UDP-output (`127.0.0.1:4048`) voor toetsenbord, muis en Govee H6125.
- `config/openrgb/`: OpenRGB device- en profielinstellingen (`~/.config/OpenRGB`) voor Logitech G Pro Gaming Keyboard en G502 X Plus.
- `govee_ledfx.py`: Govee H6125 BLE MAC (`D4:AD:FC:6C:F4:D2`) + 60 FPS 3-bands audio-engine.
- `fish/angelo.fish`: Audio-switching tussen koptelefoon (`10_00.6`) en Bluetooth-speaker (`40:C1:F6:92:40:F6`).

## Gebruik (Fish)
- `angelo koptelefoon yellow` — 60 FPS sync via koptelefoon + gele tint
- `angelo box rood` — 28 FPS sync via Bluetooth-speaker + rode tint
- `angelo koptelefoon noleds` — Alleen keyboard/muis (Govee strip uit)
- `angelo off` — Stop LedFx en zet de Govee strip uit
