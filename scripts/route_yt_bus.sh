#!/usr/bin/env bash
# Move every playing audio stream into LedFx_Bus so LedFx and the light bridges hear it.
# LedFx_Bus itself is linked to the real output (headphones / speaker) by angelo.
#
#   route_yt_bus.sh          move streams once
#   route_yt_bus.sh --watch  keep doing it every 2 s while LedFx runs (started by angelo)

route_streams_once() {
    local bus_id
    bus_id=$(pactl list sinks short | awk '/LedFx_Bus/{print $1; exit}')
    [ -z "$bus_id" ] && return 0
    pactl list sink-inputs short | while read -r id sink _rest; do
        if [ "$sink" != "$bus_id" ]; then
            pactl move-sink-input "$id" "$bus_id" 2>/dev/null || true
        fi
    done
}

if [ "${1:-}" = "--watch" ]; then
    while pgrep -f -- '(^|/)ledfx( |$)|com\.ledfx\.LedFx' >/dev/null; do
        route_streams_once
        sleep 2
    done
else
    route_streams_once
fi
