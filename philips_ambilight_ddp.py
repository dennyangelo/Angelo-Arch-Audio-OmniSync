#!/usr/bin/env python3
"""Philips Ambilight bridge: LedFx DDP (udp 4049) -> JointSpace ambilight/cached.

Started by angelo.py. On start it applies the TV power rule (see philips_tv.py):
screen stays on if the TV was on, otherwise Ambilight-only (Lounge Light).
Log: ~/.cache/angelo/logs/ambilight.log
"""

import http.client
import json
import signal
import socket
import sys
import time

from angelo_common import load_settings, setup_logging
from philips_tv import API_PORT, PhilipsTV, prepare_tv_for_ambilight

DDP_PORT = 4049
MIN_SECONDS_BETWEEN_FRAMES = 0.06
MODE_CHECK_INTERVAL = 2.5
FALLBACK_TOPOLOGY = {"left": 3, "top": 6, "right": 3, "bottom": 0}

log = setup_logging("ambilight")


class AmbilightSender:
    """Keeps one keep-alive HTTP connection to the TV and pushes pixel frames."""

    def __init__(self, tv):
        self.tv = tv
        self.conn = http.client.HTTPConnection(tv.ip, API_PORT, timeout=0.4)
        self.target_mode = "manual"
        self.failures_in_a_row = 0
        self.topology = tv.get("ambilight/topology") or FALLBACK_TOPOLOGY
        self.sides = [s for s in ("left", "top", "right", "bottom") if self.topology.get(s, 0) > 0]

    def post(self, path, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Content-Length": str(len(body)), "Connection": "keep-alive"}
        for _ in range(2):
            try:
                self.conn.request("POST", f"/6/{path}", body=body, headers=headers)
                resp = self.conn.getresponse()
                resp.read()
                self.failures_in_a_row = 0
                return 200 <= resp.status < 300
            except (OSError, http.client.HTTPException) as exc:
                self.failures_in_a_row += 1
                if self.failures_in_a_row in (1, 20) or self.failures_in_a_row % 200 == 0:
                    log.warning("TV POST %s failed (%d in a row): %s", path, self.failures_in_a_row, exc)
                self.reconnect()
        return False

    def reconnect(self):
        try:
            self.conn.close()
        except OSError:
            pass
        self.tv.find_ip()
        self.conn = http.client.HTTPConnection(self.tv.ip or self.tv.ips[0], API_PORT, timeout=0.4)

    def switch_to_external_mode(self):
        """Ambilight must be in manual/expert mode to accept cached colors."""
        for mode in (self.target_mode, "expert", "manual"):
            self.post("ambilight/mode", {"current": mode})
            current = self.tv.get("ambilight/mode").get("current")
            if current in ("manual", "expert"):
                self.target_mode = current
                return current
        log.warning("TV refuses manual/expert Ambilight mode; colors will not show")
        return "internal"

    def send_pixels(self, rgb_bytes):
        """Spread the LedFx pixels over the TV's Ambilight sides."""
        n_px = max(1, len(rgb_bytes) // 3)
        pixels = [{"r": rgb_bytes[i * 3], "g": rgb_bytes[i * 3 + 1], "b": rgb_bytes[i * 3 + 2]} for i in range(n_px)]
        layer1 = {}
        total_slots = sum(self.topology.get(s, 0) for s in self.sides) or 1
        cursor = 0
        for side in self.sides:
            layer1[side] = {}
            for i in range(self.topology.get(side, 0)):
                idx = min(n_px - 1, int((cursor / total_slots) * n_px))
                layer1[side][str(i)] = pixels[idx]
                cursor += 1
        self.post("ambilight/cached", {"layer1": layer1})


def open_ddp_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", DDP_PORT))
    except OSError as exc:
        log.error("Cannot listen on udp %d (%s). Another bridge still running? Try: angelo off", DDP_PORT, exc)
        raise SystemExit(1)
    sock.settimeout(0.5)
    return sock


def main():
    settings = load_settings()
    tv = PhilipsTV.from_settings(log, settings)
    screen_off_if_was_off = settings.getboolean("tv", "screen_off_if_tv_was_off", fallback=True)

    sock = open_ddp_socket()  # bind first so LedFx frames are not refused while the TV wakes up
    if not prepare_tv_for_ambilight(tv, screen_off_if_was_off, log):
        log.error("TV not reachable on %s; Ambilight bridge stops. Check [tv] ips in config/angelo/settings.conf", tv.ips)
        return 1

    sender = AmbilightSender(tv)

    def stop(signum, frame):
        sender.post("ambilight/mode", {"current": "internal"})
        sys.exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    mode = sender.switch_to_external_mode()
    log.info("Ambilight DDP bridge ready: TV %s, udp %d, mode=%s, topology=%s", tv.ip, DDP_PORT, mode, sender.topology)

    last_mode_check = time.monotonic()
    last_frame = 0.0
    while True:
        now = time.monotonic()
        if now - last_mode_check > MODE_CHECK_INTERVAL:
            if tv.get("ambilight/mode").get("current") == "internal":
                log.info("TV switched back to internal Ambilight; taking it over again")
                sender.switch_to_external_mode()
            last_mode_check = now
        try:
            packet, _ = sock.recvfrom(4096)
        except TimeoutError:
            continue
        now = time.monotonic()
        if now - last_frame < MIN_SECONDS_BETWEEN_FRAMES or len(packet) < 10:
            continue
        header_len = 14 if (packet[0] & 0x10) else 10
        if len(packet) > header_len:
            last_frame = now
            sender.send_pixels(packet[header_len:])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        log.exception("Ambilight bridge crashed")
        sys.exit(1)
