#!/usr/bin/env python3
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

HOME = os.path.expanduser("~")
REPO = os.path.join(HOME, "govee-ledfx-sync")
GOVEE_PY = os.path.join(HOME, "govee-env/bin/python")
GOVEE_SCRIPT = os.path.join(HOME, "govee_ledfx.py")
DDP_SCRIPT = os.path.join(REPO, "philips_ambilight_ddp.py")
LEDFX_CFG = os.path.join(HOME, ".ledfx/config.json")
LEDFX_GOLDEN = os.path.join(HOME, ".ledfx/config.json.golden")

TV_IPS = ("192.168.2.30", "192.168.2.20")
ALL_VIDS = ("pro-gaming-keyboard", "philips-ambilight-tv", "g502-x-plus", "govee-h6125")
NOLEDS_ACTIVE = ("pro-gaming-keyboard", "g502-x-plus")
NOLEDS_INACTIVE = ("philips-ambilight-tv", "govee-h6125")

COLOR_GRADIENTS = {
    "rood": "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(180, 0, 20) 100%)",
    "red": "linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(180, 0, 20) 100%)",
    "oranje": "linear-gradient(90deg, rgb(255, 110, 0) 0%, rgb(255, 40, 0) 100%)",
    "orange": "linear-gradient(90deg, rgb(255, 110, 0) 0%, rgb(255, 40, 0) 100%)",
    "geel": "linear-gradient(90deg, rgb(255, 215, 0) 0%, rgb(255, 140, 0) 100%)",
    "yellow": "linear-gradient(90deg, rgb(255, 215, 0) 0%, rgb(255, 140, 0) 100%)",
    "groen": "linear-gradient(90deg, rgb(0, 255, 80) 0%, rgb(0, 160, 60) 100%)",
    "green": "linear-gradient(90deg, rgb(0, 255, 80) 0%, rgb(0, 160, 60) 100%)",
    "cyaan": "linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(0, 130, 255) 100%)",
    "cyan": "linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(0, 130, 255) 100%)",
    "blauw": "linear-gradient(90deg, rgb(0, 90, 255) 0%, rgb(60, 0, 255) 100%)",
    "blue": "linear-gradient(90deg, rgb(0, 90, 255) 0%, rgb(60, 0, 255) 100%)",
    "paars": "linear-gradient(90deg, rgb(180, 0, 255) 0%, rgb(90, 0, 220) 100%)",
    "purple": "linear-gradient(90deg, rgb(180, 0, 255) 0%, rgb(90, 0, 220) 100%)",
    "roze": "linear-gradient(90deg, rgb(255, 20, 147) 0%, rgb(190, 0, 255) 100%)",
    "pink": "linear-gradient(90deg, rgb(255, 20, 147) 0%, rgb(190, 0, 255) 100%)",
}


