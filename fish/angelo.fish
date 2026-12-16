function angelo --description 'Bedien audio & LedFx sync (koptelefoon | box | off | nolights | noleds | <kleur>)'
set mode ""
set noleds false
set color_arg "--color=purple"
set valid_colors rood red oranje orange geel yellow groen green cyaan cyan blauw blue paars purple roze pink

for arg in $argv
set low (string lower $arg)
if test "$low" = "koptelefoon" -o "$low" = "box" -o "$low" = "off"
set mode $low
else if test "$low" = "noleds" -o "$low" = "nolights"
set noleds true
else if contains -- $low $valid_colors
set color_arg "--color=$low"
end
end

if test -z "$mode"
echo "Gebruik: angelo <audio> [nolights] [kleur]"
return 0
end

echo "1. Lichten & LedFx resetten..."
pkill -9 -f govee_ledfx.py 2>/dev/null
pkill -9 -f philips_ambilight_ddp.py 2>/dev/null
pkill -9 -f ledfx 2>/dev/null
pkill -9 -f route_yt_bus.sh 2>/dev/null
pkill -9 -f parec 2>/dev/null
fuser -k 4049/udp 2>/dev/null
sleep 0.4

function _room_lights_off
~/govee-env/bin/python ~/govee_ledfx.py --off >/dev/null 2>&1
python3 -c "import urllib.request, json; [urllib.request.urlopen(urllib.request.Request(f'http://{ip}:1925/6/ambilight/mode', data=json.dumps({'current':'internal'}).encode(), headers={'Content-Type':'application/json'}), timeout=0.4) for ip in ('192.168.2.30','192.168.2.20')]" 2>/dev/null
if functions -q tv
tv off >/dev/null 2>&1
end
end

if test "$mode" = "off"
echo "2. Verlichting uitzetten..."
_room_lights_off
echo "Alles gestopt."
return 0
end

echo "2. OpenRGB & LedFx config automatisch controleren..."
if not pgrep -x openrgb >/dev/null
openrgb --server --server-port 6742 >/dev/null 2>&1 &
disown 2>/dev/null
sleep 2.0
end
openrgb --client 127.0.0.1:6742 --mode direct >/dev/null 2>&1

test -f ~/.ledfx/config.json.golden; and cp ~/.ledfx/config.json.golden ~/.ledfx/config.json
python3 -c '
import json, pathlib, subprocess
try:
out = subprocess.check_output(["openrgb", "--client", "127.0.0.1:6742", "--list-devices"], timeout=3).decode(errors="ignore")
id_map = {}
for line in out.splitlines():
if ": " in line and line.split(": ", 1)[0].strip().isdigit():
idx, name = line.split(": ", 1)
idx = int(idx.strip())
low = name.lower()
if "keyboard" in low and "pro-gaming-keyboard" not in id_map:
id_map["pro-gaming-keyboard"] = idx
elif "g502" in low and "g502-x-plus" not in id_map:
id_map["g502-x-plus"] = idx
elif "asrock" in low and "asrock-b650m-pro-rs" not in id_map:
id_map["asrock-b650m-pro-rs"] = idx
cfg_p = pathlib.Path.home() / ".ledfx/config.json"
if cfg_p.exists() and id_map:
cfg = json.loads(cfg_p.read_text())
for d in cfg.get("devices", []):
if d.get("id") in id_map:
d["config"]["openrgb_id"] = id_map[d["id"]]
cfg_p.write_text(json.dumps(cfg, indent=2))
except Exception as e:
print("OpenRGB check waarschuwing:", e)
'

bluetoothctl power on >/dev/null 2>&1

if not pactl list sinks short | grep -q "LedFx_Bus"
pactl load-module module-null-sink sink_name=LedFx_Bus sink_properties=device.description="LedFx_Bus" >/dev/null
end

for dest in (pw-link -l | awk '/^LedFx_Bus:monitor_/{found=1; next} found && /^[[:space:]]*\|->/{print $2; next} /^[^[:space:]]/{found=0}')
pw-link -d LedFx_Bus:monitor_FL "$dest" 2>/dev/null
pw-link -d LedFx_Bus:monitor_FR "$dest" 2>/dev/null
end

