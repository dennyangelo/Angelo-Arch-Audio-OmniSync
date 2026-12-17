#!/usr/bin/env bash
set -e

GREEN="\033[0;32m"
YELLOW="\033[1;33m"
RED="\033[0;31m"
NC="\033[0m"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

run_check() {
    echo ""
    echo "=========================================="
    echo "   ZELFTEST & VERIFICATIE (VANAF 0 CHECK) "
    echo "=========================================="
    OK=0
    FAIL=0

    check_item() {
        local label="$1"
        shift
        if "$@" >/dev/null 2>&1; then
            echo -e "  [${GREEN}OK${NC}]   $label"
            OK=$((OK + 1))
        else
            echo -e "  [${RED}FAIL${NC}] $label"
            FAIL=$((FAIL + 1))
        fi
    }

    check_item "Fish shell geïnstalleerd" command -v fish
    check_item "OpenRGB geïnstalleerd" command -v openrgb
    check_item "LedFx geïnstalleerd" command -v ledfx
    check_item "Bluetooth service actief" systemctl is-active bluetooth
    check_item "PipeWire / pactl actief" pactl info
    check_item "Virtuele audio bus (LedFx_Bus) aanwezig" bash -c "pactl list sinks short | grep -q LedFx_Bus"
    check_item "Python venv + Bleak werkt" "$HOME/govee-env/bin/python" -c "import bleak"
    check_item "govee_ledfx.py syntax geldig" "$HOME/govee-env/bin/python" -m py_compile "$SCRIPT_DIR/govee_ledfx.py"
    check_item "angelo Python scripts geldig" python3 -m py_compile "$SCRIPT_DIR/angelo.py" "$SCRIPT_DIR/fx_director.py" "$SCRIPT_DIR/presets.py" "$SCRIPT_DIR/philips_ambilight_ddp.py" "$SCRIPT_DIR/philips_tv.py"
    check_item "route_yt_bus.sh uitvoerbaar" test -x "$SCRIPT_DIR/scripts/route_yt_bus.sh"
    check_item "angelo settings & devices aanwezig" bash -c "test -f \"$SCRIPT_DIR/config/angelo/settings.conf\" && test -f \"$SCRIPT_DIR/config/angelo/devices.conf\""
    check_item "LedFx config & stock presets aanwezig" bash -c "test -f \"$HOME/.ledfx/config.json\" && test -f \"$SCRIPT_DIR/config/ledfx_stock.json\""
    check_item "Fish functie 'angelo' geladen" fish -c "functions -q angelo"
    check_item "'angelo help' werkt" fish -c "angelo help"

    if ss -tln 2>/dev/null | grep -q ":6742"; then
        echo -e "  [${GREEN}OK${NC}]   OpenRGB SDK Server luistert op poort 6742"
        OK=$((OK + 1))
    else
        echo -e "  [${YELLOW}LET OP${NC}] OpenRGB SDK Server (poort 6742) draait nog niet (start OpenRGB op de achtergrond)"
    fi

    echo "------------------------------------------"
    echo "Resultaat: $OK geslaagd, $FAIL mislukt."
    if [ "$FAIL" -eq 0 ]; then
        echo -e "${GREEN}Alles staat 100% klaar! Test direct met: angelo koptelefoon yellow   (hulp: angelo help)${NC}"
    else
        echo -e "${YELLOW}Controleer de [FAIL] regels hierboven.${NC}"
    fi
}

if [ "${1:-}" = "--check" ]; then
    run_check
    exit 0
fi

echo "=== 1. Systeempakketten installeren (CachyOS / Arch) ==="
sudo pacman -S --needed --noconfirm python python-pip bluez bluez-utils pipewire pipewire-pulse wireplumber fish openrgb jq gawk iproute2

if ! command -v ledfx >/dev/null 2>&1; then
    echo "=== 2. LedFx installeren ==="
    if command -v paru >/dev/null 2>&1; then
        paru -S --needed --noconfirm ledfx
    elif command -v yay >/dev/null 2>&1; then
        yay -S --needed --noconfirm ledfx
    elif command -v flatpak >/dev/null 2>&1; then
        flatpak install -y flathub com.ledfx.LedFx
    else
        echo -e "${RED}Geen AUR helper (paru/yay) of flatpak gevonden om LedFx te installeren.${NC}"
        exit 1
    fi
fi

echo "=== 3. Bluetooth service inschakelen ==="
sudo systemctl enable --now bluetooth
bluetoothctl power on >/dev/null 2>&1 || true

echo "=== 4. PipeWire LedFx_Bus permanent & direct instellen ==="
mkdir -p "$HOME/.config/pipewire/pipewire.conf.d"
printf "%s\n" "context.objects = [" "    { factory = adapter" "        args = {" "            factory.name     = support.null-audio-sink" "            node.name        = \"LedFx_Bus\"" "            node.description = \"LedFx_Bus\"" "            media.class      = Audio/Sink" "            audio.position   = [ FL FR ]" "            monitor.channel-volumes = true" "            monitor.passthrough     = true" "        }" "    }" "]" > "$HOME/.config/pipewire/pipewire.conf.d/99-ledfx-bus.conf"

