import asyncio
import colorsys
import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from collections import defaultdict, deque
from bleak import BleakClient

MAC_ADDRESS = "D4:AD:FC:6C:F4:D2"
WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
UDP_PORT = 4048

FAST_MODE = "--fast" in sys.argv
MAX_FPS = 60 if FAST_MODE else 35
MAX_PACKETS_PER_FRAME = 4 if FAST_MODE else 3
COLOR_THRESHOLD = 8
SWITCH_FADE_SEC = 0.55

BASE_PALETTES = {
    "geel":   ((102, 58, 0),    (255, 178, 0),   (255, 255, 255)),
    "oranje": ((110, 26, 0),   (255, 95, 0),    (255, 255, 255)),
    "rood":   ((90, 0, 0),     (255, 0, 0),     (255, 255, 255)),
    "roze":   ((100, 0, 58),   (255, 10, 150),  (255, 255, 255)),
    "paars":  ((72, 12, 130), (168, 45, 255), (255, 255, 255)),
    "blauw":  ((0, 14, 125),   (0, 80, 255),    (255, 255, 255)),
    "cyaan":  ((0, 75, 105),   (0, 225, 255),   (255, 255, 255)),
    "groen":  ((0, 88, 8),     (0, 255, 40),    (255, 255, 255)),
}

PALETTES = {
    **BASE_PALETTES,
    "yellow": BASE_PALETTES["geel"],
    "orange": BASE_PALETTES["oranje"],
    "red":    BASE_PALETTES["rood"],
    "pink":   BASE_PALETTES["roze"],
    "purple": BASE_PALETTES["paars"],
    "blue":   BASE_PALETTES["blauw"],
    "cyan":   BASE_PALETTES["cyaan"],
    "green":  BASE_PALETTES["groen"],
}

ACTIVE_PALETTE = PALETTES.get("purple", ((72, 12, 130), (168, 45, 255), (255, 255, 255)))
ACTIVE_COLOR_NAME = "geen"
BG_HEX = "#544950"
BG_BRIGHTNESS = 0.40
for arg in sys.argv:
    if arg.startswith("--bg="):
        val = arg.split("=", 1)[1].strip()
        if val.startswith("#") and len(val) == 7:
            BG_HEX = val
        elif val.lower() in ("off", "black", "zwart", "none"):
            BG_HEX = "#544950"
            BG_BRIGHTNESS = 0.40
    elif arg.startswith("--bg-bright="):
        try:
            BG_BRIGHTNESS = max(0.0, min(1.0, float(arg.split("=", 1)[1])))
        except ValueError:
            pass
for idx, arg in enumerate(sys.argv[1:], start=1):
    val = None
    if arg.startswith("--color="):
        val = arg.split("=", 1)[1].strip().lower()
    elif arg == "--color" and idx + 1 < len(sys.argv):
        val = sys.argv[idx + 1].strip().lower()
    elif arg.lower() in PALETTES:
        val = arg.lower()
    if val and val in PALETTES:
        ACTIVE_PALETTE = PALETTES[val]
        ACTIVE_COLOR_NAME = val

def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)

AUDIO_STATE = {
    "rms": 0.0,
    "sub_808": 0.0,
    "kick_punch": 0.0,
    "mid_high": 0.0,
    "active": False,
}

def start_real_audio_monitor():
    def worker():
        try:
            cmd = [
                "parec", "--device=LedFx_Bus.monitor",
                "--format=s16le", "--rate=16000", "--channels=1",
                "--latency-msec=12", "--property=node.dont-reconnect=true"
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            chunk_bytes = 512
            lp_sub = 0.0
            lp_kick = 0.0
            alpha_sub = 0.028
            alpha_kick = 0.068

            while True:
                raw = proc.stdout.read(chunk_bytes)
                if not raw or len(raw) < chunk_bytes:
                    break
                samples = struct.unpack("<256h", raw)
                sum_sq = 0.0
                sub_sq = 0.0
                punch_sq = 0.0
                high_sq = 0.0
                for s in samples:
                    x = s / 32768.0
                    sum_sq += x * x
                    lp_sub += alpha_sub * (x - lp_sub)
                    lp_kick += alpha_kick * (x - lp_kick)
                    sub_sq += lp_sub * lp_sub
                    band_punch = lp_kick - lp_sub
                    punch_sq += band_punch * band_punch
                    band_high = x - lp_kick
                    high_sq += band_high * band_high

                rms = math.sqrt(sum_sq / 256.0)
                sub_808 = math.sqrt(sub_sq / 256.0) * 3.1
                kick_punch = math.sqrt(punch_sq / 256.0) * 3.4
                mid_high = math.sqrt(high_sq / 256.0)

                if rms > 0.0015:
                    AUDIO_STATE["rms"] = rms
                    AUDIO_STATE["sub_808"] = sub_808
                    AUDIO_STATE["kick_punch"] = kick_punch
                    AUDIO_STATE["mid_high"] = mid_high
                    AUDIO_STATE["active"] = True
                else:
                    AUDIO_STATE["rms"] = 0.0
                    AUDIO_STATE["active"] = False
        except Exception:
            AUDIO_STATE["active"] = False

    t = threading.Thread(target=worker, daemon=True)
    t.start()

def lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )

