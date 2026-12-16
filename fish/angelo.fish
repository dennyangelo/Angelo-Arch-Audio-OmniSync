# Defined interactively
function angelo --description 'Bedien audio & LedFx sync (koptelefoon | box | off | nolights | noleds | bg | <kleur>)'
set mode ""
set noleds false
set bg_flag ""
set color_arg "--color=purple"
set color_name "purple"
set valid_colors rood red oranje orange geel yellow groen green cyaan cyan blauw blue paars purple pruple roze pink

for arg in $argv
set low (string lower -- $arg)
if contains -- $low koptelefoon box off
set mode $low
else if contains -- $low nolights noleds
set noleds true
else if contains -- $low bg --bg
set bg_flag "--bg"
else if contains -- $low $valid_colors
if test "$low" = "pruple"
set low "purple"
end
set color_name $low
set color_arg "--color=$low"
end
end

if test -z "$mode"
echo "Gebruik: angelo <koptelefoon|box|off> [noleds] [--bg] [kleur]"
return 0
end

for proc in govee_ledfx.py philips_ambilight_ddp.py route_yt_bus.sh parec
pkill -9 -f $proc 2>/dev/null
end
sleep 0.25

function _room_lights_off
~/govee-env/bin/python ~/govee_ledfx.py --off >/dev/null 2>&1 &
python3 -c "import urllib.request, json; [urllib.request.urlopen(urllib.request.Request(f'http://{ip}:1925/6/ambilight/mode', data=json.dumps({'current':'internal'}).encode(), headers={'Content-Type':'application/json'}), timeout=0.4) for ip in ('192.168.2.30','192.168.2.20')]" 2>/dev/null &
if functions -q tv
tv off >/dev/null 2>&1 &
end
wait
end

if test "$mode" = "off"
pkill -9 -f ledfx 2>/dev/null
_room_lights_off
echo "Alles uitgeschakeld."
return 0
end

if not python3 -c "import socket; socket.create_connection(('127.0.0.1', 6742), 0.15).close()" 2>/dev/null
pkill -9 -f openrgb 2>/dev/null
openrgb --server --server-port 6742 >/dev/null 2>&1 &
disown 2>/dev/null
for _i in (seq 1 20)
python3 -c "import socket; socket.create_connection(('127.0.0.1', 6742), 0.15).close()" 2>/dev/null; and break
sleep 0.15
end
end

pactl list sinks short | grep -q "LedFx_Bus"; or pactl load-module module-null-sink sink_name=LedFx_Bus sink_properties=device.description="LedFx_Bus" >/dev/null

for dest in (pw-link -l | awk '/^LedFx_Bus:monitor_/{f=1;next} f && /^[[:space:]]*\|->/{print $2;next} /^[^[:space:]]/{f=0}')
pw-link -d LedFx_Bus:monitor_FL "$dest" 2>/dev/null
pw-link -d LedFx_Bus:monitor_FR "$dest" 2>/dev/null
end

if test "$mode" = "koptelefoon"
set CARD (pactl list cards short | awk '/10_00.6/{print $2}')
test -n "$CARD"; and pactl set-card-profile $CARD output:analog-stereo 2>/dev/null
set TARGET_SINK (pactl list sinks short | awk '/10_00.6/{print $2}')
set LED_FLAG "--fast"
else
bluetoothctl power on >/dev/null 2>&1
set TARGET_SINK (pactl list sinks short | awk '/bluez_output/{print $2}')
if test -z "$TARGET_SINK"
bluetoothctl connect 40:C1:F6:92:40:F6 >/dev/null 2>&1
sleep 1.5
set TARGET_SINK (pactl list sinks short | awk '/bluez_output/{print $2}')
end
set LED_FLAG ""
end

if test -n "$TARGET_SINK"
pactl set-default-sink $TARGET_SINK
pw-link LedFx_Bus:monitor_FL "$TARGET_SINK":playback_FL 2>/dev/null
pw-link LedFx_Bus:monitor_FR "$TARGET_SINK":playback_FR 2>/dev/null
set BUS_ID (pactl list sinks short | awk '/LedFx_Bus/{print $1}')
for line in (pactl list sink-inputs short)
set sid (echo $line | awk '{print $1}')
test (echo $line | awk '{print $2}') != "$BUS_ID"; and pactl move-sink-input $sid $TARGET_SINK 2>/dev/null
end
end

if not curl -sf http://127.0.0.1:8888/api/info >/dev/null 2>&1
test -f ~/.ledfx/config.json.golden; and cp ~/.ledfx/config.json.golden ~/.ledfx/config.json
PULSE_SOURCE=LedFx_Bus.monitor ledfx > ~/ledfx.log 2>&1 &
disown 2>/dev/null
for _i in (seq 1 30)
curl -sf http://127.0.0.1:8888/api/info >/dev/null 2>&1; and break
sleep 0.2
end
end

if test "$noleds" = "true"
_room_lights_off
set ACTIVE_VIDS pro-gaming-keyboard g502-x-plus
set INACTIVE_VIDS philips-ambilight-tv govee-h6125
~/govee-env/bin/python ~/govee_ledfx.py --no-govee --no-hue $bg_flag $LED_FLAG $color_arg > ~/govee_ledfx.log 2>&1 &
disown 2>/dev/null
else
if functions -q tv
tv wake >/dev/null 2>&1 &
disown 2>/dev/null
end
if test -f ~/govee-ledfx-sync/philips_ambilight_ddp.py
python3 -u ~/govee-ledfx-sync/philips_ambilight_ddp.py </dev/null >/tmp/ambilight_ddp.log 2>&1 &
disown 2>/dev/null
end
~/govee-env/bin/python ~/govee_ledfx.py $bg_flag $LED_FLAG $color_arg > ~/govee_ledfx.log 2>&1 &
disown 2>/dev/null
set ACTIVE_VIDS pro-gaming-keyboard philips-ambilight-tv g502-x-plus govee-h6125
set INACTIVE_VIDS
end

for vid in $ACTIVE_VIDS
curl -s -X PUT "http://127.0.0.1:8888/api/virtuals/$vid" -H "Content-Type: application/json" -d '{"active": true}' >/dev/null 2>&1
end
for vid in $INACTIVE_VIDS
curl -s -X PUT "http://127.0.0.1:8888/api/virtuals/$vid" -H "Content-Type: application/json" -d '{"active": false}' >/dev/null 2>&1
end

if test -x ~/route_yt_bus.sh
bash -c 'while pgrep -f ledfx >/dev/null; do ~/route_yt_bus.sh; sleep 2; done' >/dev/null 2>&1 &
disown 2>/dev/null
end

if test "$noleds" = "true"
echo "Klaar! Audio: $mode | Kamerlichten uit (toetsenbord & muis actief: $color_name $bg_flag)"
else
echo "Klaar! Audio: $mode | Kleur: $color_arg $bg_flag"
end
end
