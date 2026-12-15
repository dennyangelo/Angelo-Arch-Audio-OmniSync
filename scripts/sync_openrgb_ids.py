#!/usr/bin/env python3
import json, os, subprocess, time

# Wacht max 4 sec tot openrgb --list-devices apparaten teruggeeft
devices = {}
for _ in range(8):
    try:
        out = subprocess.check_output(["openrgb", "--list-devices"], stderr=subprocess.DEVNULL, text=True, timeout=2)
        for line in out.splitlines():
            if ":" in line and line.split(":", 1)[0].strip().isdigit():
                idx = int(line.split(":", 1)[0].strip())
                name = line.split(":", 1)[1].strip().lower()
                devices[idx] = name
        if devices:
            break
    except Exception:
        pass
    time.sleep(0.5)

if not devices:
    raise SystemExit(0)

kb_idx = next((i for i, n in devices.items() if "pro gaming" in n or "keyboard" in n), None)
mouse_idx = next((i for i, n in devices.items() if "g502" in n or "mouse" in n), None)
mobo_idx = next((i for i, n in devices.items() if "asrock" in n or "b650" in n or "motherboard" in n), None)

cfg_path = os.path.expanduser("~/.ledfx/config.json")
if not os.path.exists(cfg_path):
    raise SystemExit(0)

with open(cfg_path, "r") as f:
    cfg = json.load(f)

changed = False
for dev in cfg.get("devices", []):
    if dev.get("type") != "openrgb":
        continue
    did = (dev.get("id", "") + " " + dev.get("config", {}).get("name", "")).lower()
    pcount = dev.get("config", {}).get("pixel_count", 0)

    target_idx = None
    if kb_idx is not None and ("pro" in did or "key" in did or "kb" in did or "toets" in did or pcount >= 80):
        target_idx = kb_idx
    elif mouse_idx is not None and ("g502" in did or "mouse" in did or "muis" in did or (1 <= pcount <= 20)):
        target_idx = mouse_idx
    elif mobo_idx is not None and ("asrock" in did or "mobo" in did or "b650" in did):
        target_idx = mobo_idx

    if target_idx is not None and dev["config"].get("openrgb_id") != target_idx:
        dev["config"]["openrgb_id"] = target_idx
        changed = True

if changed:
    with open(cfg_path, "w") as f:
        json.dump(cfg, f, indent=4)