def lerp_float(c1, c2, t):
    return (
        c1[0] + (c2[0] - c1[0]) * t,
        c1[1] + (c2[1] - c1[1]) * t,
        c1[2] + (c2[2] - c1[2]) * t,
    )

def shift_hue_within_palette(rgb, zone_group, frame_counter, tempo_mult, energy_boost):
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    max_swing = 0.016 if (0.11 <= h <= 0.22) else 0.030
    swing = (max_swing * 0.65) + (max_swing * 0.55 * energy_boost)
    # Groepeer per 3 LEDs zodat BLE-pakketten samengevoegd worden (veel hogere echte FPS!)
    wave = math.sin(frame_counter * 1.15 * tempo_mult + zone_group * 1.4)
    h_shifted = (h + wave * swing) % 1.0
    nr, ng, nb = colorsys.hsv_to_rgb(h_shifted, s, v)
    return (int(nr * 255), int(ng * 255), int(nb * 255))

def map_to_palette(r, g, b):
    if ACTIVE_PALETTE is None or (r == 0 and g == 0 and b == 0):
        return r, g, b
    lum = max(r, g, b) / 255.0
    c_dark, c_mid, c_light = ACTIVE_PALETTE
    if lum < 0.60:
        t = lum / 0.60
        return lerp_color((0, 0, 0), c_dark, t / 0.35) if t < 0.35 else lerp_color(c_dark, c_mid, (t - 0.35) / 0.65)
    else:
        t = smoothstep((lum - 0.60) / 0.40)
        return lerp_color(c_mid, c_light, t)

def map_to_govee_palette(r, g, b, kick_env, sub_glow, climax_level, dim_scale, pixel_idx, frame_counter, strobe_on, tempo_mult):
    if ACTIVE_PALETTE is None or (r == 0 and g == 0 and b == 0):
        return r, g, b, 0.0

    lum = min(1.0, ((max(r, g, b) / 255.0) * dim_scale) + (sub_glow * 0.24))
    c_dark, c_mid, c_light = ACTIVE_PALETTE

    zone_group = pixel_idx // 3
    if lum < 0.24:
        base_col = lerp_color((0, 0, 0), c_dark, smoothstep(lum / 0.24))
    else:
        raw_mid = lerp_color(c_dark, c_mid, smoothstep((lum - 0.24) / 0.76))
        base_col = shift_hue_within_palette(raw_mid, zone_group, frame_counter, tempo_mult, climax_level)

    # Snelle kleur-knippering bij hoge punch/climax
    if (kick_env > 0.28 or climax_level > 0.32) and not strobe_on:
        dip_amount = min(0.82, 0.48 + climax_level * 0.34)
        base_col = lerp_color(base_col, c_dark, dip_amount)
        base_col = (int(base_col[0] * 0.50), int(base_col[1] * 0.50), int(base_col[2] * 0.50))

    # Directe, felle witte kick- & piek-doorbraak (niet meer geblokkeerd door strobe_on op kicks!)
    pixel_peak = smoothstep(max(0.0, (lum - 0.34) / 0.50))
    kick_white = kick_env * (0.65 + 0.35 * climax_level) * (0.45 + 0.55 * pixel_peak)
    climax_white = (smoothstep(max(0.0, (climax_level - 0.42) / 0.58)) * pixel_peak) if strobe_on else 0.0
    white_amount = min(1.0, max(kick_white, climax_white))

    if white_amount > 0.01:
        base_col = lerp_color(base_col, c_light, white_amount)

    return base_col[0], base_col[1], base_col[2], white_amount

