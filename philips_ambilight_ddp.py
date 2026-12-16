import http.client
import json
import signal
import socket
import sys
import time
import urllib.request

IPS = ["192.168.2.30", "192.168.2.20"]
TV_PORT = 1925
DDP_PORT = 4048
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


def post_json(path: str, payload: dict) -> None:
    global conn
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "Connection": "keep-alive",
    }
    for _ in range(2):
        try:
            conn.request("POST", f"/6/{path}", body=body, headers=headers)
            conn.getresponse().read()
            return
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            conn = http.client.HTTPConnection(TV_IP, TV_PORT, timeout=0.4)


def send_leds(rgb_bytes: bytes) -> None:
    left = {
        str(i): {"r": rgb_bytes[i * 3], "g": rgb_bytes[i * 3 + 1], "b": rgb_bytes[i * 3 + 2]}
        for i in range(3)
        if i * 3 + 2 < len(rgb_bytes)
    }
    right = {
        str(i): {
            "r": rgb_bytes[(3 + i) * 3],
            "g": rgb_bytes[(3 + i) * 3 + 1],
            "b": rgb_bytes[(3 + i) * 3 + 2],
        }
        for i in range(3)
        if (3 + i) * 3 + 2 < len(rgb_bytes)
    }
    post_json("ambilight/cached", {"layer1": {"left": left, "right": right}})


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

    post_json("ambilight/mode", {"current": "manual"})

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", DDP_PORT))
    sock.settimeout(0.5)

    print(f"Ambilight DDP gekoppeld aan {TV_IP} op 127.0.0.1:{DDP_PORT} (6 LEDs)", flush=True)
    last = 0.0
    while True:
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
