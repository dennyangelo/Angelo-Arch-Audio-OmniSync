#!/usr/bin/env python3
"""FX director: drives the LedFx desk devices (and TV virtual) with a preset.

Started by angelo.py in the background. Listens to LedFx_Bus, tracks kicks,
tempo and drops, and lets the chosen preset (presets.py) update the LedFx
effects. Log: ~/.cache/angelo/logs/fx_director.log
"""

import argparse
import signal
import sys
import time

from angelo_common import (
    LedFxError, ledfx_request, load_settings, load_stock_effects, palette_for,
    read_background, setup_logging, split_list,
)
from audio_monitor import AudioLevelMonitor, BeatTracker
from presets import PRESETS, PresetContext, create_preset

log = setup_logging("fx_director")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preset", default="default", choices=sorted(PRESETS))
    parser.add_argument("--color", default="purple")
    parser.add_argument("--bg", action="store_true", help="use the --bg background glow from settings.conf")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--fps", type=float, default=35.0)
    parser.add_argument("--detect", type=float, default=1.0, help="1.0 = normal, 2.0 = wild FX kick in much sooner")
    parser.add_argument("--opacity", type=float, default=1.0, help="global brightness of everything LedFx drives")
    parser.add_argument("--desk", default="", help="comma separated LedFx virtual ids to drive")
    parser.add_argument("--tv", default="", help="LedFx virtual id of the TV (empty = leave the TV alone)")
    parser.add_argument("--philips", action="store_true",
                        help="drive the Philips Ambilight via its color styles (kicks / hard parts)")
    return parser.parse_args()


def wait_for_ledfx(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            return ledfx_request("GET", "/virtuals", timeout=0.4).get("virtuals", {})
        except LedFxError:
            time.sleep(0.2)
    return None


CONTROL_PORT = 4050      # 'angelo tv sync' talks to the running director here


def main():
    args = parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    settings = load_settings()
    bg_hex, bg_brightness = read_background(settings, args.bg)
    background_targets = [t.lower() for t in split_list(settings.get("background", "devices"))]

    virtuals = wait_for_ledfx(20)
    if virtuals is None:
        log.error("LedFx API (127.0.0.1:8888) did not come up within 20 s; desk effects not applied")
        return 1

    desk = [v for v in split_list(args.desk) if v in virtuals]
    missing = [v for v in split_list(args.desk) if v not in virtuals]
    if missing:
        log.warning("These virtuals are in config/ledfx_stock.json but not in LedFx: %s", missing)
    tv = args.tv if args.tv in virtuals else None

    ctx = PresetContext(
        palette=palette_for(args.color), color_name=args.color,
        background_enabled=args.bg, background_hex=bg_hex, background_brightness=bg_brightness,
        background_targets=background_targets, speed=args.speed, detect=args.detect, opacity=args.opacity,
        desk_virtuals=desk, tv_virtual=tv, stock_effects=load_stock_effects(), logger=log,
    )
    try:
        # Opacity = LedFx global brightness: everything (keyboard, mouse, TV) dimmer, effects untouched.
        ledfx_request("PUT", "/config", {"global_brightness": max(0.05, min(1.0, args.opacity))})
    except LedFxError as exc:
        log.warning("Could not set opacity %.0f%%: %s", args.opacity * 100, exc)
    ctx.tv_styles = None
    ctx.tv_side = settings.get("govee", "tv_side", fallback="adapter").strip().lower()
    if args.philips:
        from philips_tv import AmbilightColor, PhilipsTV
        try:
            latency = max(0.0, min(400.0, float(settings.get("tv", "latency_ms", fallback="150")))) / 1000.0
        except ValueError:
            latency = None
        ctx.tv_styles = AmbilightColor(PhilipsTV.from_settings(log, settings), log, latency)
        ctx.tv_styles.wake = settings.getboolean("tv", "keep_awake", fallback=True)
        ctx.tv_styles.start(settings.getboolean("tv", "screen_off_if_tv_was_off", fallback=True))
    try:
        ctx.tv_brightness = max(0.05, min(1.0, float(
            settings.get("tv", "brightness", fallback="100").strip().rstrip("%")) / 100.0))
    except ValueError:
        ctx.tv_brightness = 1.0
    ctx.tv_strobe = settings.getboolean("tv", "strobe", fallback=True)
    # keyboard / mouse unplugged and plugged back in -> point LedFx at the live OpenRGB device again
    import threading
    from rgb_repair import watch
    threading.Thread(target=watch, args=(log,), daemon=True, name="rgb-watch").start()
    preset = create_preset(args.preset)
    log.info("Starting preset=%s color=%s bg=%s(%s @ %.2f) speed=%.2f detect=%.2f opacity=%.2f desk=%s tv=%s",
             args.preset, args.color, args.bg, bg_hex, bg_brightness, args.speed, args.detect, args.opacity, desk, tv)
    preset.start(ctx)

    monitor = AudioLevelMonitor(logger=log).start()
    beats = BeatTracker(monitor.levels)
    ctx.beats = beats  # presets can read beats.activity / beats.recent_kicks
    ctx.virtual_pixels = {vid: info.get("pixel_count", 0) for vid, info in virtuals.items()}
    frame_seconds = 1.0 / max(10.0, args.fps)
    # control channel for 'angelo tv sync': test + set the TV delay live
    import json as _json
    import socket as _socket
    control = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    try:
        control.bind(("127.0.0.1", CONTROL_PORT))
    except OSError as exc:
        log.warning("control port %d busy (%s): 'angelo tv sync' won't reach this run", CONTROL_PORT, exc)
    control.setblocking(False)
    ctx.calibrate_until = 0.0
    while True:
        now = time.time()
        while True:
            try:
                msg = _json.loads(control.recv(512))
            except (BlockingIOError, OSError, ValueError):
                break
            if ctx.tv_styles is not None and "latency_ms" in msg:
                ctx.tv_styles.base_latency = max(0.0, min(0.6, float(msg["latency_ms"]) / 1000.0))
                ctx.tv_styles.LATENCY = ctx.tv_styles.base_latency
            if msg.get("cmd") == "calibrate":
                if now >= ctx.calibrate_until:
                    log.info("TV sync test: started (latency %s ms)", msg.get("latency_ms"))
                ctx.calibrate_until = now + 2.0      # keeps running while 'angelo tv sync' pings
            elif msg.get("cmd") == "latency":
                log.info("TV delay set live: %s ms", msg.get("latency_ms"))
        tempo_mult, climax_level, kick_onset = beats.update(now)
        if now < ctx.calibrate_until:
            preset.calibrate_frame(ctx, now)
            time.sleep(frame_seconds)
            continue
        try:
            preset.on_frame(ctx, tempo_mult, climax_level, kick_onset, now)
        except Exception:  # noqa: BLE001 - keep the lights running, but record it
            log.exception("Preset %s failed on a frame", args.preset)
            time.sleep(1.0)
        time.sleep(frame_seconds)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        log.exception("fx_director crashed")
        sys.exit(1)