def map_hex(hex_str):
    h = hex_str.lstrip("#")
    if len(h) != 6:
        return hex_str
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    nr, ng, nb = map_to_palette(r, g, b)
    return f"#{nr:02x}{ng:02x}{nb:02x}"

def map_rgb_str(match):
    r, g, b = int(match.group(1)), int(match.group(2)), int(match.group(3))
    nr, ng, nb = map_to_palette(r, g, b)
    return f"rgb({nr}, {ng}, {nb})"

def put_ledfx_effect(base, vid, etype, cfg, timeout=0.6):
    payload = json.dumps({"type": etype, "config": cfg}).encode("utf-8")
    put_req = urllib.request.Request(
        f"{base}/{vid}/effects",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="PUT"
    )
    urllib.request.urlopen(put_req, timeout=timeout)

def build_dynamic_white_gradient(hex_dark, hex_mid, climax_level):
    if climax_level >= 0.55:
        return (
            f"linear-gradient(90deg, {BG_HEX} 0%, {hex_dark} 12%, {hex_mid} 24%, #ffffff 32%, "
            f"{BG_HEX} 37%, {hex_mid} 48%, #ffffff 58%, {hex_dark} 66%, #ffffff 76%, {BG_HEX} 81%, {hex_mid} 90%, #ffffff 100%)"
        )
    elif climax_level >= 0.28:
        return (
            f"linear-gradient(90deg, {BG_HEX} 0%, {hex_dark} 18%, {hex_mid} 42%, #ffffff 52%, "
            f"{BG_HEX} 57%, {hex_mid} 72%, #ffffff 84%, {hex_dark} 92%, #ffffff 100%)"
        )
    else:
        return f"linear-gradient(90deg, {BG_HEX} 0%, {hex_dark} 20%, {hex_mid} 74%, #ffffff 100%)"

def build_mouse_gradient(hex_dark, hex_mid, climax_level):
    if climax_level >= 0.70:
        return f"linear-gradient(90deg, {hex_mid} 0%, #ffffff 45%, {hex_dark} 75%, #ffffff 100%)"
    return f"linear-gradient(90deg, {hex_mid} 0%, {hex_mid} 55%, #ffffff 100%)"


if "--bg" in sys.argv or "bg" in sys.argv:
    BG_HEX = "#ffffff"
    BG_BRIGHTNESS = 0.18

def wait_and_sync_ledfx_devices(tempo_mult=1.0, climax_level=0.0):
    for _ in range(30):
        try:
            urllib.request.urlopen("http://127.0.0.1:8888/api/virtuals", timeout=0.3)
            break
        except Exception:
            time.sleep(0.25)
    sync_ledfx_devices_color(tempo_mult, climax_level)

