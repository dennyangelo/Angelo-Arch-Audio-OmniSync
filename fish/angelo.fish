# Defined interactively
function angelo --description "Bedien audio & LedFx sync (koptelefoon | box | off | noleds | <kleur>)"
    set mode ""
    set noleds false
    set color_arg "--color=purple"
    set valid_colors rood red oranje orange geel yellow groen green cyaan cyan blauw blue paars purple roze pink

    for arg in $argv
        set low (string lower $arg)
        if test "$low" = "koptelefoon" -o "$low" = "box" -o "$low" = "off"
            set mode $low
        else if test "$low" = "noleds"
            set noleds true
        else if contains -- $low $valid_colors
            set color_arg "--color=$low"
        end
    end

    if test -z "$mode"
        echo "Gebruik: angelo <audio> [noleds] [kleur]"
        return 0
    end

    echo "1. Lichten & LedFx resetten..."
    pkill -9 -f govee_ledfx.py 2>/dev/null
    pkill -9 -f philips_ambilight_ddp.py 2>/dev/null
    pkill -9 -f ledfx 2>/dev/null
    pkill -9 -f route_yt_bus.sh 2>/dev/null
    pkill -9 -f parec 2>/dev/null
    sleep 0.4

    if test "$mode" = "off"
        echo "2. Govee ledstrip uitzetten..."
        ~/govee-env/bin/python ~/govee_ledfx.py --off
        echo "Alles gestopt."
        return 0
    end

    if test -f ~/.ledfx/config.json.golden
        if not python3 -c "import json, os; d=json.load(open(os.path.expanduser(\"~/.ledfx/config.json\"))); assert \"pro-gaming-keyboard\" in str(d)" 2>/dev/null
            cp ~/.ledfx/config.json.golden ~/.ledfx/config.json
        end
    end

    if not python3 -c "import socket; s=socket.create_connection((\"127.0.0.1\", 6742), 0.2); s.close()" 2>/dev/null
        pkill -9 -f openrgb 2>/dev/null
        sleep 0.3
        openrgb --server --server-port 6742 >/dev/null 2>&1 &
        disown
        for _i in (seq 1 30)
            if python3 -c "import socket; s=socket.create_connection((\"127.0.0.1\", 6742), 0.2); s.close()" 2>/dev/null
                sleep 0.5
                break
            end
            sleep 0.2
        end
    end

    bluetoothctl power on >/dev/null 2>&1

    if not pactl list sinks short | grep -q "LedFx_Bus"
        pactl load-module module-null-sink sink_name=LedFx_Bus sink_properties=device.description="LedFx_Bus" >/dev/null
    end

    for dest in (pw-link -l | awk "/^LedFx_Bus:monitor_/{found=1; next} found && /^[[:space:]]*\|->/{print \$2; next} /^[^[:space:]]/{found=0}")
        pw-link -d LedFx_Bus:monitor_FL "$dest" 2>/dev/null
        pw-link -d LedFx_Bus:monitor_FR "$dest" 2>/dev/null
    end

    if test "$mode" = "koptelefoon"
        echo "2. Overschakelen naar DT 770 Pro (Ryzen HD Audio)..."
        set CARD (pactl list cards short | grep "10_00.6" | awk "{print \$2}")
        if test -n "$CARD"
            pactl set-card-profile $CARD output:analog-stereo 2>/dev/null
        end
        sleep 0.3
        set TARGET_SINK (pactl list sinks short | grep "10_00.6" | awk "{print \$2}")
        set LED_FLAG "--fast"
    else if test "$mode" = "box"
        set EXISTING_BOX (pactl list sinks short | grep "bluez_output" | awk "{print \$2}")
        if test -n "$EXISTING_BOX"
            echo "2. Bluetooth-speaker is al actief (alleen routeren naar box)..."
            set TARGET_SINK $EXISTING_BOX
        else
            echo "2. Verbinden met Bluetooth-speaker..."
            bluetoothctl connect 40:C1:F6:92:40:F6 >/dev/null 2>&1
            sleep 2
            set TARGET_SINK (pactl list sinks short | grep "bluez_output" | awk "{print \$2}")
        end
        set LED_FLAG ""
    end

    if test -n "$TARGET_SINK"
        pactl set-default-sink $TARGET_SINK
        pw-link LedFx_Bus:monitor_FL "$TARGET_SINK":playback_FL 2>/dev/null
        pw-link LedFx_Bus:monitor_FR "$TARGET_SINK":playback_FR 2>/dev/null
        set BUS_ID (pactl list sinks short | grep "LedFx_Bus" | awk "{print \$1}")
        for line in (pactl list sink-inputs short)
            set sid (echo $line | awk "{print \$1}")
            set cur_sink (echo $line | awk "{print \$2}")
            if test "$cur_sink" != "$BUS_ID"
                pactl move-sink-input $sid $TARGET_SINK 2>/dev/null
            end
        end
    end

    if test "$noleds" = "true"
        echo "3. Govee ledstrip uitzetten (noleds actief)..."
        ~/govee-env/bin/python ~/govee_ledfx.py --off
    else
        echo "3. Govee H6125 BLE-bridge & Philips Ambilight DDP starten..."
        if functions -q tv
            tv wake >/dev/null 2>&1 &
            disown
        end
        if test -f ~/govee-ledfx-sync/philips_ambilight_ddp.py
            python3 -u ~/govee-ledfx-sync/philips_ambilight_ddp.py </dev/null >/tmp/ambilight_ddp.log 2>&1 &
            disown
        end
        ~/govee-env/bin/python ~/govee_ledfx.py $LED_FLAG $color_arg > ~/govee_ledfx.log 2>&1 &
        disown
    end

    echo "4. LedFx starten en audio koppelen..."
    if type -q ledfx
        ledfx --open-ui > ~/ledfx.log 2>&1 &
        disown
    else if flatpak list 2>/dev/null | grep -qi ledfx
        flatpak run com.ledfx.LedFx --open-ui > ~/ledfx.log 2>&1 &
        disown
    else
        ~/govee-env/bin/ledfx --open-ui > ~/ledfx.log 2>&1 &
        disown
    end

    for _i in (seq 1 40)
        if curl -sf http://127.0.0.1:8888/api/info >/dev/null 2>&1
            break
        end
        sleep 0.25
    end
    sleep 0.5

    set BUS_SOURCE (pactl list sources short | grep "LedFx_Bus.monitor" | awk "{print \$1}")
    set BUS_SOURCE_NAME (pactl list sources short | grep "LedFx_Bus.monitor" | awk "{print \$2}")

    for so in (pactl list source-outputs short | awk "{print \$1}")
        pactl move-source-output $so $BUS_SOURCE 2>/dev/null
    end

    if test -n "$BUS_SOURCE_NAME"
        curl -s -X PUT http://127.0.0.1:8888/api/audio -H "Content-Type: application/json" -d "{\"audio_device\": \"$BUS_SOURCE_NAME\"}" >/dev/null 2>&1
    end

    for vid in pro-gaming-keyboard philips-ambilight-tv g502-x-plus govee-h6125
        curl -s -X PUT "http://127.0.0.1:8888/api/virtuals/$vid" -H "Content-Type: application/json" -d "{\"active\": false}" >/dev/null 2>&1
        sleep 0.1
        curl -s -X PUT "http://127.0.0.1:8888/api/virtuals/$vid" -H "Content-Type: application/json" -d "{\"active\": true}" >/dev/null 2>&1
    end

    if test -x ~/route_yt_bus.sh
        bash -c "while pgrep -f ledfx >/dev/null; do ~/route_yt_bus.sh; sleep 2; done" >/dev/null 2>&1 &
        disown
    end

    echo "Klaar! Modus: $mode (noleds: $noleds $color_arg)"
end