if ! pactl list sinks short | grep -q "LedFx_Bus"; then
    pactl load-module module-null-sink sink_name=LedFx_Bus sink_properties=device.description="LedFx_Bus" >/dev/null
fi

echo "=== 5. Python virtual environment + Bleak opzetten ==="
python -m venv "$HOME/govee-env"
"$HOME/govee-env/bin/pip" install --upgrade pip bleak

echo "=== 6. Scripts, presets & Fish functie plaatsen ==="
# Alle scripts draaien direct vanuit deze repo (git pull = update). Instellingen:
# config/angelo/settings.conf en config/angelo/devices.conf
chmod +x "$SCRIPT_DIR/angelo.py" "$SCRIPT_DIR/scripts/route_yt_bus.sh"
# Installeer custom Dennyangelo LedFx effect plugin (pipx/venv/systeem)
for eff_dir in "$HOME/.local/share/pipx/venvs/ledfx/lib/python"*/site-packages/ledfx/effects /usr/lib/python*/site-packages/ledfx/effects; do
    if [ -d "$eff_dir" ]; then
        cp "$SCRIPT_DIR/plugins/dennyangelo.py" "$eff_dir/dennyangelo.py" 2>/dev/null || sudo cp "$SCRIPT_DIR/plugins/dennyangelo.py" "$eff_dir/dennyangelo.py"
    fi
done


if [ -f "$SCRIPT_DIR/config/ledfx_config.json" ]; then
    mkdir -p "$HOME/.ledfx"
    cp "$SCRIPT_DIR/config/ledfx_config.json" "$HOME/.ledfx/config.json"
    mkdir -p "$HOME/.var/app/com.ledfx.LedFx/config/ledfx"
    cp "$SCRIPT_DIR/config/ledfx_config.json" "$HOME/.var/app/com.ledfx.LedFx/config/ledfx/config.json"
fi

mkdir -p "$HOME/.config/fish/functions"
# Symlink: angelo.fish vindt zo zelf de repo terug, waar die ook staat.
ln -sf "$SCRIPT_DIR/fish/angelo.fish" "$HOME/.config/fish/functions/angelo.fish"

if [ -d "$SCRIPT_DIR/config/openrgb" ] && [ "$(ls -A "$SCRIPT_DIR/config/openrgb" 2>/dev/null)" ]; then
    mkdir -p "$HOME/.config/OpenRGB"
    cp -r "$SCRIPT_DIR/config/openrgb/"* "$HOME/.config/OpenRGB/"
fi

echo "=== 7. OpenRGB SDK autostart voorbereiden ===" 
mkdir -p "$HOME/.config/autostart"
printf "%s\n" "[Desktop Entry]" "Type=Application" "Name=OpenRGB SDK Server" "Exec=openrgb --server --server-port 6742 --startminimized" "X-GNOME-Autostart-enabled=true" > "$HOME/.config/autostart/openrgb-sdk.desktop"

if ! ss -tln 2>/dev/null | grep -q ":6742"; then
    nohup openrgb --server --server-port 6742 --startminimized >/dev/null 2>&1 &
    sleep 1.5
fi

echo "=== 8. Bluetooth Low Energy interval versnellen (7.5ms - 15ms) ==="
sudo tee /etc/systemd/system/govee-ble-fast.service >/dev/null << 'BLEEOF'
[Unit]
Description=Fast BLE Connection Interval for Govee H6125
After=bluetooth.service

[Service]
Type=oneshot
ExecStart=/bin/sh -c "echo 6 > /sys/kernel/debug/bluetooth/hci0/conn_min_interval && echo 12 > /sys/kernel/debug/bluetooth/hci0/conn_max_interval"
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
BLEEOF
sudo systemctl daemon-reload
sudo systemctl enable --now govee-ble-fast.service

run_check

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$HOME/.ledfx" && cp -u "$REPO_DIR/config/ledfx_config.json" "$HOME/.ledfx/config.json.golden" 2>/dev/null || true

echo "Installing systemd user services & removing duplicate OpenRGB autostart..."
mkdir -p ~/.config/systemd/user
cp -u "$REPO_DIR/systemd/openrgb.service" ~/.config/systemd/user/openrgb.service 2>/dev/null || true
cp -u "$REPO_DIR/systemd/ledfx.service" ~/.config/systemd/user/ledfx.service 2>/dev/null || true
rm -f ~/.config/autostart/OpenRGB.desktop
systemctl --user daemon-reload
# 'reenable' also drops an old default.target link (that started OpenRGB before the desktop: crash)
systemctl --user reenable openrgb.service 2>/dev/null || true
systemctl --user start openrgb.service 2>/dev/null || true
# not enabled: 'angelo' starts LedFx itself (port 8888), and this unit would pull OpenRGB in too early
systemctl --user disable ledfx.service 2>/dev/null || true