def sync_ledfx_devices_color(tempo_mult=1.0, climax_level=0.0):
    stock_file = os.path.expanduser("~/ledfx_stock.json")
    base = "http://" + "127.0.0.1" + ":8888/api/virtuals"
    if not os.path.exists(stock_file):
        return
    try:
        with open(stock_file, "r") as sf:
            stock_data = json.load(sf)


        c_dark, c_mid, _ = ACTIVE_PALETTE
        hex_dark = f"#{c_dark[0]:02x}{c_dark[1]:02x}{c_dark[2]:02x}"
        hex_mid = f"#{c_mid[0]:02x}{c_mid[1]:02x}{c_mid[2]:02x}"

        dyn_grad = build_dynamic_white_gradient(hex_dark, hex_mid, climax_level)
        mouse_grad = build_mouse_gradient(hex_dark, hex_mid, climax_level)

        skip_hue = ("--no-hue" in sys.argv or "--no-govee" in sys.argv)
        for vid, eff in stock_data.items():
            if vid == "govee-h6125":
                continue
            if skip_hue and ("philips" in vid.lower() or "hue" in vid.lower()):
                continue
            orig_type = eff.get("type")
            if not orig_type:
                continue

            is_logo = ("logo" in vid.lower())
            is_keyboard = ("keyboard" in vid.lower() and not is_logo)
            cfg = eff.get("config", {}).copy()

            if "gradient_name" in cfg:
                cfg["gradient_name"] = ""

            if is_logo or not is_keyboard:
                etype = "wavelength"
                cfg["gradient"] = (
                    f"linear-gradient(90deg, {hex_dark} 0%, {hex_mid} 38%, #ffffff 74%, #ffffff 100%)"
                    if climax_level >= 0.35 else
                    f"linear-gradient(90deg, {hex_dark} 0%, {hex_mid} 55%, #ffffff 92%, {hex_dark} 100%)"
                )
                cfg["gradient_roll"] = round((2.4 + climax_level * 6.5) * tempo_mult, 2)
                cfg["blur"] = 0.0 if is_logo else 1.45
                cfg["brightness"] = 1.0
                cfg["mirror"] = False
                cfg["flip"] = False
                cfg["diag"] = True
                cfg["rgb_mix"] = 0
                cfg["background_color"] = "#ffffff" if ("--bg" in sys.argv or "bg" in sys.argv) else hex_dark
                cfg["background_brightness"] = 0.45 if ("--bg" in sys.argv or "bg" in sys.argv) else round(min(0.60, 0.32 + climax_level * 0.25), 2)
            else:
                etype = "wavelength"
                cfg["gradient"] = dyn_grad
                cfg["gradient_roll"] = round((4.5 + climax_level * 14.5) * tempo_mult, 2)
                cfg["blur"] = round(max(0.10, 0.78 - climax_level * 0.65), 2)
                cfg["brightness"] = 1.0
                cfg["background_color"] = "#ffffff" if ("--bg" in sys.argv or "bg" in sys.argv) else BG_HEX
                cfg["background_brightness"] = 0.45 if ("--bg" in sys.argv or "bg" in sys.argv) else round(min(1.0, BG_BRIGHTNESS + climax_level * 0.15), 2)

            put_ledfx_effect(base, vid, etype, cfg)

        if tempo_mult == 1.0 and climax_level == 0.0:
            print(f"Kleur {ACTIVE_COLOR_NAME} + snelle BLE witte punch actief!", flush=True)
    except Exception as e:
        print(f"API fout: {e}", flush=True)

def build_packet(bytes_list):
    cmd = bytearray(bytes_list + [0x00] * (19 - len(bytes_list)))
    checksum = 0
    for byte in cmd:
        checksum ^= byte
    cmd.append(checksum)
    return cmd

def build_mask_color(r, g, b, mask):
    mask_low = mask & 0xFF
    mask_high = (mask >> 8) & 0xFF
    return build_packet([0x33, 0x05, 0x15, 0x01, r, g, b, 0x00, 0x00, 0x00, 0x00, 0x00, mask_low, mask_high])

def color_diff(c1, c2):
    if c1 is None or c2 is None:
        return 999
    return abs(c1[0] - c2[0]) + abs(c1[1] - c2[1]) + abs(c1[2] - c2[2])

async def force_ble_release():
    try:
        proc = await asyncio.create_subprocess_exec(
            "bluetoothctl", "disconnect", MAC_ADDRESS,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=1.0)
        await asyncio.sleep(0.15)
    except Exception:
        pass

async def safe_write(client, packet):
    await asyncio.wait_for(client.write_gatt_char(WRITE_UUID, packet, response=False), timeout=0.20)

async def turn_off_strip():
    await force_ble_release()
    try:
        async with BleakClient(MAC_ADDRESS, timeout=4.0) as client:
            await safe_write(client, build_packet([0x33, 0x01, 0x00]))
            await asyncio.sleep(0.15)
            print("Govee H6125 uitgezet.", flush=True)
    except Exception as e:
        print(f"Kon strip niet uitzetten ({type(e).__name__})", flush=True)

