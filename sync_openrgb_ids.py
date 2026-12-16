#!/usr/bin/env python3
import json
import pathlib
import subprocess
import sys
import urllib.request

def sync_ids():
    try:
        out = subprocess.check_output(
            ["openrgb", "--client", "127.0.0.1:6742", "--list-devices"],
            timeout=3,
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
                subprocess.run(["openrgb", "--client", "127.0.0.1:6742", "--device", str(idx), "--mode", "direct"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("OpenRGB check waarschuwing:", e)

def check_status():
    try:
        raw = urllib.request.urlopen("http://127.0.0.1:8888/api/virtuals", timeout=2).read()
        data = json.loads(raw)
        v = data.get("virtuals", {})
        status = {k: (val.get("active"), val.get("streaming")) for k, val in v.items() if val.get("active")}
        print("Status actieve devices:", status)
    except Exception as e:
        print("Kon virtual status niet uitlezen:", e)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        check_status()
    else:
        sync_ids()
