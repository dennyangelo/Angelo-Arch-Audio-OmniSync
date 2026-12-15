#!/usr/bin/env python3
import copy, json, os, sys

CFG_PATH = os.path.expanduser("~/.ledfx/config.json")
if not os.path.exists(CFG_PATH):
    raise SystemExit(0)

COLOR_GRADIENTS = {
    "yellow": ("linear-gradient(90deg, #1a1200 0%, #eab308 55%, #ffffff 100%)", "#261c00"),
    "geel":   ("linear-gradient(90deg, #1a1200 0%, #eab308 55%, #ffffff 100%)", "#261c00"),
    "red":    ("linear-gradient(90deg, #1f0000 0%, #ef4444 55%, #ffffff 100%)", "#290000"),
    "rood":   ("linear-gradient(90deg, #1f0000 0%, #ef4444 55%, #ffffff 100%)", "#290000"),
    "orange": ("linear-gradient(90deg, #1f0a00 0%, #f97316 55%, #ffffff 100%)", "#290e00"),
    "oranje": ("linear-gradient(90deg, #1f0a00 0%, #f97316 55%, #ffffff 100%)", "#290e00"),
    "green":  ("linear-gradient(90deg, #001f08 0%, #22c55e 55%, #ffffff 100%)", "#00290b"),
    "groen":  ("linear-gradient(90deg, #001f08 0%, #22c55e 55%, #ffffff 100%)", "#00290b"),
    "cyan":   ("linear-gradient(90deg, #001a1f 0%, #06b6d4 55%, #ffffff 100%)", "#002229"),
    "cyaan":  ("linear-gradient(90deg, #001a1f 0%, #06b6d4 55%, #ffffff 100%)", "#002229"),
    "blue":   ("linear-gradient(90deg, #000b1f 0%, #3b82f6 55%, #ffffff 100%)", "#001029"),
    "blauw":  ("linear-gradient(90deg, #000b1f 0%, #3b82f6 55%, #ffffff 100%)", "#001029"),
    "purple": ("linear-gradient(90deg, #14001f 0%, #a855f7 55%, #ffffff 100%)", "#1c0029"),
    "paars":  ("linear-gradient(90deg, #14001f 0%, #a855f7 55%, #ffffff 100%)", "#1c0029"),
    "pink":   ("linear-gradient(90deg, #1f0012 0%, #ec4899 55%, #ffffff 100%)", "#290018"),
    "roze":   ("linear-gradient(90deg, #1f0012 0%, #ec4899 55%, #ffffff 100%)", "#290018"),
}

chosen_color = "yellow"
apply_effect = "--apply" in sys.argv
for arg in sys.argv[1:]:
    if arg.startswith("--color="):
        chosen_color = arg.split("=", 1)[1].lower()

grad, bg_col = COLOR_GRADIENTS.get(chosen_color, COLOR_GRADIENTS["yellow"])

with open(CFG_PATH, "r") as f:
    cfg = json.load(f)

cfg.setdefault("user_presets", {})
cfg["user_presets"].setdefault("dennyangelo", {})

raw_virtuals = cfg.get("virtuals", [])
virtual_items = list(raw_virtuals.items()) if isinstance(raw_virtuals, dict) else [(v.get("id", f"virt_{i}"), v) for i, v in enumerate(raw_virtuals) if isinstance(v, dict)]

def device_label(vid, vdata):
    raw = (vid + " " + vdata.get("config", {}).get("name", "") + " " + vdata.get("config", {}).get("icon_name", "")).lower()
    if "asrock" in raw or "b650" in raw or "motherboard" in raw or "mobo" in raw or "chip" in raw:
        return "dennyangelo ASRock B650M Pro RS"
    if "govee" in raw or "strip" in raw:
        return "dennyangelo Govee H6125"
    if "g502" in raw or "mouse" in raw or "muis" in raw:
        return "dennyangelo G502 X PLUS"
    if "keyboard" in raw or "key" in raw or "kb" in raw or "toets" in raw:
        return "dennyangelo PRO Gaming Keyboard"
    clean = vdata.get("config", {}).get("name", vid).strip()
    return clean if clean.lower().startswith("dennyangelo") else f"dennyangelo {clean}"

for vid, vdata in virtual_items:
    label = device_label(vid, vdata)
    vdata.setdefault("config", {})["name"] = label
    eff_cfg = {
        "gradient": grad,
        "background_color": bg_col,
        "brightness": 1.0,
        "background_brightness": 0.14,
        "bass_punch": 1.35,
        "blur": 1.5,
        "mirror": False,
        "flip": False,
    }
    cfg["user_presets"]["dennyangelo"][label] = copy.deepcopy(eff_cfg)
    if apply_effect and "asrock" not in label.lower():
        vdata["effect"] = {"type": "dennyangelo", "config": copy.deepcopy(eff_cfg)}
        vdata["active"] = True

with open(CFG_PATH, "w") as f:
    json.dump(cfg, f, indent=4)
print(f"[OK] Dennyangelo effect & presets ingesteld (kleur: {chosen_color})")