if test "$mode" = "koptelefoon"
echo "3. Overschakelen naar DT 770 Pro (Ryzen HD Audio)..."
set CARD (pactl list cards short | grep "10_00.6" | awk '{print $2}')
if test -n "$CARD"
pactl set-card-profile $CARD output:analog-stereo 2>/dev/null
end
sleep 0.3
set TARGET_SINK (pactl list sinks short | grep "10_00.6" | awk '{print $2}')
set LED_FLAG "--fast"
else if test "$mode" = "box"
set EXISTING_BOX (pactl list sinks short | grep "bluez_output" | awk '{print $2}')
if test -n "$EXISTING_BOX"
echo "3. Bluetooth-speaker is al actief (alleen routeren naar box)..."
set TARGET_SINK $EXISTING_BOX
else
echo "3. Verbinden met Bluetooth-speaker..."
bluetoothctl connect 40:C1:F6:92:40:F6 >/dev/null 2>&1
sleep 2
set TARGET_SINK (pactl list sinks short | grep "bluez_output" | awk '{print $2}')
end
set LED_FLAG ""
end

if test -n "$TARGET_SINK"
pactl set-default-sink $TARGET_SINK
pw-link LedFx_Bus:monitor_FL "$TARGET_SINK":playback_FL 2>/dev/null
pw-link LedFx_Bus:monitor_FR "$TARGET_SINK":playback_FR 2>/dev/null

set BUS_ID (pactl list sinks short | grep "LedFx_Bus" | awk '{print $1}')
for line in (pactl list sink-inputs short)
set sid (echo $line | awk '{print $1}')
set cur_sink (echo $line | awk '{print $2}')
if test "$cur_sink" != "$BUS_ID"
pactl move-sink-input $sid $TARGET_SINK 2>/dev/null
end
end
end

if test "$noleds" = "true"
echo "4. Govee & Philips Ambilight uitzetten (toetsenbord & muis blijven actief)..."
_room_lights_off
else
echo "4. Govee H6125 BLE & Philips Ambilight starten..."
if functions -q tv
tv wake >/dev/null 2>&1 &
disown 2>/dev/null
end
if test -f ~/govee-ledfx-sync/philips_ambilight_ddp.py
python3 -u ~/govee-ledfx-sync/philips_ambilight_ddp.py </dev/null >/tmp/ambilight_ddp.log 2>&1 &
disown 2>/dev/null
end
~/govee-env/bin/python ~/govee_ledfx.py $LED_FLAG $color_arg > ~/govee_ledfx.log 2>&1 &
disown 2>/dev/null
end

echo "5. LedFx starten en alle virtuals + audio verifiëren..."
if type -q ledfx
ledfx --open-ui > ~/ledfx.log 2>&1 &
disown 2>/dev/null
else if flatpak list 2>/dev/null | grep -qi ledfx
flatpak run com.ledfx.LedFx --open-ui > ~/ledfx.log 2>&1 &
disown 2>/dev/null
else
~/govee-env/bin/ledfx --open-ui > ~/ledfx.log 2>&1 &
disown 2>/dev/null
end

for _i in (seq 1 30)
curl -sf http://127.0.0.1:8888/api/info >/dev/null 2>&1; and break
sleep 0.2
end
sleep 0.5

if test "$noleds" = "true"
for vid in philips-ambilight-tv govee-h6125
curl -s -X PUT "http://127.0.0.1:8888/api/virtuals/$vid" -H "Content-Type: application/json" -d '{"active": false}' >/dev/null 2>&1
end
end

set BUS_SOURCE (pactl list sources short | grep "LedFx_Bus.monitor" | awk '{print $1}')
for so in (pactl list source-outputs short | awk '{print $1}')
pactl move-source-output $so $BUS_SOURCE 2>/dev/null
end

if test -x ~/route_yt_bus.sh
bash -c 'while pgrep -f ledfx >/dev/null; do ~/route_yt_bus.sh; sleep 2; done' >/dev/null 2>&1 &
disown 2>/dev/null
end

python3 -c '
import json, urllib.request
try:
data = json.loads(urllib.request.urlopen("http://127.0.0.1:8888/api/virtuals", timeout=2).read())
v = data.get("virtuals", {})
status = {k: (val.get("active"), val.get("streaming")) for k, val in v.items() if val.get("active")}
print("Status actieve devices:", status)
except Exception as e:
print("Kon virtual status niet uitlezen:", e)
'
echo "Klaar! Modus: $mode (noleds: $noleds $color_arg)"
end
