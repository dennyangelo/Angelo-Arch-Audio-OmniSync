function angelo --description "Bedien audio & LedFx sync (koptelefoon | box | off | nolights | noleds | bg | <kleur>)"
    set mode ""
    set noleds "false"
    set bg_flag ""
    set color_name "purple"
    set valid_colors rood red oranje orange geel yellow groen green cyaan cyan blauw blue paars purple pruple roze pink

    for arg in $argv
        set low (string lower -- $arg)
        if contains -- $low koptelefoon box off
            set mode $low
        else if contains -- $low nolights noleds
            set noleds "true"
        else if contains -- $low bg --bg
            set bg_flag "--bg"
        else if contains -- $low $valid_colors
            if test "$low" = "pruple"
                set low "purple"
            end
            set color_name $low
        end
    end

    if test -z "$mode"
        echo "Gebruik: angelo <koptelefoon|box|off> [noleds] [--bg] [kleur]"
        return 0
    end

    if test "$mode" != "off"
        pactl list sinks short | grep -q "LedFx_Bus"; or pactl load-module module-null-sink sink_name=LedFx_Bus sink_properties=device.description="LedFx_Bus" >/dev/null
        for dest in (pw-link -l | awk "/^LedFx_Bus:monitor_/{f=1;next} f && /^[[:space:]]*\|->/{print \$2;next} /^[^[:space:]]/{f=0}")
            pw-link -d LedFx_Bus:monitor_FL "$dest" 2>/dev/null
            pw-link -d LedFx_Bus:monitor_FR "$dest" 2>/dev/null
        end

        if test "$mode" = "koptelefoon"
            set CARD (pactl list cards short | awk "/10_00.6/{print \$2}")
            test -n "$CARD"; and pactl set-card-profile $CARD output:analog-stereo 2>/dev/null
            set TARGET_SINK (pactl list sinks short | awk "/10_00.6/{print \$2}")
        else
            bluetoothctl power on >/dev/null 2>&1
            set TARGET_SINK (pactl list sinks short | awk "/bluez_output/{print \$2}")
            if test -z "$TARGET_SINK"
                bluetoothctl connect 40:C1:F6:92:40:F6 >/dev/null 2>&1
                sleep 1.5
                set TARGET_SINK (pactl list sinks short | awk "/bluez_output/{print \$2}")
            end
        end

        if test -n "$TARGET_SINK"
            pactl set-default-sink $TARGET_SINK
            pw-link LedFx_Bus:monitor_FL "$TARGET_SINK":playback_FL 2>/dev/null
            pw-link LedFx_Bus:monitor_FR "$TARGET_SINK":playback_FR 2>/dev/null
            set BUS_ID (pactl list sinks short | awk "/LedFx_Bus/{print \$1}")
            for line in (pactl list sink-inputs short)
                set sid (echo $line | awk "{print \$1}")
                test (echo $line | awk "{print \$2}") != "$BUS_ID"; and pactl move-sink-input $sid $TARGET_SINK 2>/dev/null
            end
        end
    end

    python3 ~/govee-ledfx-sync/angelo_start.py "$mode" "$noleds" "$color_name" "$bg_flag"
end
