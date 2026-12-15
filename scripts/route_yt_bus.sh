#!/usr/bin/env bash
BUS_ID=$(pactl list sinks short | awk "/LedFx_Bus/{print \$1; exit}")
[ -z "$BUS_ID" ] && exit 0
pactl list sink-inputs short | while read -r id sink client driver fmt; do
    if [ "$sink" != "$BUS_ID" ]; then
        pactl move-sink-input "$id" "$BUS_ID" 2>/dev/null || true
    fi
done
