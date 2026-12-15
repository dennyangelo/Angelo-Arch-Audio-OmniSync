#!/usr/bin/env python3
import copy, json, os

CFG_PATH = os.path.expanduser("~/.ledfx/config.json")
if not os.path.exists(CFG_PATH):
    raise SystemExit(0)

with open(CFG_PATH, "r") as f:
    cfg = json.load(f)

cfg.setdefault("user_presets", {})

raw_virtuals = cfg.get("virtuals", [])
if isinstance(raw_virtuals, dict):
    virtual_items = list(raw_virtuals.items())
elif isinstance(raw_virtuals, list):
    virtual_items = [(v.get("id", f"virt_{i}"), v) for i, v in enumerate(raw_virtuals) if isinstance(v, dict)]
else:
    virtual_items = []

def device_preset_name(vid, vdata):
    raw = (vid + " " + vdata.get("config", {}).get("name", "")).lower()
    if "govee" in raw:
        return "dennyangelo Govee H6125"
    if "pro" in raw or "key" in raw or "kb" in raw or "toets" in raw:
        return "dennyangelo PRO Gaming Keyboard"
    if "g502" in raw or "mouse" in raw or "muis" in raw:
        return "dennyangelo G502 X PLUS"
    if "asrock" in raw or "b650" in raw or "mobo" in raw:
        return "dennyangelo ASRock B650M Pro RS"
    clean = vdata.get("config", {}).get("name", vid).strip()
    return clean if clean.lower().startswith("dennyangelo") else f"dennyangelo {clean}"

saved = []
for vid, vdata in virtual_items:
    eff = vdata.get("effect") or {}
    etype = eff.get("type")
    econfig = eff.get("config")
    if not etype or not isinstance(econfig, dict):
        continue
    pname = device_preset_name(vid, vdata)
    cfg["user_presets"].setdefault(etype, {})
    cfg["user_presets"][etype][pname] = copy.deepcopy(econfig)
    saved.append((etype, pname))

with open(CFG_PATH, "w") as f:
    json.dump(cfg, f, indent=4)

print("Effect Presets opgeslagen voor het rechtsboven-vak in LedFx:")
for et, pn in saved:
    print(f"  - [{et}] -> {pn}")