def tcp_open(port: int, timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 1.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except Exception:
        return None


def room_lights_off() -> None:
    subprocess.Popen([GOVEE_PY, GOVEE_SCRIPT, "--off"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for ip in TV_IPS:
        http_json(f"http://{ip}:1925/6/ambilight/mode", "POST", {"current": "internal"}, timeout=0.4)
    subprocess.run(["fish", "-c", "functions -q tv; and tv off"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def kill_procs(patterns: list[str]) -> None:
    my_pids = {os.getpid(), os.getppid()}
    for pat in patterns:
        out = subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True).stdout
        for line in out.splitlines():
            pid = int(line.strip())
            if pid not in my_pids:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
    subprocess.run(["fuser", "-k", "4049/udp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_bg(cmd: list[str], log_path: str, env: dict | None = None) -> None:
    log_f = open(log_path, "w")
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=log_f,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=env,
    )


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "box"
    noleds = (sys.argv[2].lower() == "true") if len(sys.argv) > 2 else False
    color = sys.argv[3].lower() if len(sys.argv) > 3 else "purple"
    bg_flag = sys.argv[4] if len(sys.argv) > 4 else ""
    led_flag = "--fast" if mode == "koptelefoon" else ""

    kill_procs(["govee_ledfx.py", "philips_ambilight_ddp.py", "ledfx", "route_yt_bus.sh", "parec"])
    for _ in range(25):
        if not tcp_open(8888, 0.1):
            break
        time.sleep(0.1)

    if mode == "off":
        room_lights_off()
        print("Alles uitgeschakeld.")
        return

    if os.path.isfile(LEDFX_GOLDEN):
        shutil.copy2(LEDFX_GOLDEN, LEDFX_CFG)

    if not tcp_open(6742, 0.2):
        subprocess.run(["pkill", "-9", "-f", "openrgb"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.2)
        start_bg(["openrgb", "--server", "--server-port", "6742"], os.path.join(HOME, "openrgb.log"))
        for _ in range(30):
            if tcp_open(6742, 0.2):
                time.sleep(0.4)
                break
            time.sleep(0.2)

    if noleds:
        room_lights_off()
        cmd = [GOVEE_PY, GOVEE_SCRIPT, "--no-govee", "--no-hue", f"--color={color}"]
        if bg_flag:
            cmd.append(bg_flag)
        if led_flag:
            cmd.append(led_flag)
        start_bg(cmd, os.path.join(HOME, "govee_ledfx.log"))
    else:
        subprocess.Popen(["fish", "-c", "functions -q tv; and tv wake"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.isfile(DDP_SCRIPT):
            start_bg(["python3", "-u", DDP_SCRIPT], "/tmp/ambilight_ddp.log")
            time.sleep(0.35)
        cmd = [GOVEE_PY, GOVEE_SCRIPT, f"--color={color}"]
        if bg_flag:
            cmd.append(bg_flag)
        if led_flag:
            cmd.append(led_flag)
        start_bg(cmd, os.path.join(HOME, "govee_ledfx.log"))

    env = os.environ.copy()
    env["PULSE_SOURCE"] = "LedFx_Bus.monitor"
    ledfx_bin = shutil.which("ledfx") or os.path.join(HOME, "govee-env/bin/ledfx")
    start_bg([ledfx_bin], os.path.join(HOME, "ledfx.log"), env=env)

    for _ in range(50):
        if http_json("http://127.0.0.1:8888/api/info", timeout=0.3) is not None:
            break
        time.sleep(0.2)
    time.sleep(0.4)

    http_json("http://127.0.0.1:8888/api/audio", "PUT", {"audio_device": "LedFx_Bus.monitor"})
    active_list = NOLEDS_ACTIVE if noleds else ALL_VIDS
    inactive_list = NOLEDS_INACTIVE if noleds else ()
    grad = COLOR_GRADIENTS.get(color, COLOR_GRADIENTS["purple"])

    for vid in active_list:
        http_json(f"http://127.0.0.1:8888/api/virtuals/{vid}", "PUT", {"active": True})
        vdata = http_json(f"http://127.0.0.1:8888/api/virtuals/{vid}")
        eff = (vdata or {}).get("effect", {})
        if eff and eff.get("type"):
            cfg = dict(eff.get("config", {}))
            cfg["gradient"] = grad
            http_json(f"http://127.0.0.1:8888/api/virtuals/{vid}/effects", "POST", {"type": eff["type"], "config": cfg})

    for vid in inactive_list:
        http_json(f"http://127.0.0.1:8888/api/virtuals/{vid}", "PUT", {"active": False})

    yt_script = os.path.join(HOME, "route_yt_bus.sh")
    if os.path.isfile(yt_script) and os.access(yt_script, os.X_OK):
        start_bg(["bash", "-c", f"while pgrep -f ledfx >/dev/null; do {yt_script}; sleep 2; done"], "/dev/null")

    virts = (http_json("http://127.0.0.1:8888/api/virtuals") or {}).get("virtuals", {})
    status = {k: (v.get("active"), v.get("streaming")) for k, v in virts.items() if k in ALL_VIDS}
    print(f"Klaar! Audio: {mode} | Kleur: {color} | Streams: {status}")


if __name__ == "__main__":
    main()
