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
MIN_INTERVAL = 0.08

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

def send_leds(rgb_bytes: bytes) -> None:
    # Verdeel de 6 DDP-pixels over links (0,1), boven (2,3) en rechts (4,5)
    px = []
    for i in range(6):
        if i * 3 + 2 < len(rgb_bytes):
            px.append({"r": rgb_bytes[i * 3], "g": rgb_bytes[i * 3 + 1], "b": rgb_bytes[i * 3 + 2]})
        else:
            px.append({"r": 0, "g": 0, "b": 0})
    payload = {
        "layer1": {
            "left": {"0": px[0], "1": px[1], "2": px[1]},
            "top": {"0": px[1], "1": px[2], "2": px[2], "3": px[3], "4": px[3], "5": px[4]},
            "right": {"0": px[4], "1": px[4], "2": px[5]},
        }
    }
    post_json("ambilight/cached", payload)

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

    mode_ok = post_json("ambilight/mode", {"current": "manual"})
    last_mode_check = time.monotonic()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", DDP_PORT))
    sock.settimeout(0.5)

    print(f"Ambilight DDP gekoppeld aan {TV_IP} op 127.0.0.1:{DDP_PORT} (mode_ok={mode_ok})", flush=True)
    last = 0.0
    while True:
        now = time.monotonic()
        if not mode_ok and (now - last_mode_check) > 3.0:
            mode_ok = post_json("ambilight/mode", {"current": "manual"})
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
            if not mode_ok:
                mode_ok = post_json("ambilight/mode", {"current": "manual"})
            send_leds(pkt[hlen:])

if __name__ == "__main__":
    main()
