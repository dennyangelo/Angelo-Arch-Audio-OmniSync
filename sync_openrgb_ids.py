#!/usr/bin/env python3
import json
import pathlib
import subprocess
import sys
import time
import urllib.request

COLORS = {
    "rood": "linear-gradient(90deg, #ff0000 0%, #b40014 100%)",
    "red": "linear-gradient(90deg, #ff0000 0%, #b40014 100%)",
    "oranje": "linear-gradient(90deg, #ff6e00 0%, #ff2800 100%)",
    "orange": "linear-gradient(90deg, #ff6e00 0%, #ff2800 100%)",
    "geel": "linear-gradient(90deg, #ffd700 0%, #ff8c00 100%)",
    "yellow": "linear-gradient(90deg, #ffd700 0%, #ff8c00 100%)",
    "groen": "linear-gradient(90deg, #00ff50 0%, #00a03c 100%)",
    "green": "linear-gradient(90deg, #00ff50 0%, #00a03c 100%)",
    "cyaan": "linear-gradient(90deg, #00ffff 0%, #0082ff 100%)",
    "cyan": "linear-gradient(90deg, #00ffff 0%, #0082ff 100%)",
    "blauw": "linear-gradient(90deg, #005aff 0%, #3c00ff 100%)",
    "blue": "linear-gradient(90deg, #005aff 0%, #3c00ff 100%)",
    "paars": "linear-gradient(90deg, #b400ff 0%, #5a00dc 100%)",
    "purple": "linear-gradient(90deg, #b400ff 0%, #5a00dc 100%)",
    "roze": "linear-gradient(90deg, #ff1493 0%, #be00ff 100%)",
    "pink": "linear-gradient(90deg, #ff1493 0%, #be00ff 100%)",
}

def api(path, method="GET", payload=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:8888{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"} if payload is not None else {},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=3) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else {}

def sync_ids():
    try:
        out = subprocess.check_output(
            ["openrgb", "--client", "127.0.0.1:6742", "--list-devices"],
            timeout=8,
        ).decode(errors="ignore")
        id_map = {}
        for line in out.splitlines():
            if ": " in line and line.split(": ", 1)[0].strip().isdigit():
                idx, name = line.split(": ", 1)
                idx = int(idx.strip())
                low = name.lower()
                if "keyboard" in low and "pro-gaming-keyboard" not in id_map:
                    id_map["pro-gaming-keyboard"] = idx
                elif "g502" in low and "g502-x-plus" not in id_map:
                    id_map["g502-x-plus"] = idx
                elif "asrock" in low and "asrock-b650m-pro-rs" not in id_map:
                    id_map["asrock-b650m-pro-rs"] = idx
        cfg_p = pathlib.Path.home() / ".ledfx/config.json"
        if cfg_p.exists() and id_map:
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            for d in cfg.get("devices", []):
                if d.get("id") in id_map:
                    d["config"]["openrgb_id"] = id_map[d["id"]]
            cfg_p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        for idx in id_map.values():
            subprocess.run(
                ["openrgb", "--client", "127.0.0.1:6742", "--device", str(idx), "--mode", "direct"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception as e:
        print("OpenRGB check waarschuwing:", e)

def apply_and_status(color_name="purple", use_bg=False):
    try:
        col_key = color_name.lower().replace("--color=", "").strip()
        grad = COLORS.get(col_key, COLORS["purple"])
        virts = api("/api/virtuals").get("virtuals", {})

        for vid, val in virts.items():
            if not val.get("active"):
                continue
            eff = val.get("effect") or {}
            eff_type = eff.get("type") or "wavelength"
            cfg = {
                "gradient": grad,
                "brightness": 1.0,
                "blur": 5.0 if vid == "philips-ambilight-tv" else 2.0,
                "flip": False,
                "mirror": vid == "philips-ambilight-tv",
                "background_color": "#808080" if use_bg else "#000000",
                "background_brightness": 0.4 if use_bg else (0.2 if vid == "philips-ambilight-tv" else 0.0),
            }
            api(f"/api/virtuals/{vid}/effects", "POST", {"type": eff_type, "config": cfg})
            api(f"/api/virtuals/{vid}", "PUT", {"active": False})
            time.sleep(0.1)
            api(f"/api/virtuals/{vid}", "PUT", {"active": True})

        time.sleep(0.4)
        v2 = api("/api/virtuals").get("virtuals", {})
        status = {k: (val.get("active"), val.get("streaming")) for k, val in v2.items() if val.get("active")}
        print(f"Kleur: {col_key} | BG: {use_bg} | Status actieve devices: {status}")
    except Exception as e:
        print("Kon virtual status niet uitlezen:", e)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        args = [a for a in sys.argv[2:] if a]
        use_bg = "--bg" in args or "bg" in args
        col_args = [a for a in args if a not in ("--bg", "bg")]
        col = col_args[0] if col_args else "purple"
        apply_and_status(col, use_bg)
    else:
        sync_ids()
