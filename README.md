# Govee H6125 + LedFx Audio Sync (CachyOS / PipeWire)

Volledige audio-reactieve lichtsync tussen **LedFx**, **OpenRGB** (toetsenbord & muis) en een **Govee H6125** RGBIC LED-strip op CachyOS / Arch Linux.

## Directe installatie (vanaf 0)

```bash
git clone [https://github.com/](https://github.com/)<jouw-gebruikersnaam>/govee-ledfx-sync.git && cd govee-ledfx-sync && chmod +x install.sh && ./install.sh
```

Controleer daarna de status met `./install.sh --check`.

## Gebruik (Fish)
- `angelo koptelefoon yellow` — 60 FPS sync via koptelefoon + gele tint
- `angelo box rood` — 28 FPS sync via Bluetooth-speaker + rode tint
- `angelo koptelefoon noleds` — Alleen keyboard/muis (Govee strip uit)
- `angelo off` — Stop LedFx en zet de Govee strip uit
