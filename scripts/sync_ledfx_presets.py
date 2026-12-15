#!/usr/bin/env python3
import copy, json, os

CFG_PATH = os.path.expanduser("~/.ledfx/config.json")
STOCK_PATH = os.path.expanduser("~/ledfx_stock.json")

if not os.path.exists(CFG_PATH):
    raise SystemExit(0)

with open(CFG_PATH, "r") as f:
    cfg = json.load(f)

cfg.setdefault("user_presets", {})
cfg.setdefault("scenes", {})

raw_virtuals = cfg.get("virtuals", [])
if isinstance(raw_virtuals, dict):
    virtual_items = list(raw_virtuals.items())
elif isinstance(raw_virtuals, list):
    virtual_items = [(v.get("id", f"virt_{i}"), v) for i, v in enumerate(raw_virtuals) if isinstance(v, dict)]
else:
    virtual_items = []

all_ids = [vid for vid, _ in virtual_items]
full_scene_virtuals = {}
only_govee_virtuals = {}

def pretty_name(vid, vdata):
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

for vid, vdata in virtual_items:
    label = pretty_name(vid, vdata)
    vdata.setdefault("config", {})["name"] = label

    eff = vdata.get("effect") or {}
    etype = eff.get("type")
    econfig = copy.deepcopy(eff.get("config", {}))

    if etype:
        cfg["user_presets"].setdefault(etype, {})
        cfg["user_presets"][etype][label] = copy.deepcopy(econfig)

        single_map = {}
        for other_id in all_ids:
            if other_id == vid:
                single_map[other_id] = {"action": "activate", "type": etype, "config": copy.deepcopy(econfig)}
            else:
                single_map[other_id] = {"action": "ignore"}
        cfg["scenes"][label] = {"name": label, "virtuals": single_map}

        full_scene_virtuals[vid] = {"action": "activate", "type": etype, "config": copy.deepcopy(econfig)}
        if "govee" in label.lower():
            only_govee_virtuals[vid] = {"action": "activate", "type": etype, "config": copy.deepcopy(econfig)}
        else:
            only_govee_virtuals[vid] = {"action": "stop"}

if full_scene_virtuals:
    cfg["scenes"]["dennyangelo Full Setup"] = {"name": "dennyangelo Full Setup", "virtuals": full_scene_virtuals}
if only_govee_virtuals:
    cfg["scenes"]["dennyangelo Only Govee H6125"] = {"name": "dennyangelo Only Govee H6125", "virtuals": only_govee_virtuals}

with open(CFG_PATH, "w") as f:
    json.dump(cfg, f, indent=4)

if os.path.exists(STOCK_PATH):
    try:
        with open(STOCK_PATH, "r") as f:
            stock = json.load(f)
        if isinstance(stock, dict):
            renamed = {}
            for k, v in stock.items():
                new_k = k if k.lower().startswith("dennyangelo") else f"dennyangelo {k}"
                renamed[new_k] = v
            with open(STOCK_PATH, "w") as f:
                json.dump(renamed, f, indent=4)
    except Exception:
        pass

print("Presets & Scenes bijgewerkt onder prefix dennyangelo:")
for s in cfg["scenes"]:
    if s.startswith("dennyangelo"):
        print("  - Scene:", s)