async def main():
    start_real_audio_monitor()
    wait_and_sync_ledfx_devices(1.0, 0.0)

    if "--off" in sys.argv:
        await turn_off_strip()
        return

    if "--no-govee" in sys.argv:
        print("No-Govee modus actief: vloeiende FX + static bg fallback.", flush=True)
        bg_on = ("--bg" in sys.argv or "bg" in sys.argv)
        last_mode = None
        silent_since = 0.0
        while True:
            try:
                urllib.request.urlopen("http://127.0.0.1:8888/api/info", timeout=0.25)
            except Exception:
                await asyncio.sleep(0.25)
                continue
            rms = AUDIO_STATE.get("rms", 0.0)
            now = time.time()
            if bg_on and rms < 0.002:
                if silent_since == 0.0:
                    silent_since = now
                if last_mode != "bg" and (now - silent_since) >= 0.45:
                    for vid in ("pro-gaming-keyboard", "g502-x-plus"):
                        put_ledfx_effect("http://127.0.0.1:8888/api/virtuals", vid, "singleColor", {"color": "#737373", "brightness": 1.0})
                    last_mode = "bg"
            else:
                silent_since = 0.0
                if last_mode != "fx":
                    sync_ledfx_devices_color(1.2, 0.55)
                    last_mode = "fx"
            await asyncio.sleep(0.15)

    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("::", UDP_PORT))
    sock.setblocking(False)

    while True:
        try:
            await force_ble_release()
            print(f"Verbinden met H6125 ({MAC_ADDRESS})...", flush=True)
            async with BleakClient(MAC_ADDRESS, timeout=4.5) as client:
                await asyncio.sleep(0.15)
                await safe_write(client, build_packet([0x33, 0x01, 0x01]))
                await asyncio.sleep(0.1)
                print(f"Verbonden! Kleur: {ACTIVE_COLOR_NAME} | High-FPS BLE White Punch ({MAX_FPS} FPS)...", flush=True)

                connect_time = time.time()
                last_sent = 0
                min_interval = 1.0 / MAX_FPS
                prev_pixels = [None] * 15
                smooth_state = [None] * 15
                frame_counter = 0

                strobe_phase = 0.0
                last_frame_time = time.time()

                short_energy = deque(maxlen=20)
                long_energy = deque(maxlen=90)
                kick_timestamps = deque(maxlen=16)

                ema_punch = 0.05
                ema_rms = 0.06
                ema_sub = 0.06
                prev_punch = 0.0

                smoothed_tempo = 1.0
                tempo_smooth_2 = 1.0
                kick_env = 0.0
                sub_glow = 0.0
                climax_level = 0.0
                dim_scale = 0.55
                last_ledfx_push = 0.0
                last_pushed_bucket = -1

                while client.is_connected:
                    now = time.time()
                    latest_data = None

                    while True:
                        try:
                            data, _ = sock.recvfrom(1024)
                            if len(data) >= 13:
                                latest_data = data
                        except BlockingIOError:
                            break

                    if latest_data is not None and (now - last_sent) >= min_interval:
                        dt = min(0.1, max(0.001, now - last_frame_time))
                        last_frame_time = now
                        frame_counter += 1

                        num_pixels = min(15, (len(latest_data) - 10) // 3)
                        changes = []

                        frame_lums = []
                        for i in range(num_pixels):
                            idx = 10 + (i * 3)
                            frame_lums.append(max(latest_data[idx], latest_data[idx+1], latest_data[idx+2]) / 255.0)

                        peak_energy = max(frame_lums) if frame_lums else 0.0
                        mean_energy = (sum(frame_lums) / len(frame_lums)) if frame_lums else 0.0
                        full_pixels = sum(1 for l in frame_lums if l >= 0.78) / max(1, num_pixels)

                        avg_short = (sum(short_energy) / len(short_energy)) if short_energy else mean_energy
                        short_energy.append(mean_energy)
                        long_energy.append(mean_energy)

                        if len(long_energy) >= 10:
                            dynamic_spread = max(long_energy) - min(long_energy)
                        else:
                            dynamic_spread = 0.25

                        transient = max(0.0, mean_energy - avg_short)

                        real_rms = AUDIO_STATE["rms"]
                        real_sub = AUDIO_STATE["sub_808"]
                        real_punch = AUDIO_STATE["kick_punch"]
                        real_mid_high = AUDIO_STATE["mid_high"]

                        if AUDIO_STATE["active"]:
                            ema_rms = ema_rms + (real_rms - ema_rms) * (0.04 if real_rms > ema_rms else 0.012)
                            ema_punch = ema_punch + (real_punch - ema_punch) * (0.06 if real_punch > ema_punch else 0.018)
                            ema_sub = ema_sub + (real_sub - ema_sub) * (0.05 if real_sub > ema_sub else 0.015)

                        target_sub = min(1.0, max(0.0, (real_sub - ema_sub * 0.65) / max(0.06, ema_sub * 1.1))) if AUDIO_STATE["active"] else 0.0
                        sub_glow = sub_glow + (target_sub - sub_glow) * 0.24

                        punch_rising = (real_punch - prev_punch) > max(0.012, ema_punch * 0.14)
                        punch_above_avg = real_punch >= max(0.035, ema_punch * 1.24)
                        not_pure_vocal = (real_punch / max(0.015, real_punch + real_mid_high * 0.75)) >= 0.36

                        is_punch_hit = AUDIO_STATE["active"] and punch_rising and punch_above_avg and not_pure_vocal
                        udp_kick_rising = (not AUDIO_STATE["active"]) and transient >= 0.13 and peak_energy >= 0.86 and full_pixels >= 0.32
                        prev_punch = real_punch

                        is_kick_onset = False
                        kick_power = 0.0
                        if is_punch_hit or udp_kick_rising:
                            if not kick_timestamps or (now - kick_timestamps[-1]) >= 0.16:
                                kick_timestamps.append(now)
                                is_kick_onset = True
                                if AUDIO_STATE["active"]:
                                    rel_strength = real_punch / max(0.03, ema_punch * 1.55)
                                    kick_power = min(1.0, max(0.45, rel_strength * 0.85))
                                else:
                                    kick_power = min(1.0, max(0.45, transient * 4.2))

                        valid_kicks = [t for t in kick_timestamps if (now - t) <= 2.2]
                        if len(valid_kicks) >= 2:
                            intervals = [valid_kicks[k] - valid_kicks[k - 1] for k in range(1, len(valid_kicks))]
                            intervals.sort()
                            mid_int = intervals[len(intervals) // 2]
                            raw_tempo = max(0.75, min(1.60, 0.468 / max(0.24, mid_int)))
                        else:
                            raw_tempo = 0.78

                        smoothed_tempo = smoothed_tempo + (raw_tempo - smoothed_tempo) * 0.06
                        tempo_smooth_2 = tempo_smooth_2 + (smoothed_tempo - tempo_smooth_2) * 0.10
                        tempo_mult = tempo_smooth_2

                        recent_kicks = sum(1 for t in valid_kicks if (now - t) <= 1.6)

                        if AUDIO_STATE["active"]:
                            rel_vol = min(1.0, max(0.0, (real_rms - ema_rms * 0.55) / max(0.04, ema_rms * 0.85)))
                            rel_punch_lvl = min(1.0, max(0.0, (real_punch - ema_punch * 0.60) / max(0.04, ema_punch * 0.95)))
                            intensity = min(1.0, (rel_vol * 0.45) + (rel_punch_lvl * 0.35) + (recent_kicks * 0.06))
                        else:
                            intensity = min(1.0, (recent_kicks * 0.16) + (dynamic_spread * 1.1))

                        target_dim = 0.38 + (0.62 * max(intensity, sub_glow * 0.75))
                        dim_scale = dim_scale + (target_dim - dim_scale) * 0.08

                        # Snellere kick-attack & snellere decay zodat opeenvolgende witte flitsen scherp loskomen
                        if is_kick_onset:
                            kick_env = max(kick_env, kick_power)
                        else:
                            kick_env *= 0.46

                        if AUDIO_STATE["active"]:
                            energy_surge = max(0.0, (real_rms / max(0.02, ema_rms) - 1.08) / 0.35)
                            tempo_gate = max(0.0, (tempo_mult - 0.98) / 0.38)
                            kick_density_gate = max(0.0, (recent_kicks - 2.5) / 2.2)
                            raw_climax = min(1.0, energy_surge * tempo_gate * kick_density_gate)
                        else:
                            raw_climax = max(0.0, (intensity - 0.58) / 0.42)
                        raw_climax = min(1.0, raw_climax)

                        if raw_climax > climax_level:
                            climax_level = climax_level + (raw_climax - climax_level) * 0.25
                        else:
                            climax_level = climax_level + (raw_climax - climax_level) * 0.09

                        climax_bucket = 2 if climax_level >= 0.55 else (1 if climax_level >= 0.35 else 0)
                        if ACTIVE_PALETTE is not None and (now - last_ledfx_push) >= 1.1:
                            if climax_bucket != last_pushed_bucket:
                                asyncio.get_running_loop().run_in_executor(
                                    None, sync_ledfx_devices_color, round(tempo_mult, 2), round(climax_level, 2)
                                )
                                last_pushed_bucket = climax_bucket
                                last_ledfx_push = now

                        strobe_hz = (24.0 + climax_level * 22.0) * tempo_mult
                        strobe_phase = (strobe_phase + dt * strobe_hz) % 1.0
                        strobe_on = strobe_phase < 0.50

                        in_fast_fx = (kick_env > 0.20 or climax_level > 0.28 or peak_energy > 0.80)
                        attack_alpha = 0.96 if in_fast_fx else min(0.65, 0.45 * tempo_mult)
                        decay_alpha = 0.78 if in_fast_fx else min(0.35, 0.22 * tempo_mult)
                        neighbor_blend = 0.04 if in_fast_fx else 0.12
                        fade_progress = smoothstep(min(1.0, (now - connect_time) / SWITCH_FADE_SEC))

                        raw_targets = []
                        for i in range(num_pixels):
                            idx = 10 + (i * 3)
                            raw_targets.append(
                                map_to_govee_palette(
                                    latest_data[idx], latest_data[idx+1], latest_data[idx+2],
                                    kick_env, sub_glow, climax_level, dim_scale, i, frame_counter, strobe_on, tempo_mult
                                )
                            )

                        for i in range(num_pixels):
                            rt = raw_targets[i]
                            target_rgb = (rt[0], rt[1], rt[2])
                            white_amt = rt[3]

                            if neighbor_blend > 0.0 and white_amt < 0.25:
                                left = raw_targets[i - 1][:3] if i > 0 else target_rgb
                                right = raw_targets[i + 1][:3] if i < num_pixels - 1 else target_rgb
                                c_weight = 1.0 - (2.0 * neighbor_blend)
                                target_rgb = (
                                    left[0] * neighbor_blend + target_rgb[0] * c_weight + right[0] * neighbor_blend,
                                    left[1] * neighbor_blend + target_rgb[1] * c_weight + right[1] * neighbor_blend,
                                    left[2] * neighbor_blend + target_rgb[2] * c_weight + right[2] * neighbor_blend,
                                )

                            # Bypass trage smoothing op witte pieken zodat ze zonder vertraging flitsen
                            if smooth_state[i] is None or white_amt >= 0.35:
                                smooth_state[i] = (
                                    target_rgb[0] * fade_progress,
                                    target_rgb[1] * fade_progress,
                                    target_rgb[2] * fade_progress,
                                )
                            else:
                                cur_lum = max(smooth_state[i])
                                tgt_lum = max(target_rgb)
                                alpha = attack_alpha if tgt_lum > cur_lum else decay_alpha
                                effective_alpha = alpha * (0.40 + 0.60 * fade_progress)
                                smooth_state[i] = lerp_float(smooth_state[i], target_rgb, effective_alpha)

                            rgb = (
                                int(round(smooth_state[i][0])),
                                int(round(smooth_state[i][1])),
                                int(round(smooth_state[i][2])),
                            )

                            diff = color_diff(rgb, prev_pixels[i])
                            if diff >= COLOR_THRESHOLD:
                                changes.append((diff, i, rgb))

                        changes.sort(reverse=True)

                        # Groepeer kleuren op 8-bit stappen (0xF8) zodat BLE-pakketten samenvallen
                        # en alle 15 zones in 2-3 pakketten i.p.v. 7+ pakketten worden bijgewerkt!
                        color_groups = defaultdict(list)
                        for diff, i, rgb in changes:
                            q_rgb = (rgb[0] & 0xF8, rgb[1] & 0xF8, rgb[2] & 0xF8)
                            color_groups[q_rgb].append((i, rgb))

                        sent_count = 0
                        for q_rgb, items in color_groups.items():
                            if sent_count >= MAX_PACKETS_PER_FRAME:
                                break
                            mask = 0
                            for i, actual_rgb in items:
                                if num_pixels == 1:
                                    mask = 0x7FFF
                                else:
                                    mask |= (1 << i)
                                prev_pixels[i] = actual_rgb

                            await safe_write(client, build_mask_color(q_rgb[0], q_rgb[1], q_rgb[2], mask))
                            sent_count += 1

                        last_sent = now

                    await asyncio.sleep(0.002)

            print("Verbinding verbroken, opnieuw proberen...", flush=True)
            await asyncio.sleep(0.5)
        except Exception as e:
            print(f"Herstellen ({type(e).__name__})...", flush=True)
            await asyncio.sleep(0.6)

asyncio.run(main())
