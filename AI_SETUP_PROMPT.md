# AI Prompt voor automatische build & installatie vanaf 0

```text
Installeer en configureer mijn volledige Govee H6125 + LedFx + OpenRGB + PipeWire audio-sync build vanaf 0 vanuit mijn GitHub-repository ([https://github.com/](https://github.com/)<jouw-gebruikersnaam>/govee-ledfx-sync.git):
1. Clone de repository naar ~/govee-ledfx-sync, maak install.sh uitvoerbaar en voer ./install.sh uit.
2. Controleer dat alle dependencies (ledfx, openrgb, bluez, bluez-utils, pipewire-pulse, wireplumber, fish, jq, gawk, iproute2) en de Python venv ~/govee-env met bleak geïnstalleerd zijn.
3. Verifieer dat de virtuele PipeWire audio-bus LedFx_Bus permanent is aangemaakt in ~/.config/pipewire/pipewire.conf.d/99-ledfx-bus.conf en actief zichtbaar is in pactl list sinks short.
4. Controleer dat ~/govee_ledfx.py, ~/route_yt_bus.sh, ~/ledfx_stock.json, ~/.ledfx/config.json en ~/.config/fish/functions/angelo.fish exact zijn teruggeplaatst.
5. Zorg dat Bluetooth aanstaat en de OpenRGB SDK Server op poort 6742 luistert.
6. Voer ~/govee-ledfx-sync/install.sh --check uit en fix eventuele fouten totdat alle 12 checks [OK] geven.
7. Vraag mij alleen om mijn Govee MAC-adres, Bluetooth-speaker MAC-adres of geluidskaart-ID aan te passen als mijn hardware op deze nieuwe installatie gewijzigd is.
```
