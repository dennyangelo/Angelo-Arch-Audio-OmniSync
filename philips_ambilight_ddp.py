import http.client
import json
import signal
import socket
import sys
import time
import urllib.request

IPS = ["192.168.2.30", "192.168.2.20"]
TV_PORT = 1925
DDP_PORT = 4049
MIN_INTERVAL = 0.06

def find_ip() -> str:
    for ip in IPS:
        try:
            with urllib.request.urlopen(f"http://{ip}:{TV_PORT}/6/system", timeout=0.6):
                return ip
        except Exception:
            pass
    return IPS[0]

TV_IP = find_ip()
conn = http.client.HTTPConnection(TV_IP, TV_PORT, timeout=0.4)
TARGET_MODE = "manual"

def get_json(path: str) -> dict:
    try:
        with urllib.request.urlopen(f"http://{TV_IP}:{TV_PORT}/6/{path}", timeout=0.6) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return {}

def post_json(path: str, payload: dict) -> bool:
    global conn, TV_IP
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "Connection": "keep-alive",
    }
    for _ in range(2):
        try:
            conn.request("POST", f"/6/{path}", body=body, headers=headers)
            resp = conn.getresponse()
            resp.read()
            return 200 <= resp.status < 300
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            TV_IP = find_ip()
            conn = http.client.HTTPConnection(TV_IP, TV_PORT, timeout=0.4)
    return False

def ensure_mode() -> str:
    global TARGET_MODE
    for mode in (TARGET_MODE, "expert", "manual"):
        post_json("ambilight/mode", {"current": mode})
        cur = get_json("ambilight/mode").get("current")
        if cur in ("manual", "expert"):
            TARGET_MODE = cur
            return cur
    return "internal"

topo = get_json("ambilight/topology") or {"left": 3, "top": 6, "right": 3, "bottom": 0}
SIDES = [s for s in ("left", "top", "right", "bottom") if topo.get(s, 0) > 0]

def send_leds(rgb_bytes: bytes) -> None:
    n_px = max(1, len(rgb_bytes) // 3)
    px = [
        {"r": rgb_bytes[i * 3], "g": rgb_bytes[i * 3 + 1], "b": rgb_bytes[i * 3 + 2]}
        for i in range(n_px)
    ]
    layer1 = {}
    total_slots = sum(topo.get(s, 0) for s in SIDES) or 1
    cursor = 0
    for s in SIDES:
        cnt = topo.get(s, 0)
        layer1[s] = {}
        for i in range(cnt):
            idx = min(n_px - 1, int((cursor / total_slots) * n_px))
            layer1[s][str(i)] = px[idx]
            cursor += 1
    post_json("ambilight/cached", {"layer1": layer1})

def handle_exit(signum, frame):
    try:
        post_json("ambilight/mode", {"current": "internal"})
        conn.close()
    except Exception:
        pass
    sys.exit(0)

def main() -> None:
    signal.signal(signal.SIGINT, handle_exit)
    signal.signal(signal.SIGTERM, handle_exit)

    cur_mode = ensure_mode()
    last_mode_check = time.monotonic()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", DDP_PORT))
    sock.settimeout(0.5)

    print(f"Ambilight DDP gekoppeld aan {TV_IP}:{DDP_PORT} | mode={cur_mode} | topo={topo}", flush=True)
    last = 0.0
    while True:
        now = time.monotonic()
        if (now - last_mode_check) > 2.5:
            if get_json("ambilight/mode").get("current") == "internal":
                ensure_mode()
            last_mode_check = now
        try:
            pkt, _ = sock.recvfrom(4096)
        except TimeoutError:
            continue
        now = time.monotonic()
        if now - last < MIN_INTERVAL or len(pkt) < 10:
            continue
        hlen = 14 if (pkt[0] & 0x10) else 10
        if len(pkt) > hlen:
            last = now
            send_leds(pkt[hlen:])

if __name__ == "__main__":
    main()
