# AI Prompt voor automatische build & installatie vanaf 0

```text
Installeer en configureer mijn volledige Govee H6125 + LedFx + OpenRGB + PipeWire audio-sync build vanaf 0 vanuit mijn GitHub-repository (https://github.com/dennyangelo/arch-poormans-audiosync-ambilight.git):
1. Clone de repository naar ~/arch-poormans-audiosync-ambilight, maak install.sh uitvoerbaar en voer ./install.sh uit.
2. Controleer dat alle dependencies (ledfx, openrgb, bluez, bluez-utils, pipewire-pulse, wireplumber, fish, jq, gawk, iproute2) en de Python venv ~/govee-env met bleak geïnstalleerd zijn.
3. Verifieer dat de virtuele PipeWire audio-bus LedFx_Bus permanent is aangemaakt in ~/.config/pipewire/pipewire.conf.d/99-ledfx-bus.conf en actief zichtbaar is in pactl list sinks short.
4. Controleer dat ~/.ledfx/config.json bestaat en ~/.config/fish/functions/angelo.fish een symlink naar fish/angelo.fish in de repo is (alle scripts draaien direct vanuit de repo).
5. Zorg dat Bluetooth aanstaat en de OpenRGB SDK Server op poort 6742 luistert.
6. Voer ~/arch-poormans-audiosync-ambilight/install.sh --check uit en fix eventuele fouten totdat alle checks [OK] geven.
7. Vraag mij alleen om mijn Govee MAC-adres / TV IP's (config/angelo/settings.conf) of mijn audio-apparaten (angelo device scan / angelo device add, config/angelo/devices.conf) aan te passen als mijn hardware op deze nieuwe installatie gewijzigd is.
```
