#!/usr/bin/env python3
"""angelo: one command for audio output + music-reactive room lights.

    angelo <device> [color] [options]            default preset
    angelo <preset> <device> [color] [options]   another preset (e.g. dynamic)
    angelo off

Run 'angelo help' for everything. Called by fish/angelo.fish.
"""

import difflib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from angelo_common import (
    CONFIG_DIR, DEVICES_FILE, ENGLISH_COLOR_NAMES, rgb_to_hex, LOG_DIR, PALETTES, REPO_DIR, SETTINGS_FILE,
    LedFxError, SettingsError, _new_parser, ledfx_is_up, ledfx_request, load_settings,
    load_stock_effects, log_file, read_background, read_float, set_virtual_active,
    set_virtual_effect, setup_logging, split_list,
)
from presets import PRESETS

log = setup_logging("angelo")

HOME = Path.home()
LEDFX_CONFIG = HOME / ".ledfx" / "config.json"
LEDFX_GOLDEN_CONFIG = HOME / ".ledfx" / "config.json.golden"
OPENRGB_PORT = 6742
BUS_SINK = "LedFx_Bus"
BUS_MONITOR = "LedFx_Bus.monitor"
MAC_PATTERN = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

HELP_WORDS = {"help", "-h", "--help", "hulp"}
EXPLAIN_WORDS = {"?", "explain", "uitleg", "how", "hoe"}
COLOR_WORDS = {"colors", "color", "kleur", "kleuren", "colours", "colour"}
OFF_WORDS = {"off", "stop", "uit"}
NOLEDS_WORDS = {"noleds", "nolights", "noled"}
NOGOVEE_WORDS = {"nogovee", "tvonly", "tv-only"}
NOTV_WORDS = {"notv", "noambi", "noambilight"}
LAST_START_FILE = Path.home() / ".cache" / "angelo" / "last_start.json"
BG_WORDS = {"--bg", "bg", "-bg"}
RESTART_WORDS = {"--restart", "restart"}
COMMAND_WORDS = {"fix", "repair", "herstel", "settings", "setting", "instellingen", "config", "presets", "devices", "device", "status", "logs", "log", "tv", "ambi", "ambilight", "govee"}

# Value options: name -> (aliases, min %, max %, what it does). Typed as  name:150%  name=150%
# --name=1.5  or a bare number (1.5 = 150%).
VALUE_OPTIONS = {
    "speed": ({"speed", "fx"}, 25, 300, "how fast the FX move"),
    "detect": ({"detect", "detection", "intensity", "sensitivity", "gevoeligheid"}, 25, 400,
               "how easily the wild FX kick in (200% = sooner, 50% = only on really hard parts)"),
    "opacity": ({"opacity", "brightness", "helderheid", "dim"}, 5, 100, "global brightness of all lights"),
}
VALUE_ALIASES = {alias: name for name, (aliases, *_rest) in VALUE_OPTIONS.items() for alias in aliases}


class UsageError(Exception):
    """Wrong input. Message + a hint that tells you how to do it right."""

    def __init__(self, message, hint=""):
        super().__init__(message)
        self.hint = hint


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def run(cmd, timeout=5.0, check=False):
    """Run a command, return stdout ('' on failure). Errors go to the log."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("%s failed: %s", " ".join(cmd), exc)
        return ""
    if result.returncode != 0:
        log.info("%s exited %d: %s", " ".join(cmd), result.returncode, result.stderr.strip()[:300])
        if check:
            return ""
    return result.stdout


# ---------------------------------------------------------------------------
# Look: dennyangelo house style, yellow + dark yellow. Off when not a terminal or NO_COLOR is set.
# ---------------------------------------------------------------------------
def _use_color(stream):
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


COLOR_OUT = _use_color(sys.stdout)
COLOR_ERR = _use_color(sys.stderr)


def _paint(code, on=None):
    def paint(text):
        return f"\033[{code}m{text}\033[0m" if (COLOR_OUT if on is None else on) else text
    return paint


YELLOW = _paint("1;38;2;255;200;0")      # house color: names, commands, titles
GOLD = _paint("38;2;200;145;0")          # dark yellow: numbers, steps, frames
SOFT = _paint("38;2;150;142;125")        # explanations
BOLD = _paint("1")
ERR = _paint("1;38;2;255;95;70", COLOR_ERR)
ERR_SOFT = _paint("38;2;200;180;140", COLOR_ERR)

BANNER = [
    r"     _                                      _      ",
    r"  __| |___ _ _  _ _ _  _ __ _ _ _  __ _ ___| |___  ",
    r" / _` / -_) ' \| ' \ || / _` | ' \/ _` / -_) / _ \ ",
    r" \__,_\___|_||_|_||_\_, \__,_|_||_\__, \___|_\___/ ",
    r"                    |__/          |___/            ",
]


def banner():
    """Your logo (config/angelo/logo.txt) as the header, in the yellow shimmer colors; the small
    dennyangelo banner when the terminal is too narrow. Only in a terminal."""
    if not COLOR_OUT:
        return
    logo = load_logo()
    if max((len(line) for line in logo), default=0) >= shutil.get_terminal_size((100, 40)).columns:
        logo = list(BANNER)
    print("", flush=True)
    for y, line in enumerate(logo):
        print(shimmer_line(line, y, 1.3), flush=True)
    print(GOLD("-" * min(60, max(len(line) for line in logo))), flush=True)


_HEADER = re.compile(r"^([A-Z][A-Z /+&=]{2,}?)(\s*\(.*\))?\s*$")
_CMD = re.compile(r"^(\s{2,})(angelo\b.*?)(\s{2,})(\S.*)$")
_CHOICE = re.compile(r"^(\s+)(\d+\))( +)(\S+)( +)(.*?)(  <- default)?$")
_ROW = re.compile(r"^(\s{2,})([\w.:-]+)(\s{2,})(\S.*)$")
_STEP = re.compile(r"^(\d+\.)( .*)$")
_LABEL = re.compile(r"^([A-Za-z][\w ]{1,13}?)(\s*:\s)(.*)$")


def style_line(line):
    if not COLOR_OUT or "\033[" in line or not line.strip():
        return line
    m = _HEADER.match(line)
    if m:
        return YELLOW(m.group(1)) + SOFT(m.group(2) or "")
    m = _CHOICE.match(line)
    if m:
        return (m.group(1) + GOLD(m.group(2)) + m.group(3) + YELLOW(m.group(4)) + m.group(5)
                + m.group(6) + (GOLD(m.group(7)) if m.group(7) else ""))
    m = _CMD.match(line)
    if m:
        return m.group(1) + YELLOW(m.group(2)) + m.group(3) + SOFT(m.group(4))
    m = _ROW.match(line)
    if m:
        return m.group(1) + YELLOW(m.group(2)) + m.group(3) + m.group(4)
    m = _STEP.match(line)
    if m:
        return GOLD(m.group(1)) + m.group(2)
    if line.startswith("angelo"):
        head, sep, rest = line.partition(":")
        return YELLOW(head) + sep + rest if sep else YELLOW(line)
    if line.startswith("Ready in"):
        return YELLOW(line)
    if line.lstrip().startswith(("Problems?", "(")):
        return SOFT(line)
    if line.lstrip().startswith("saved:"):
        i = line.index("saved:")
        return line[:i] + GOLD("saved:") + line[i + 6:]
    m = _LABEL.match(line)
    if m:
        return GOLD(m.group(1)) + m.group(2) + m.group(3)
    return line


def say(text):
    if ACTIVE_SCREEN is not None:
        ACTIVE_SCREEN.add(str(text))        # the startup screen shows it under the logo
        return
    print("\n".join(style_line(line) for line in str(text).split("\n")), flush=True)


# ---------------------------------------------------------------------------
# Startup / loading screen: your logo (config/angelo/logo.txt, change it as you like) with a
# yellow shimmer running over it, the steps underneath (done = check, busy = animated dots).
# ---------------------------------------------------------------------------
LOGO_FILE = REPO_DIR / "config" / "angelo" / "logo.txt"
ACTIVE_SCREEN = None


def load_logo():
    try:
        lines = [line.rstrip() for line in LOGO_FILE.read_text(encoding="utf-8").split("\n")]
    except OSError:
        return list(BANNER)
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return lines or list(BANNER)


def fitting_logo(rows_free=12):
    """Your logo if it fits in the terminal, else the small dennyangelo banner, else nothing."""
    size = shutil.get_terminal_size((100, 40))
    for logo in (load_logo(), list(BANNER)):
        if max((len(line) for line in logo), default=0) < size.columns and len(logo) + rows_free <= size.lines:
            return logo
    return []


DARK_YELLOW = (150, 98, 0)
HOUSE_YELLOW = (255, 200, 0)
SHINE = (255, 244, 180)


def shimmer_line(line, y, t, final=False):
    """One logo line, colored per character: a soft band of light sweeping diagonally over the
    logo, dark yellow -> your yellow -> a bright glint. Same color runs share one escape code."""
    out, run_color, run = [], None, []
    for x, ch in enumerate(line):
        if ch == " ":
            color = None
        elif final:
            color = HOUSE_YELLOW
        else:
            k = 0.5 + 0.5 * math.cos((x * 0.35 + y * 0.9 - t * 22.0) / 7.0)
            k = round(k * 10) / 10
            if k >= 0.95:
                color = SHINE
            else:
                color = tuple(round(a + (b - a) * k) for a, b in zip(DARK_YELLOW, HOUSE_YELLOW))
        if color != run_color and run:
            text = "".join(run)
            out.append(text if run_color is None else f"\033[38;2;{run_color[0]};{run_color[1]};{run_color[2]}m{text}")
            run = []
        run_color = color
        run.append(ch)
    if run:
        text = "".join(run)
        out.append(text if run_color is None else f"\033[38;2;{run_color[0]};{run_color[1]};{run_color[2]}m{text}")
    return "".join(out) + "\033[0m"


class LoadingScreen:
    FPS = 14

    def __init__(self, steps=True, min_seconds=0.0):
        self.steps, self.min_seconds = steps, min_seconds                   # startup: steps with checks; else plain lines (status)
        self.logo = fitting_logo(rows_free=4)
        self.rows_max = max(1, shutil.get_terminal_size((100, 40)).lines - len(self.logo) - 3)
        self.lines, self.lock = [], threading.Lock()
        self.stop_event, self.drawn, self.t0 = threading.Event(), 0, time.monotonic()

    def add(self, text):
        with self.lock:
            self.lines.extend(line for line in text.split("\n"))

    def status_rows(self, t, final):
        with self.lock:
            lines = list(self.lines)
        if not self.steps:
            rows = [style_line(line) for line in lines]
            return rows if final else rows[-self.rows_max:]
        steps = [i for i, line in enumerate(lines) if re.match(r"^\d+\.\s", line)]
        busy = None if final or not steps or any(l.startswith("Ready") for l in lines) else steps[-1]
        dots = "." * (1 + int(t * 3) % 3)
        rows = []
        for i, line in enumerate(lines):
            if i in steps:
                text = line.rstrip(". ")
                if i == busy:
                    rows.append(f"  {GOLD('*')} {YELLOW(text)}{GOLD(dots):<3}")
                else:
                    rows.append(f"  {GOLD('✓')} {text}")
            elif line.startswith("Ready"):
                rows.append(f"  {YELLOW(line)}")
            else:
                rows.append(f"    {SOFT(line.strip())}" if line.strip() else "")
        return rows if final else rows[-self.rows_max:]

    def draw(self, final=False):
        t = time.monotonic() - self.t0
        rows = [shimmer_line(line, y, t, final) for y, line in enumerate(self.logo)]
        if self.logo:
            rows.append(GOLD("-" * min(60, max(len(line) for line in self.logo))))
        rows += self.status_rows(t, final)
        out = [f"\033[{self.drawn}F"] if self.drawn else []
        out += ["\033[2K" + row + "\n" for row in rows]
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        self.drawn = len(rows)

    def run(self):
        while not self.stop_event.wait(1.0 / self.FPS):
            self.draw()

    def __enter__(self):
        global ACTIVE_SCREEN
        sys.stdout.write("\033[?25l\n")              # hide the cursor while animating
        self.draw()
        ACTIVE_SCREEN = self
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        global ACTIVE_SCREEN
        rest = self.min_seconds - (time.monotonic() - self.t0)
        if rest > 0 and exc[0] is None:
            time.sleep(rest)                 # let the logo show for a moment
        self.stop_event.set()
        self.thread.join(timeout=1.0)
        ACTIVE_SCREEN = None
        # done loading: the logo disappears, only the (complete) list of steps stays
        out = [f"\033[{self.drawn}F"] if self.drawn else []
        out.append("\033[J")
        out += [row + "\n" for row in self.status_rows(time.monotonic() - self.t0, final=True)]
        out.append("\033[?25h")
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        return False


def wait_for_room_lights(req, settings, log_sizes, seconds=20.0):
    """On the startup screen: wait until the Govee strip is connected over Bluetooth and the TV
    takes the colors (they need a few seconds), so 'Ready' means everything is really on."""
    want = []
    if not req.noleds and not req.nogovee and settings.getboolean("govee", "enabled", fallback=True):
        want.append(("govee", ("Connected.",), "Govee strip (Bluetooth)"))
    if not req.noleds and not req.notv and settings.getboolean("tv", "enabled", fallback=True):
        want.append(("fx_director", ("Ambilight follows the music", "TV unreachable", "Ambilight stays off"),
                     "TV Ambilight"))
    if not want:
        return
    say(f"6. Waiting for the {' + '.join(label for _n, _m, label in want)}...")
    deadline = time.monotonic() + seconds
    pending = list(want)
    while pending and time.monotonic() < deadline:
        for item in list(pending):
            name, marks, label = item
            path = log_file(name)
            try:
                with path.open("r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(log_sizes.get(name, 0))
                    new = fh.read()
            except OSError:
                new = ""
            hit = next((m for m in marks if m in new), None)
            if hit:
                pending.remove(item)
                say(f"   {label}: {'on' if hit in ('Connected.', 'Ambilight follows the music') else 'not reachable'}")
        time.sleep(0.2)
    for _name, _marks, label in pending:
        say(f"   {label}: still connecting (it joins in by itself)")


def start_background(component, cmd, extra_env=None):
    """Start a detached process whose output goes to ~/.cache/angelo/logs/<component>.log."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = log_file(component)
    if path.exists() and path.stat().st_size > 1_000_000:
        path.replace(path.with_suffix(".log.1"))
    env = dict(os.environ, ANGELO_LOG_TO_STDERR="1", PYTHONUNBUFFERED="1", **(extra_env or {}))
    with open(path, "a", encoding="utf-8") as out:
        out.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start: {' '.join(map(str, cmd))}\n")
        out.flush()
        proc = subprocess.Popen(
            [str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            cwd=str(REPO_DIR), env=env, start_new_session=True,
        )
    log.info("started %s (pid %d): %s", component, proc.pid, cmd)
    return proc


def tail(path, lines=12):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def suggest(word, candidates):
    match = difflib.get_close_matches(word, sorted(candidates), n=1, cutoff=0.6)
    return match[0] if match else None


# ---------------------------------------------------------------------------
# Devices (config/angelo/devices.conf)
# ---------------------------------------------------------------------------
class AudioDevice:
    def __init__(self, name, section):
        self.name = name
        self.type = section.get("type", "").strip().lower()
        self.mac = section.get("mac", "").strip().upper()
        self.match = section.get("match", "").strip()
        self.profile = section.get("profile", "").strip()
        self.govee_fast = section.get("govee_fast", "no").strip().lower() in ("yes", "true", "1", "on")
        self.aliases = [a.lower() for a in split_list(section.get("aliases", ""))]
        self.description = section.get("description", "").strip()

    def validate(self):
        where = f"[{self.name}] in {DEVICES_FILE}"
        if self.type == "bluetooth":
            if not MAC_PATTERN.match(self.mac):
                raise SettingsError(f"{where}: 'mac = {self.mac}' is not a Bluetooth MAC like AA:BB:CC:DD:EE:FF")
        elif self.type == "soundcard":
            if not self.match:
                raise SettingsError(f"{where}: soundcard needs 'match = <part of the sink name>' (see: angelo device scan)")
        else:
            raise SettingsError(f"{where}: 'type = {self.type}' must be 'bluetooth' or 'soundcard'")

    def summary(self):
        target = self.mac if self.type == "bluetooth" else f"sound card '{self.match}'"
        desc = f"{self.description}, " if self.description else ""
        return f"{desc}{target}"


def load_devices():
    parser = _new_parser()
    if not DEVICES_FILE.exists():
        raise SettingsError(f"{DEVICES_FILE} is missing. Restore it with: git -C {REPO_DIR} checkout config/angelo/devices.conf")
    try:
        parser.read(DEVICES_FILE, encoding="utf-8")
    except Exception as exc:  # configparser has many error types
        raise SettingsError(f"{DEVICES_FILE} could not be read: {exc}") from exc
    devices = {}
    for name in parser.sections():
        device = AudioDevice(name.lower(), parser[name])
        device.validate()
        devices[device.name] = device
    return devices


def device_lookup(devices):
    lookup = {}
    for device in devices.values():
        lookup[device.name] = device
        for alias in device.aliases:
            lookup.setdefault(alias, device)
    return lookup


# ---------------------------------------------------------------------------
# Help texts
# ---------------------------------------------------------------------------
def color_overview():
    pairs = [f"{en}/{nl}" for en, nl in ENGLISH_COLOR_NAMES.items()]
    return "  " + "  ".join(pairs)


def help_text(devices, settings):
    dev_lines = "\n".join(
        f"  {d.name:<13} {d.summary()}" + (f"   (also: {', '.join(d.aliases)})" if d.aliases else "")
        for d in devices.values()
    ) or "  (none yet: angelo device add <name> <MAC or sound card>)"
    preset_lines = "\n".join(f"  {p.name:<13} {p.description}" for p in PRESETS.values())
    first_dev = next(iter(devices), "koptelefoon")
    return f"""angelo: audio output + music-reactive lights in one command

USAGE
  angelo                                        questions that explain every option, then start
  angelo <device> [color] [options]             default preset
  angelo <preset> <device> [color] [options]    pick another preset
  angelo off                                    stop everything, room lights off
  angelo ambi on|off  /  angelo govee on|off    switch just that light, the rest keeps going

DEVICES  (add your own: angelo device add <name> <MAC or sound card>)
{dev_lines}

PRESETS
{preset_lines}

COLORS  (default: {settings.get('defaults', 'color')})
{color_overview()}

OPTIONS
  noleds         keyboard & mouse only: Govee strip and TV Ambilight stay off
  nogovee        keyboard, mouse + TV Ambilight, Govee strip off
  notv           keyboard, mouse + Govee strip, TV Ambilight off
  --bg           soft background glow so you see your keys in the dark
                 (color & brightness: config/angelo/settings.conf [background])
  speed:50%      how fast the FX move: 25% calm ... 100% normal ... 300% wild
                 (also --speed=0.5; default: [fx] speed in settings.conf, now {settings.get('fx', 'speed')})
  detect:200%    how easily the wild FX kick in: 50% = only on really hard parts,
                 200% = much sooner (aliases: intensity, sensitivity; default 100%)
  opacity:60%    make ALL lights dimmer, nothing else changes (5% - 100%, default 100%)
  --restart      full LedFx restart (slower; use when something looks stuck)

SETTINGS (saved, used by every next run)
  angelo settings                        guided menu: default color/preset, --bg glow, speed/detect/opacity,
                                         audio devices (add/remove), TV + Govee on/off
  angelo settings show                   overview of everything
  angelo settings <name> <value>         e.g. angelo settings bg.color white  /  bg.brightness 25%

MORE
  angelo ?                               how it works (the Bus = what the lights listen to)
  angelo colors | presets | devices | status | tv | logs [name]
  angelo ambi on|off | govee on|off     one room light on/off, the rest keeps running
  angelo fix                             keyboard/mouse dark after replugging? (automatic while running)
  angelo tv screen off|on                TV screen off, Ambilight keeps running (kept on while it sleeps)
  angelo tv sync                         line the TV up with the Govee strip (flash test, arrow keys)
  angelo device scan                     list sound cards + paired Bluetooth devices
  angelo device add <name> <MAC|card>    add an audio output
  angelo device remove <name>

EXAMPLES
  angelo {first_dev} red
  angelo {first_dev} noleds yellow --bg
  angelo dynamic {first_dev} cyan speed:150%
  angelo dynamic {first_dev} yellow nogovee detect:200% opacity:70%
  angelo off"""


def explain_text(settings):
    return f"""angelo ?  -  how it works

THE SOUND PATH
  your music      everything you play goes into one virtual output: LedFx_Bus
  LedFx_Bus       the BUS: this is what the visualizer listens to. It passes the sound on
                  to your real speaker / headphones, and the lights react to what it hears
  your device     the speaker or headphones you picked (angelo <device>)

SENSITIVITY = THE BUS VOLUME
  The easiest way to make the lights react more or less: change the volume of LedFx_Bus
  (volume mixer / pavucontrol -> Output Devices -> LedFx_Bus).
    louder bus      the lights react sooner and harder (quiet music still lights up)
    softer bus      calmer, only the loud parts and real kicks light up
  Changes what you hear too? Then set your listening volume on the speaker / headphones.
  For the wild FX only (dynamic preset): detect:200% = sooner, detect:50% = only the hard parts.

WHAT LIGHTS UP
  keyboard        the main show: kicks, melody, the trippy rainbow + white-out on max power
  mouse           the same effect as the keyboard, left -> right
  Govee strip     the room: flows on the tempo, on/off on the kicks, strobes with the rest
  TV Ambilight    the strip's continuation: the effect flows from the strip into the TV

GOOD TO KNOW
  angelo                  questions that explain every option, then start
  angelo help             all commands and options
  angelo settings         your defaults, the glow, TV + Govee settings
  angelo status           what's running + recent errors
  angelo fix              keyboard/mouse dark after replugging
  The logo above is config/angelo/logo.txt: replace it with any ASCII art you like."""


def presets_text():
    return "Presets (use as: angelo <preset> <device> [color]):\n" + "\n".join(
        f"  {p.name:<10} {p.description}" for p in PRESETS.values()
    ) + "\n\nWithout a preset name the 'default' preset is used.\nAdd your own in presets.py (see the top of that file)."


# ---------------------------------------------------------------------------
# Question mode: just type 'angelo'
# ---------------------------------------------------------------------------
class WizardQuit(Exception):
    pass


def ask(question, choices=None, default=None, explain=None):
    """Ask one question. choices = [(word, label)] -> pick by number or word. Enter = default."""
    say("")
    say(question)
    if explain:
        for line in explain:
            say(f"   {line}")
    if choices:
        for n, (word, label) in enumerate(choices, 1):
            mark = "  <- default" if word == default else ""
            say(f"   {n}) {word:<12} {label}{mark}")
    while True:
        try:
            answer = input(GOLD("   > ") + (YELLOW(f"[{default}]") + " " if default is not None else "")).strip()
        except EOFError:
            raise WizardQuit from None
        if answer.lower() in ("q", "quit", "exit", "stop"):
            raise WizardQuit
        if not answer:
            if default is not None:
                return default
            continue
        if not choices:
            return answer
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            return choices[int(answer) - 1][0]
        words = {w.lower(): w for w, _ in choices}
        words.update({label.lower(): w for w, label in choices if " " not in label})   # e.g. Dutch color names
        if answer.lower() in words:
            return words[answer.lower()]
        guess = suggest(answer.lower(), set(words))
        say(f"   Pick a number 1-{len(choices)} or a name." + (f" Did you mean '{guess}'?" if guess else ""))


def ask_percent(name, question, default, explain):
    while True:
        answer = ask(question, default=f"{default}%", explain=explain)
        try:
            parse_percent(name, answer)
            return answer if answer.endswith("%") else f"{answer}%"
        except UsageError as exc:
            say(f"   {exc}  {exc.hint}")


def command_wizard(devices, settings):
    """'angelo' on its own: walks through every option with a short explanation, builds the
    direct command, shows it (so next time you can type it straight away) and runs it."""
    if not devices:
        raise UsageError("No audio devices configured yet.", "Add one first: angelo device scan")
    banner()
    say("angelo: let's set up your sound + lights. Enter = keep the default, q = quit.")
    say("(Direct commands always keep working, e.g. 'angelo dynamic koptelefoon yellow'. 'angelo help' = all options.)")
    say("(Defaults, --bg glow, audio devices, TV/Govee: 'angelo settings'.)")
    try:
        device = ask("1/8  Where should the sound go?",
                     [(d.name, d.summary()) for d in devices.values()], default=next(iter(devices)))
        default_preset = settings.get("defaults", "preset", fallback="default").lower()
        preset = ask("2/8  Which light show (preset)?",
                     [(p.name, p.description) for p in PRESETS.values()], default=default_preset)
        default_color = settings.get("defaults", "color", fallback="purple").lower()
        default_color = next((en for en, nl in ENGLISH_COLOR_NAMES.items() if default_color in (en, nl)), default_color)
        color = ask("3/8  Which color? (in 'dynamic' it's mixed with the rainbow + white)",
                    [(en, nl) for en, nl in ENGLISH_COLOR_NAMES.items()], default=default_color)
        lights = ask("4/8  Which lights?",
                     [("all", "keyboard, mouse, Govee strip and TV Ambilight"),
                      ("nogovee", "keyboard, mouse + TV Ambilight (Govee off)"),
                      ("notv", "keyboard, mouse + Govee strip (TV Ambilight off)"),
                      ("noleds", "only keyboard + mouse")], default="all")
        bg = ask("5/8  Background glow so you can see your keys in the dark?",
                 [("no", "keys dark between the flashes"), ("bg", "soft glow (settings.conf [background])")],
                 default="no")
        fx_default = {
            "speed": round(settings.getfloat("fx", "speed", fallback=1.0) * 100),
            "detect": round(float(settings.get("fx", "detect", fallback="100").rstrip("% ") or 100)),
            "opacity": round(float(settings.get("fx", "opacity", fallback="100").rstrip("% ") or 100)),
        }
        speed = ask_percent("speed", "6/8  How fast should the FX move?", fx_default["speed"],
                            ["25% = calm and slow, 100% = normal, 300% = wild"])
        detect = ask_percent("detect", "7/8  How easily should the wild FX kick in? (dynamic)", fx_default["detect"],
                             ["100% = normal", "200% = much sooner (EXTREME at a lower tempo, fewer kicks needed)",
                              "50% = only on really hard parts"])
        opacity = ask_percent("opacity", "8/8  How bright overall?", fx_default["opacity"],
                              ["100% = full, 50% = everything half as bright (nothing else changes)"])
    except WizardQuit:
        say("\nStopped, nothing changed.")
        return 0

    words = [] if preset == "default" else [preset]
    words += [device, color]
    if lights != "all":
        words.append(lights)
    if bg == "bg":
        words.append("--bg")
    for name, value in (("speed", speed), ("detect", detect), ("opacity", opacity)):
        if value != f"{fx_default[name]}%":            # only what differs from your settings
            words.append(f"{name}:{value}")
    say(f"\nNext time you can type this directly:\n   angelo {' '.join(words)}\n")
    return command_start(parse_start_args(words, devices, settings), settings)


# ---------------------------------------------------------------------------
# Argument parsing (any order)
# ---------------------------------------------------------------------------
class StartRequest:
    def __init__(self):
        self.device = None
        self.preset = None
        self.color = None
        self.noleds = False
        self.bg = False
        self.speed = None
        self.detect = None
        self.opacity = None
        self.nogovee = False
        self.notv = False
        self.restart = False


def parse_start_args(words, devices, settings):
    lookup = device_lookup(devices)
    req = StartRequest()
    known = (set(lookup) | set(PRESETS) | set(PALETTES) | NOLEDS_WORDS | NOGOVEE_WORDS | NOTV_WORDS | BG_WORDS
             | RESTART_WORDS
             | OFF_WORDS | COMMAND_WORDS | {f"{alias}:100%" for alias in VALUE_ALIASES})
    example_dev = next(iter(devices), "koptelefoon")

    i = 0
    while i < len(words):
        raw = words[i]
        word = raw.lower()
        if word in lookup:
            if req.device and req.device is not lookup[word]:
                raise UsageError(f"Two audio devices given ('{req.device.name}' and '{word}'). Pick one.",
                                 f"Example: angelo {example_dev} red")
            req.device = lookup[word]
        elif word in PRESETS:
            if req.preset and req.preset != word:
                raise UsageError(f"Two presets given ('{req.preset}' and '{word}'). Pick one.",
                                 "See all presets: angelo presets")
            req.preset = word
        elif word in PALETTES:
            if req.color and PALETTES[req.color] != PALETTES[word]:
                raise UsageError(f"Two colors given ('{req.color}' and '{word}'). Pick one.", "See all colors: angelo colors")
            req.color = word
        elif word in NOLEDS_WORDS:
            req.noleds = True
        elif word in BG_WORDS:
            req.bg = True
        elif word in RESTART_WORDS:
            req.restart = True
        elif word in NOGOVEE_WORDS:
            req.nogovee = True
        elif word in NOTV_WORDS:
            req.notv = True
        elif re.split(r"[:=]", word.lstrip("-"), maxsplit=1)[0] in VALUE_ALIASES:
            key, _, value = (re.split(r"([:=])", word.lstrip("-"), maxsplit=1) + ["", ""])[:3]
            if not value and i + 1 < len(words):
                i += 1
                value = words[i]
            name = VALUE_ALIASES[key]
            setattr(req, name, parse_percent(name, value))
        elif word in OFF_WORDS:
            raise UsageError("'off' can't be combined with other words.", "To stop everything just type: angelo off")
        else:
            guess = suggest(word, known)
            hint = f"Did you mean '{guess}'?  " if guess else ""
            raise UsageError(
                f"I don't know '{raw}'.",
                f"{hint}Devices: {', '.join(devices) or '(none)'} | presets: {', '.join(PRESETS)} | "
                f"colors: angelo colors | all options: angelo help",
            )
        i += 1

    if req.device is None:
        what = []
        if req.preset:
            what.append(f"preset '{req.preset}'")
        if req.color:
            what.append(f"color '{req.color}'")
        got = (" You gave " + " and ".join(what) + ".") if what else ""
        raise UsageError(
            f"Which audio device should play the sound?{got}",
            f"Add one of: {', '.join(devices) or '(none configured)'}\n"
            f"  Example: angelo {(req.preset + ' ') if req.preset else ''}{example_dev} {req.color or 'red'}",
        )

    req.preset = req.preset or settings.get("defaults", "preset", fallback="default").lower()
    if req.preset not in PRESETS:
        raise SettingsError(f"[defaults] preset = {req.preset} in {SETTINGS_FILE} is not a preset ({', '.join(PRESETS)})")
    req.color = req.color or settings.get("defaults", "color", fallback="purple").lower()
    if req.color not in PALETTES:
        raise SettingsError(f"[defaults] color = {req.color} in {SETTINGS_FILE} is not a color. {color_overview()}")
    if req.speed is None:
        req.speed = read_float(settings, "fx", "speed", 0.25, 3.0)
    for name in ("detect", "opacity"):
        if getattr(req, name) is None:
            try:
                setattr(req, name, parse_percent(name, settings.get("fx", name, fallback="100%")))
            except UsageError as exc:
                raise SettingsError(f"[fx] {name} in {SETTINGS_FILE}: {exc}") from None
    if req.nogovee and req.notv:
        req.noleds, req.nogovee, req.notv = True, False, False    # both room lights off = noleds
    if req.noleds and (req.nogovee or req.notv):
        req.nogovee = req.notv = False
    return req


def parse_percent(name, value):
    """'150%', '150' (>= 10 means percent), '1.5' -> 1.5. Checks the range of VALUE_OPTIONS."""
    _aliases, low, high, what = VALUE_OPTIONS[name]
    text = str(value).strip().rstrip("%")
    example = f"Example: {name}:{high // 2 if name != 'opacity' else 60}%  ({what}, {low}% - {high}%)"
    try:
        number = float(text)
    except ValueError:
        raise UsageError(f"'{name}' needs a percentage, got '{value}'.", example) from None
    factor = number / 100.0 if (str(value).strip().endswith("%") or number > 10) else number
    if not low / 100.0 - 1e-9 <= factor <= high / 100.0 + 1e-9:
        raise UsageError(f"{name}:{factor * 100:g}% is out of range.", example)
    return round(factor, 3)


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------
LIGHT_PROCESS_PATTERNS = [
    "govee_ledfx.py", "philips_ambilight_ddp.py", "fx_director.py",
    "route_yt_bus.sh", "parec --device=LedFx_Bus.monitor",
]
LEDFX_PROCESS_PATTERN = r"(^|/)ledfx( |$)|com\.ledfx\.LedFx"


def stop_light_processes(stop_ledfx):
    patterns = list(LIGHT_PROCESS_PATTERNS) + ([LEDFX_PROCESS_PATTERN] if stop_ledfx else [])
    for pattern in patterns:
        subprocess.run(["pkill", "-9", "-f", "--", pattern], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["fuser", "-k", "4049/udp", "4048/udp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        alive = [p for p in patterns if subprocess.run(["pgrep", "-f", "--", p], stdout=subprocess.DEVNULL).returncode == 0]
        if not alive:
            return
        time.sleep(0.05)
    log.warning("Still running after kill: %s", alive)


def process_running(pattern):
    return subprocess.run(["pgrep", "-f", "--", pattern], stdout=subprocess.DEVNULL).returncode == 0


# ---------------------------------------------------------------------------
# OpenRGB + LedFx
# ---------------------------------------------------------------------------
def openrgb_port_open():
    return f":{OPENRGB_PORT} " in run(["ss", "-tln"])


def openrgb_keyboard_id():
    try:
        cfg = json.loads(LEDFX_CONFIG.read_text(encoding="utf-8"))
        for dev in cfg.get("devices", []):
            if dev.get("type") == "openrgb" and "keyboard" in dev.get("id", ""):
                return dev["config"].get("openrgb_id", 1)
    except (OSError, ValueError, KeyError):
        pass
    return 1


def ensure_openrgb_server():
    """Returns True when OpenRGB had to be (re)started."""
    if openrgb_port_open():
        try:
            probe = subprocess.run(
                ["openrgb", "--client", f"127.0.0.1:{OPENRGB_PORT}", "--device", str(openrgb_keyboard_id()),
                 "--mode", "direct"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
            )
            healthy = probe.returncode == 0
        except subprocess.TimeoutExpired:
            healthy = False
        if healthy:
            return False
        log.warning("OpenRGB answers but the keyboard handle is stale; restarting OpenRGB")
    else:
        log.info("OpenRGB SDK server not listening on %d; starting it", OPENRGB_PORT)
    from rgb_repair import openrgb_service_active
    if openrgb_service_active():
        # your openrgb.service restarts it anyway after a kill: let systemd do it cleanly
        subprocess.run(["systemctl", "--user", "restart", "openrgb.service"], timeout=20)
    else:
        subprocess.run(["pkill", "-9", "-x", "openrgb"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.3)
        start_background("openrgb", ["openrgb", "--server", "--server-port", str(OPENRGB_PORT)])
    for _ in range(40):
        if openrgb_port_open():
            break
        time.sleep(0.15)
    else:
        raise RuntimeError(f"OpenRGB did not start (port {OPENRGB_PORT}). See {log_file('openrgb')}")
    from rgb_repair import wait_for_devices
    wait_for_devices(12)         # the port is open before the keyboard + mouse are detected
    return True


def desk_devices_swapped():
    """OpenRGB can number the devices differently after a reboot; a running LedFx then sends the
    mouse's few LEDs to the keyboard (only its top buttons light up). LedFx reads the numbers only
    when it starts, so True = LedFx needs a fresh start. Checked on every start."""
    from rgb_repair import wrong_ids
    try:
        wrong = wrong_ids()
    except Exception as exc:  # noqa: BLE001 - the lights start anyway
        log.warning("OpenRGB number check failed: %s", exc)
        return False
    if wrong:
        log.warning("LedFx has the wrong OpenRGB numbers %s: restarting LedFx", wrong)
    return bool(wrong)


def sync_openrgb_device_ids():
    """OpenRGB numbers devices by detection order; write the live ids into the LedFx config."""
    from rgb_repair import live_ids
    id_map = live_ids()
    if not id_map:
        log.warning("OpenRGB listed no devices; LedFx config ids left as they are")
        return
    try:
        cfg = json.loads(LEDFX_CONFIG.read_text(encoding="utf-8"))
        for dev in cfg.get("devices", []):
            if dev.get("id") in id_map:
                dev["config"]["openrgb_id"] = id_map[dev["id"]]
        LEDFX_CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        log.error("Could not update OpenRGB ids in %s: %s", LEDFX_CONFIG, exc)
    for idx in id_map.values():
        run(["openrgb", "--client", f"127.0.0.1:{OPENRGB_PORT}", "--device", str(idx), "--mode", "direct"], timeout=4)
    log.info("OpenRGB ids: %s", id_map)


def ledfx_command():
    if shutil.which("ledfx"):
        return ["ledfx", "--open-ui"]
    if shutil.which("flatpak") and "ledfx" in run(["flatpak", "list"]).lower():
        return ["flatpak", "run", "com.ledfx.LedFx", "--open-ui"]
    venv_ledfx = HOME / "govee-env" / "bin" / "ledfx"
    if venv_ledfx.exists():
        return [str(venv_ledfx), "--open-ui"]
    raise RuntimeError("LedFx is not installed (not in PATH, flatpak or ~/govee-env). Run ./install.sh")


def start_ledfx_fresh():
    if LEDFX_GOLDEN_CONFIG.exists():
        shutil.copyfile(LEDFX_GOLDEN_CONFIG, LEDFX_CONFIG)
    sync_openrgb_device_ids()
    start_background("ledfx", ledfx_command())


def wait_for_ledfx(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if ledfx_is_up(0.3):
            return True
        time.sleep(0.15)
    return False


# ---------------------------------------------------------------------------
# Audio routing (PipeWire / PulseAudio tools)
# ---------------------------------------------------------------------------
def sink_names():
    return [line.split("\t")[1] for line in run(["pactl", "list", "sinks", "short"]).splitlines() if "\t" in line]


def ensure_ledfx_bus():
    """LedFx_Bus is a virtual sink: all audio plays into it, LedFx listens to its monitor,
    and its monitor is linked through to the real output. Created automatically."""
    if BUS_SINK not in sink_names():
        run(["pactl", "load-module", "module-null-sink", f"sink_name={BUS_SINK}",
             f"sink_properties=device.description={BUS_SINK}"])
        if BUS_SINK not in sink_names():
            raise RuntimeError("Could not create the LedFx_Bus audio sink (is PipeWire/pipewire-pulse running?)")
        log.info("Created LedFx_Bus sink")


def unlink_bus_from_outputs():
    """Disconnect LedFx_Bus from the previous speaker/headphones.
    Only ':playback_' ports: LedFx's own capture input (':input_') must stay
    linked, or the running LedFx goes deaf."""
    links, in_bus, monitor_port = [], False, None
    for line in run(["pw-link", "-l"]).splitlines():
        if line.startswith(f"{BUS_SINK}:monitor_"):
            in_bus, monitor_port = True, line.strip()
            continue
        if in_bus and re.match(r"^\s*\|->", line):
            dest = line.split()[1]
            if ":playback_" in dest:
                links.append((monitor_port, dest))
            continue
        if line and not line[0].isspace():
            in_bus = False
    for monitor, dest in set(links):
        subprocess.run(["pw-link", "-d", monitor, dest], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_for_sink(predicate, seconds):
    deadline = time.monotonic() + seconds
    while True:
        found = [s for s in sink_names() if predicate(s)]
        if found or time.monotonic() >= deadline:
            return found[0] if found else None
        time.sleep(0.15)


def activate_output(device):
    """Make the device's sink available and return its name."""
    if device.type == "soundcard":
        for line in run(["pactl", "list", "cards", "short"]).splitlines():
            parts = line.split("\t")
            if len(parts) > 1 and device.match in parts[1] and device.profile:
                run(["pactl", "set-card-profile", parts[1], device.profile])
        sink = wait_for_sink(lambda s: device.match in s and s != BUS_SINK, 2.0)
        if not sink:
            available = "\n    ".join(s for s in sink_names() if s != BUS_SINK) or "(none)"
            raise UsageError(
                f"Sound card for '{device.name}' not found (match = '{device.match}').",
                f"Available outputs:\n    {available}\n  Fix 'match' in {DEVICES_FILE} or run: angelo device scan",
            )
        return sink

    mac_part = device.mac.replace(":", "_")
    sink = wait_for_sink(lambda s: s.startswith("bluez_output") and mac_part in s, 0)
    if sink:
        say(f"   '{device.name}' is already connected.")
        return sink
    say(f"   Connecting Bluetooth '{device.name}' ({device.mac})...")
    run(["bluetoothctl", "connect", device.mac], timeout=12)
    sink = wait_for_sink(lambda s: s.startswith("bluez_output") and mac_part in s, 6.0)
    if not sink:
        raise UsageError(
            f"Could not connect to '{device.name}' ({device.mac}).",
            "Is it switched on and not connected to another phone/PC?\n"
            f"  First time? Pair it once:  bluetoothctl pair {device.mac}; "
            f"bluetoothctl trust {device.mac}; bluetoothctl connect {device.mac}",
        )
    return sink


def route_audio_to(sink):
    run(["pactl", "set-default-sink", sink])
    for channel in ("FL", "FR"):
        subprocess.run(["pw-link", f"{BUS_SINK}:monitor_{channel}", f"{sink}:playback_{channel}"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    bus_id = next((line.split("\t")[0] for line in run(["pactl", "list", "sinks", "short"]).splitlines()
                   if f"\t{BUS_SINK}\t" in line), None)
    for line in run(["pactl", "list", "sink-inputs", "short"]).splitlines():
        parts = line.split("\t")
        if len(parts) > 1 and parts[1] != bus_id:
            run(["pactl", "move-sink-input", parts[0], sink])


def ledfx_capture_streams():
    """LedFx's recording streams as (id, source_index, corked)."""
    streams, current = [], None
    for line in run(["pactl", "list", "source-outputs"]).splitlines():
        line = line.strip()
        if line.startswith("Source Output #"):
            current = {"id": line.split("#", 1)[1], "source": "", "corked": False, "ledfx": False}
            streams.append(current)
        elif current is None:
            continue
        elif line.startswith("Source:"):
            current["source"] = line.split(":", 1)[1].strip()
        elif line.startswith("Corked:"):
            current["corked"] = line.split(":", 1)[1].strip() == "yes"
        elif line.startswith(("application.name", "application.process.binary", "node.name")):
            if re.search(r"python|ledfx", line, re.I) and "parec" not in line:
                current["ledfx"] = True
    return [(s["id"], s["source"], s["corked"]) for s in streams if s["ledfx"]]


def move_ledfx_input_to_bus(seconds):
    """Point LedFx's audio capture at LedFx_Bus.monitor (only LedFx's own capture
    stream; microphones in other apps are left alone). Returns True when LedFx
    is listening to the bus afterwards."""
    deadline = time.monotonic() + seconds
    streams = ledfx_capture_streams()
    while not streams and time.monotonic() < deadline:
        time.sleep(0.2)
        streams = ledfx_capture_streams()
    if not streams:
        log.warning("No LedFx capture stream found to move to %s", BUS_MONITOR)
        return False
    bus_index = next((line.split("\t")[0] for line in run(["pactl", "list", "sources", "short"]).splitlines()
                      if f"\t{BUS_MONITOR}\t" in line), None)
    for stream_id, source, corked in streams:
        if source != bus_index:
            run(["pactl", "move-source-output", stream_id, BUS_MONITOR])
    healthy = [s for s in ledfx_capture_streams() if s[1] == bus_index and not s[2]]
    if not healthy:
        log.warning("LedFx capture stream is not live on %s: %s", BUS_MONITOR, ledfx_capture_streams())
    return bool(healthy)


# ---------------------------------------------------------------------------
# Room lights (Govee strip + Philips TV)
# ---------------------------------------------------------------------------
def govee_python(settings):
    python = Path(os.path.expanduser(settings.get("govee", "python")))
    if not python.exists():
        raise RuntimeError(f"Govee venv python not found at {python}. Run ./install.sh or fix [govee] python in {SETTINGS_FILE}")
    return python


def turn_room_lights_off(settings):
    if settings.getboolean("govee", "enabled", fallback=True):
        start_background("govee", [govee_python(settings), REPO_DIR / "govee_ledfx.py", "--off"])
    if settings.getboolean("tv", "enabled", fallback=True):
        start_background("philips_tv", [sys.executable, REPO_DIR / "philips_tv.py", "restore"])


def start_room_bridges(settings, req):
    if settings.getboolean("tv", "enabled", fallback=True):
        if req.notv:
            start_background("philips_tv", [sys.executable, REPO_DIR / "philips_tv.py", "restore"])
        # TV on: fx_director drives the Ambilight itself (--philips), from the same kick detection.
    if req.nogovee:
        if settings.getboolean("govee", "enabled", fallback=True):
            start_background("govee", [govee_python(settings), REPO_DIR / "govee_ledfx.py", "--off"])
    elif settings.getboolean("govee", "enabled", fallback=True):
        cmd = [govee_python(settings), REPO_DIR / "govee_ledfx.py", f"--color={req.color}", f"--speed={req.speed}",
               f"--opacity={req.opacity}"]
        if req.device.govee_fast:
            cmd.append("--fast")
        cmd += PRESETS[req.preset].govee_args
        start_background("govee", cmd)


def room_virtuals(settings):
    virtuals = {}
    if settings.getboolean("govee", "enabled", fallback=True):
        virtuals["govee"] = settings.get("govee", "virtual")
    if settings.getboolean("tv", "enabled", fallback=True):
        virtuals["tv"] = settings.get("tv", "virtual")
    return virtuals


def configure_ledfx_virtuals(settings, req, stock):
    """Room virtuals on/off, desk virtuals on, Govee back to its stock effect."""
    live = ledfx_request("GET", "/virtuals").get("virtuals", {})
    rooms = room_virtuals(settings)
    leds_on = not req.noleds
    for kind, vid in rooms.items():
        on = leds_on and not (kind == "govee" and req.nogovee) and kind != "tv"   # TV: driven directly, no LedFx
        if vid not in live:
            log.warning("LedFx has no virtual '%s' ([%s] virtual in settings.conf)", vid, kind)
            continue
        if live[vid].get("active") != on:
            set_virtual_active(vid, on)
        govee_stock = stock.get(vid) or {}
        if on and kind == "govee" and govee_stock.get("type"):
            current = (live[vid].get("effect") or {}).get("type")
            if current != govee_stock["type"]:
                set_virtual_effect(vid, govee_stock["type"], govee_stock.get("config", {}))
    desk = [vid for vid, eff in stock.items() if vid not in rooms.values() and (eff or {}).get("type")]
    for vid in desk:
        if vid in live and not live[vid].get("active"):
            set_virtual_active(vid, True)
    return desk, None


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def command_start(req, settings):
    if ACTIVE_SCREEN is None and COLOR_OUT and sys.stdin.isatty():
        with LoadingScreen():
            return _command_start(req, settings, wait_lights=True)
    return _command_start(req, settings)


def _command_start(req, settings, wait_lights=False):
    started = time.monotonic()
    log_sizes = {}
    for name in ("govee", "fx_director"):
        try:
            log_sizes[name] = log_file(name).stat().st_size
        except OSError:
            log_sizes[name] = 0
    read_background(settings, req.bg)  # validate settings before touching anything
    stock = load_stock_effects()

    keep_ledfx = not req.restart and ledfx_is_up(0.4)
    say("1. Stopping old light processes..." + ("" if keep_ledfx else " (fresh LedFx start)"))
    stop_light_processes(stop_ledfx=not keep_ledfx)

    say("2. Checking OpenRGB (keyboard / mouse)...")
    if ensure_openrgb_server() and keep_ledfx:
        say("   OpenRGB was restarted, so LedFx restarts too.")
        stop_light_processes(stop_ledfx=True)
        keep_ledfx = False
    if keep_ledfx and desk_devices_swapped():
        say("   Keyboard / mouse are mixed up in LedFx, so LedFx restarts.")
        stop_light_processes(stop_ledfx=True)
        keep_ledfx = False
    if not keep_ledfx:
        start_ledfx_fresh()  # boots in the background while we route audio

    needs_bluetooth = req.device.type == "bluetooth" or (not req.noleds and not req.nogovee
                                                          and settings.getboolean("govee", "enabled"))
    if needs_bluetooth:
        run(["bluetoothctl", "power", "on"], timeout=4)

    say(f"3. Audio -> {req.device.name} ({req.device.summary()})...")
    ensure_ledfx_bus()
    unlink_bus_from_outputs()
    sink = activate_output(req.device)
    route_audio_to(sink)

    if req.noleds:
        say("4. noleds: Govee strip & TV Ambilight off (keyboard & mouse stay on)...")
        turn_room_lights_off(settings)
    elif req.nogovee:
        say("4. TV Ambilight on, Govee strip off  (angelo govee on / angelo ambi off)...")
        start_room_bridges(settings, req)
    elif req.notv:
        say("4. Govee strip on, TV Ambilight off  (angelo ambi on / angelo govee off)...")
        start_room_bridges(settings, req)
    else:
        say("4. Starting Govee strip & TV Ambilight...")
        start_room_bridges(settings, req)

    say(f"5. LedFx {'already running' if keep_ledfx else 'starting'}, applying preset '{req.preset}' in {req.color}...")
    if not wait_for_ledfx(20):
        raise RuntimeError(f"LedFx did not start within 20 s. Last lines of {log_file('ledfx')}:\n    "
                           + "\n    ".join(tail(log_file("ledfx"))))
    if not move_ledfx_input_to_bus(2.0 if not keep_ledfx else 0) and keep_ledfx:
        say("   LedFx lost its audio input; restarting LedFx so the lights hear the music again...")
        log.warning("Kept LedFx had no live capture stream; restarting it")
        subprocess.run(["pkill", "-9", "-f", "--", LEDFX_PROCESS_PATTERN], stdout=subprocess.DEVNULL)
        time.sleep(0.3)
        start_ledfx_fresh()
        keep_ledfx = False
        if not wait_for_ledfx(20):
            raise RuntimeError(f"LedFx did not start within 20 s. See {log_file('ledfx')}")
        move_ledfx_input_to_bus(2.0)
    desk, tv = configure_ledfx_virtuals(settings, req, stock)

    start_background("route_audio", ["bash", REPO_DIR / "scripts" / "route_yt_bus.sh", "--watch"])
    director_cmd = [sys.executable, REPO_DIR / "fx_director.py", f"--preset={req.preset}", f"--color={req.color}",
                    f"--speed={req.speed}", f"--fps={60 if req.device.govee_fast else 35}",
                    f"--desk={','.join(desk)}", f"--tv={tv or ''}",
                    f"--detect={req.detect}", f"--opacity={req.opacity}"]
    if not req.noleds and not req.notv and settings.getboolean("tv", "enabled", fallback=True):
        director_cmd.append("--philips")
    if req.bg:
        director_cmd.append("--bg")
    director = start_background("fx_director", director_cmd)

    time.sleep(0.3)
    problems = []
    if director.poll() is not None:
        problems.append("fx_director")
    if problems:
        for name in problems:
            say(f"   ! {name} stopped right away. Last log lines ({log_file(name)}):")
            for line in tail(log_file(name), 8):
                say(f"     {line}")
    save_last_start(req)
    if wait_lights:
        for name in log_sizes:            # start_background may have rotated a big log
            try:
                if log_file(name).stat().st_size < log_sizes[name]:
                    log_sizes[name] = 0
            except OSError:
                log_sizes[name] = 0
        wait_for_room_lights(req, settings, log_sizes)
    extras = " ".join(x for x in ["noleds" if req.noleds else "", "nogovee" if req.nogovee else "",
                                   "notv" if req.notv else "",
                                   "--bg" if req.bg else "",
                                   f"speed:{req.speed * 100:g}%" if req.speed != 1.0 else "",
                                   f"detect:{req.detect * 100:g}%" if req.detect != 1.0 else "",
                                   f"opacity:{req.opacity * 100:g}%" if req.opacity != 1.0 else ""] if x)
    say(f"Ready in {time.monotonic() - started:.1f}s: {req.preset} | {req.device.name} | {req.color} {extras}".rstrip())
    say("   Problems? angelo status  /  angelo logs")
    log.info("start done: preset=%s device=%s color=%s noleds=%s nogovee=%s bg=%s speed=%s detect=%s opacity=%s "
             "keep_ledfx=%s", req.preset, req.device.name, req.color, req.noleds, req.nogovee, req.bg, req.speed,
             req.detect, req.opacity, keep_ledfx)
    return 0


def request_words(req):
    """The direct command for a start request (also what 'angelo ambi/govee on|off' re-runs)."""
    words = [req.preset, req.device.name, req.color]
    words += [w for w, on in (("noleds", req.noleds), ("nogovee", req.nogovee), ("notv", req.notv),
                              ("--bg", req.bg)) if on]
    for name in ("speed", "detect", "opacity"):
        value = getattr(req, name)
        if value != 1.0:
            words.append(f"{name}:{value * 100:g}%")
    return words


def save_last_start(req):
    try:
        LAST_START_FILE.parent.mkdir(parents=True, exist_ok=True)
        LAST_START_FILE.write_text(json.dumps({"words": request_words(req)}))
    except OSError as exc:
        log.warning("could not save %s: %s", LAST_START_FILE, exc)


def command_room_light(which, words, devices, settings):
    """angelo ambi on|off  /  angelo govee on|off: switch just that light, everything else stays.
    Re-runs your last start with that one light changed (~0.5 s, LedFx keeps running)."""
    action = words[0].lower() if words else ""
    on_words, off_words = {"on", "aan", "start"}, OFF_WORDS
    label = {"ambi": "TV Ambilight", "govee": "Govee strip"}[which]
    if which == "ambi" and action in ("", "status"):
        return command_tv()
    if action not in on_words | off_words:
        raise UsageError(f"Unknown: angelo {which} {action}".rstrip(),
                         f"Use: angelo {which} on  |  angelo {which} off")
    turn_on = action in on_words
    last = None
    if LAST_START_FILE.exists() and process_running("fx_director.py"):
        try:
            last = json.loads(LAST_START_FILE.read_text()).get("words")
        except (OSError, ValueError):
            last = None
    if not last:
        if turn_on:
            raise UsageError(f"Nothing is running, so I can't add the {label}.",
                             "Start first, e.g.: angelo dynamic koptelefoon yellow  (or just: angelo)")
        say(f"Nothing running; switching the {label} off...")
        if which == "ambi":
            subprocess.run(["pkill", "-f", "--", "philips_ambilight_ddp.py"], stdout=subprocess.DEVNULL)
            subprocess.run([sys.executable, str(REPO_DIR / "philips_tv.py"), "restore"], timeout=20)
        else:
            subprocess.run([str(govee_python(settings)), str(REPO_DIR / "govee_ledfx.py"), "--off"], timeout=30)
        say(f"{label} off.")
        return 0

    req = parse_start_args(last, devices, settings)
    govee_on = not (req.noleds or req.nogovee)
    tv_on = not (req.noleds or req.notv)
    if which == "ambi":
        tv_on = turn_on
    else:
        govee_on = turn_on
    req.noleds = not govee_on and not tv_on
    req.nogovee = tv_on and not govee_on
    req.notv = govee_on and not tv_on
    say(f"{label} {'on' if turn_on else 'off'}; the rest keeps going: angelo {' '.join(request_words(req))}")
    return command_start(req, settings)


def command_off(settings):
    say("1. Stopping LedFx and light processes...")
    stop_light_processes(stop_ledfx=True)
    say("2. Room lights off (Govee strip, TV Ambilight back to normal)...")
    turn_room_lights_off(settings)
    say("Everything stopped.")
    return 0


def command_status(settings):
    if ACTIVE_SCREEN is None and COLOR_OUT and sys.stdin.isatty():
        with LoadingScreen(steps=False, min_seconds=1.2):
            return _command_status(settings)
    return _command_status(settings)


def _command_status(settings):
    def state(ok):
        return "running" if ok else "not running"

    say(f"LedFx       : {'up on 127.0.0.1:8888' if ledfx_is_up() else 'not reachable'}")
    say(f"OpenRGB     : {'listening on ' + str(OPENRGB_PORT) if openrgb_port_open() else 'not listening'}")
    say(f"FX director : {state(process_running('fx_director.py'))}")
    say(f"Govee bridge: {state(process_running('govee_ledfx.py'))}")
    say(f"TV Ambilight: {state(process_running('fx_director.py.*--philips'))} (music via its color styles)")
    say(f"Audio router: {state(process_running('route_yt_bus.sh'))}")
    say(f"Default out : {run(['pactl', 'get-default-sink']).strip()}")
    try:
        virtuals = ledfx_request("GET", "/virtuals", timeout=1).get("virtuals", {})
        for vid, v in virtuals.items():
            say(f"  {vid:<24} active={str(v.get('active')):<5} effect={(v.get('effect') or {}).get('type')}")
    except LedFxError:
        pass
    errors = []
    for path in sorted(LOG_DIR.glob("*.log")):
        bad = [line for line in tail(path, 40) if " ERROR " in line or "Traceback" in line]
        if bad:
            errors.append((path, bad[-3:]))
    if errors:
        say("\nRecent errors:")
        for path, lines in errors:
            say(f"  {path.name}:")
            for line in lines:
                say(f"    {line}")
    say(f"\nLogs: {LOG_DIR}  (angelo logs <name>)")
    return 0


def command_fix():
    """Keyboard / mouse dark after unplugging? Point LedFx at the live OpenRGB devices again.
    (While the lights run this happens by itself a few seconds after plugging back in.)"""
    from rgb_repair import repair
    if not openrgb_port_open():
        raise UsageError("OpenRGB isn't running.", "Start the lights first, e.g.: angelo koptelefoon red")
    fixed = repair(log)
    say(f"Fixed: {', '.join(fixed)}" if fixed else "Everything already points at the right devices.")
    return 0


def command_logs(words):
    names = sorted(p.stem for p in LOG_DIR.glob("*.log"))
    if not names:
        say(f"No logs yet in {LOG_DIR}")
        return 0
    if words:
        name = words[0].lower().removesuffix(".log")
        if name not in names:
            guess = suggest(name, names)
            raise UsageError(f"No log called '{name}'.",
                             (f"Did you mean '{guess}'? " if guess else "") + f"Available: {', '.join(names)}")
        names = [name]
    for name in names:
        say(f"===== {log_file(name)}")
        for line in tail(log_file(name), 25 if len(names) > 1 else 80):
            say(line)
    return 0


CONTROL_PORT = 4050


def command_tv_sync(settings):
    """'angelo tv sync': the Govee strip and the TV flash white together every second; move the
    TV with the arrow keys until both flash at the same moment, Enter saves it as tv.latency."""
    if not process_running("fx_director.py.*--philips"):
        raise UsageError("The lights aren't running with the TV.", "Start them first, e.g. angelo dynamic box yellow")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise UsageError("angelo tv sync needs a terminal (arrow keys).", "Run it in a terminal.")
    import socket
    import termios
    import tty
    import select
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(msg):
        sock.sendto(json.dumps(msg).encode(), ("127.0.0.1", CONTROL_PORT))

    try:
        ms = int(float(settings.get("tv", "latency_ms", fallback="150")))
    except ValueError:
        ms = 150
    start_ms = ms
    banner()
    say("angelo tv sync: the Govee strip and the TV flash WHITE together, once a second.")
    say("   TV flashes AFTER the strip  -> press RIGHT (send the TV earlier)")
    say("   TV flashes BEFORE the strip -> press LEFT  (send it later)")
    say("   left/right = 10 ms, up/down = 50 ms, Enter = save, q = cancel")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    saved = False
    try:
        tty.setcbreak(fd)
        last_ping = 0.0
        while True:
            if time.monotonic() - last_ping >= 0.4:
                send({"cmd": "calibrate", "latency_ms": ms})
                last_ping = time.monotonic()
            sys.stdout.write(f"\r   {GOLD('TV delay:')} {YELLOW(f'{ms:>4} ms')}   " + SOFT("(saved: " + str(start_ms) + " ms)") + "   ")
            sys.stdout.flush()
            if not select.select([fd], [], [], 0.1)[0]:
                continue
            ch = os.read(fd, 1)
            if ch == b"\x1b":
                seq = os.read(fd, 2) if select.select([fd], [], [], 0.05)[0] else b""
                step = {b"[C": 10, b"[D": -10, b"[A": 50, b"[B": -50}.get(seq)
                if step is None:
                    break                                   # Esc = cancel
                ms = max(0, min(600, ms + step))
                send({"cmd": "calibrate", "latency_ms": ms})
            elif ch in (b"+", b"="):
                ms = min(600, ms + 10)
            elif ch in (b"-", b"_"):
                ms = max(0, ms - 10)
            elif ch in (b"\r", b"\n"):
                saved = True
                break
            elif ch in (b"q", b"Q", b"\x03"):
                break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        print()
    final = ms if saved else start_ms
    send({"cmd": "latency", "latency_ms": final})          # the running lights use it right away
    if saved:
        write_setting("tv", "latency_ms", str(final))
        say(f"  saved: tv.latency = {final} ms (used right away and on every next run)")
    else:
        say(f"  cancelled: tv.latency stays {final} ms")
    return 0


def command_tv(words=(), settings=None):
    """angelo tv = status; angelo tv screen off = screen off, Ambilight on (and kept on)."""
    words = [w.lower() for w in words]
    if words[:1] == ["sync"]:
        return command_tv_sync(settings or load_settings())
    if words[:1] == ["screen"] or words[:1] == ["scherm"]:
        want = {"off": "off", "uit": "off", "on": "on", "aan": "on"}.get(words[1] if len(words) > 1 else "")
        if not want:
            raise UsageError("Screen on or off?", "angelo tv screen off  (Ambilight stays on)  /  angelo tv screen on")
        return subprocess.run([sys.executable, str(REPO_DIR / "philips_tv.py"), "screen", want]).returncode
    return subprocess.run([sys.executable, str(REPO_DIR / "philips_tv.py"), "status"]).returncode


# --- device management ------------------------------------------------------
def paired_bluetooth_devices():
    out = run(["bluetoothctl", "devices", "Paired"], timeout=4) or run(["bluetoothctl", "devices"], timeout=4)
    found = []
    for line in out.splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 2 and MAC_PATTERN.match(parts[1]):
            found.append((parts[1].upper(), parts[2] if len(parts) > 2 else ""))
    return found


def command_device_scan(devices):
    taken = {d.mac for d in devices.values() if d.mac} | {d.match for d in devices.values() if d.match}
    say("Wired / built-in outputs (copy the suggested command, pick your own <name>):")
    for sink in sink_names():
        if sink == BUS_SINK or sink.startswith("bluez_output"):
            continue
        short = re.sub(r"^alsa_output\.(pci-0000_)?", "", sink)
        mark = "  (already added)" if any(t and t in sink for t in taken) else ""
        say(f"  {sink}{mark}\n      -> angelo device add <name> {short}")
    say("\nPaired Bluetooth devices:")
    bt = paired_bluetooth_devices()
    for mac, name in bt:
        mark = "  (already added)" if mac in taken else ""
        say(f"  {mac}  {name}{mark}\n      -> angelo device add <name> {mac}")
    if not bt:
        say("  none. Pair first: bluetoothctl scan on, then bluetoothctl pair/trust <MAC>")
    return 0


def command_device_add(words, devices):
    usage = ("Usage: angelo device add <name> <Bluetooth-MAC | sink-match> [description]\n"
             "  Examples: angelo device add soundbar AA:BB:CC:DD:EE:FF\n"
             "            angelo device add monitor hdmi-stereo\n"
             "  Not sure what to type? angelo device scan")
    if len(words) < 2:
        raise UsageError("'device add' needs a name and a MAC address or sound card.", usage)
    name, target, description = words[0].lower(), words[1], " ".join(words[2:])
    reserved = set(PRESETS) | set(PALETTES) | NOLEDS_WORDS | BG_WORDS | RESTART_WORDS | OFF_WORDS | COMMAND_WORDS | HELP_WORDS | COLOR_WORDS
    if not re.match(r"^[a-z0-9][a-z0-9_-]*$", name):
        raise UsageError(f"'{name}' can't be a device name.", "Use letters, digits, - or _ (e.g. soundbar, desk-speakers).")
    if name in reserved:
        raise UsageError(f"'{name}' is already a command, color or preset.", "Pick another name, e.g. 'my-" + name + "'.")
    if name in device_lookup(devices):
        raise UsageError(f"Device '{name}' already exists.", f"Remove it first: angelo device remove {name}")

    if MAC_PATTERN.match(target):
        mac = target.upper().replace("-", ":")
        known = dict(paired_bluetooth_devices())
        block = f"\n[{name}]\ntype = bluetooth\nmac = {mac}\ngovee_fast = no\ndescription = {description or known.get(mac, 'Bluetooth device')}\n"
        note = "" if mac in known else (f"\n  Note: {mac} is not paired yet. Pair once: bluetoothctl pair {mac}; "
                                        f"bluetoothctl trust {mac}")
    else:
        matches = [s for s in sink_names() if target in s and s != BUS_SINK]
        if not matches:
            raise UsageError(f"No audio output matches '{target}'.",
                             "Run 'angelo device scan' and copy the part after 'angelo device add <name>'.")
        block = (f"\n[{name}]\ntype = soundcard\nmatch = {target}\ngovee_fast = yes\n"
                 f"description = {description or matches[0]}\n")
        note = ""
    with open(DEVICES_FILE, "a", encoding="utf-8") as fh:
        fh.write(block)
    say(f"Added '{name}' to {DEVICES_FILE}.{note}\n  Try it: angelo {name} red")
    return 0


def command_device_remove(words, devices):
    if not words:
        raise UsageError("Which device should I remove?", f"Usage: angelo device remove <name>   (devices: {', '.join(devices)})")
    name = words[0].lower()
    if name not in devices:
        guess = suggest(name, devices)
        raise UsageError(f"No device called '{name}'.", (f"Did you mean '{guess}'? " if guess else "") + f"Devices: {', '.join(devices)}")
    lines = DEVICES_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
    kept, skipping = [], False
    for line in lines:
        header = re.match(r"^\s*\[([^\]]+)\]", line)
        if header:
            skipping = header.group(1).strip().lower() == name
        if not skipping:
            kept.append(line)
    DEVICES_FILE.write_text("".join(kept).rstrip("\n") + "\n", encoding="utf-8")
    say(f"Removed '{name}' from {DEVICES_FILE}.")
    return 0


def command_device(words, devices):
    sub = words[0].lower() if words else "list"
    rest = words[1:]
    if sub in ("list", "ls"):
        say("Audio devices (angelo <name> [color]):")
        for d in devices.values():
            say(f"  {d.name:<13} {d.summary()}" + (f"   (also: {', '.join(d.aliases)})" if d.aliases else ""))
        say(f"\nFile: {DEVICES_FILE}\nAdd: angelo device add <name> <MAC|sound card>   (angelo device scan helps)")
        return 0
    if sub == "scan":
        return command_device_scan(devices)
    if sub == "add":
        return command_device_add(rest, devices)
    if sub in ("remove", "rm", "delete"):
        return command_device_remove(rest, devices)
    guess = suggest(sub, ["list", "scan", "add", "remove"])
    raise UsageError(f"Unknown 'device {sub}'.", (f"Did you mean 'device {guess}'? " if guess else "")
                     + "Options: device list | device scan | device add <name> <MAC|card> | device remove <name>")


# ---------------------------------------------------------------------------
# angelo settings: change the optional settings with a guide (separate from a run)
# ---------------------------------------------------------------------------
YES_NO = [("yes", "on"), ("no", "off")]


def color_to_hex(value):
    """'#808080', '808080' or a color name (English/Dutch) -> '#rrggbb'."""
    v = value.strip().lower()
    if re.fullmatch(r"#?[0-9a-f]{6}", v):
        return "#" + v.lstrip("#")
    basic = {"white": "#ffffff", "wit": "#ffffff", "grey": "#808080", "gray": "#808080", "grijs": "#808080",
             "black": "#000000", "zwart": "#000000", "off": "#000000", "uit": "#000000"}
    if v in basic:
        return basic[v]
    if v in PALETTES:
        return rgb_to_hex(PALETTES[v][1])
    guess = suggest(v, set(PALETTES) | set(basic))
    raise UsageError(f"'{value}' is not a color.", "Use a name (e.g. white, red, cyan) or a hex color like #808080"
                     + (f". Did you mean '{guess}'?" if guess else "."))


def percent_value(value, lo, hi):
    """'40%', '40' or '0.4' -> 0.40 (fraction), checked against lo..hi percent."""
    v = value.strip().rstrip("%")
    try:
        number = float(v)
    except ValueError:
        raise UsageError(f"'{value}' is not a percentage.", f"Type a number between {lo}% and {hi}%, e.g. {hi // 2}%") from None
    pct = number * 100 if ("%" not in value and number <= 4 and "." in v) else number
    if not lo <= pct <= hi:
        raise UsageError(f"{pct:g}% is out of range.", f"Use {lo}% - {hi}%.")
    return pct


def yes_no(value):
    v = value.strip().lower()
    if v in ("yes", "y", "on", "true", "1", "ja", "aan"):
        return "yes"
    if v in ("no", "n", "off", "false", "0", "nee", "uit"):
        return "no"
    raise UsageError(f"'{value}' is not yes/no.", "Type yes or no (on/off works too).")


def check_choice(options):
    def check(value):
        v = value.strip().lower()
        v = next((en for en, nl in ENGLISH_COLOR_NAMES.items() if v == nl), v)
        if v not in options:
            guess = suggest(v, options)
            raise UsageError(f"'{value}' is not an option.", (f"Did you mean '{guess}'? " if guess else "")
                             + f"Options: {', '.join(sorted(options))}")
        return v
    return check


# key -> (section, ini key, explanation, parse(text) -> stored text, show(stored) -> text)
SETTING_DEFS = {
    "color": ("defaults", "color", "your color when you don't type one",
              check_choice(set(ENGLISH_COLOR_NAMES)), str),
    "preset": ("defaults", "preset", "light show when you don't type one",
               check_choice(set(PRESETS)), str),
    "bg.color": ("background", "color", "--bg: the soft glow color behind the keys", color_to_hex, str),
    "bg.brightness": ("background", "brightness", "--bg: how bright that glow is",
                      lambda v: f"{percent_value(v, 0, 100) / 100:.2f}", lambda s: f"{float(s) * 100:g}%"),
    "dark.color": ("background", "off_color", "without --bg: the keyboard color in the quiet parts", color_to_hex, str),
    "dark.brightness": ("background", "off_brightness", "without --bg: its brightness (0% = fully dark)",
                        lambda v: f"{percent_value(v, 0, 100) / 100:.2f}", lambda s: f"{float(s) * 100:g}%"),
    "bg.devices": ("background", "devices", "which lights get the glow (keyboard, mouse, g502, ambilight)",
                   lambda v: ", ".join(split_list(v)) or "keyboard", str),
    "speed": ("fx", "speed", "default FX speed (25% calm ... 300% wild)",
              lambda v: f"{percent_value(v, 25, 300) / 100:g}", lambda s: f"{float(s) * 100:g}%"),
    "detect": ("fx", "detect", "default: how easily the wild FX kick in (dynamic)",
               lambda v: f"{percent_value(v, 25, 400):g}%", str),
    "opacity": ("fx", "opacity", "default overall brightness of all lights",
                lambda v: f"{percent_value(v, 5, 100):g}%", str),
    "tv": ("tv", "enabled", "use the Philips Ambilight TV", yes_no, str),
    "tv.screen_off": ("tv", "screen_off_if_tv_was_off", "TV was off -> only the Ambilight, screen stays off",
                      yes_no, str),
    "tv.ips": ("tv", "ips", "TV IP address(es), comma separated", lambda v: ", ".join(split_list(v)), str),
    "tv.latency": ("tv", "latency_ms", "send TV flashes this early (WiFi + TV delay); higher = earlier",
                   lambda v: str(max(0, min(400, int(float(v.strip().lower().replace("ms", "").strip() or 150))))),
                   lambda x: f"{x or 150} ms"),
    "tv.brightness": ("tv", "brightness", "max brightness of the Ambilight (25% ... 100%)",
                      lambda v: f"{percent_value(v, 5, 100):g}%", lambda x: x or "100%"),
    "tv.strobe": ("tv", "strobe", "the Ambilight strobes on the heaviest parts", yes_no, lambda x: x or "yes"),
    "tv.wake": ("tv", "keep_awake", "TV fell asleep -> wake it (Wake-on-LAN) so the Ambilight keeps going",
                yes_no, lambda x: x or "yes"),
    "tv.side": ("govee", "tv_side", "which end of the Govee strip the TV continues: adapter / far",
                check_choice({"adapter", "far"}), lambda x: x or "adapter"),
    "tv.macs": ("tv", "macs", "TV MAC address(es) for Wake-on-LAN, comma separated",
                lambda v: ", ".join(m.upper() for m in split_list(v) if MAC_PATTERN.match(m))
                or (_ for _ in ()).throw(UsageError(f"'{v}' has no MAC.", "Like AA:BB:CC:DD:EE:FF")), str),
    "govee": ("govee", "enabled", "use the Govee LED strip", yes_no, str),
    "govee.mac": ("govee", "mac", "Bluetooth MAC of the Govee strip",
                  lambda v: v.strip().upper() if MAC_PATTERN.match(v.strip())
                  else (_ for _ in ()).throw(UsageError(f"'{v}' is not a MAC.", "Like AA:BB:CC:DD:EE:FF")), str),
}


def write_setting(section, key, value):
    """Change one 'key = value' in settings.conf, keeping every comment and the layout."""
    lines = SETTINGS_FILE.read_text(encoding="utf-8").splitlines(keepends=True) if SETTINGS_FILE.exists() else []
    current, header_at, done = None, None, False
    for i, line in enumerate(lines):
        header = re.match(r"^\s*\[([^\]]+)\]", line)
        if header:
            current = header.group(1).strip().lower()
            if current == section:
                header_at = i
            continue
        if current == section and re.match(rf"^\s*{re.escape(key)}\s*[=:]", line):
            lines[i] = f"{key} = {value}\n"
            done = True
            break
    if not done:
        if header_at is None:
            lines += ["\n" if lines and lines[-1].strip() else "", f"[{section}]\n"]
            header_at = len(lines) - 1
        lines.insert(header_at + 1, f"{key} = {value}\n")
    SETTINGS_FILE.write_text("".join(lines), encoding="utf-8")


def settings_overview(settings, devices):
    say(f"angelo settings ({SETTINGS_FILE}):")
    for name, (section, key, explain, _parse, show) in SETTING_DEFS.items():
        raw = settings.get(section, key, fallback="")
        try:
            shown = show(raw)
        except ValueError:
            shown = raw
        say(f"  {YELLOW(f'{name:<16}')} {BOLD(f'{shown:<26}')} {SOFT(explain)}")
    say("\nAudio devices (angelo <name>): " + ", ".join(devices))
    say("\nChange one:  angelo settings <name> <value>    e.g. angelo settings bg.color white"
        "\n             angelo settings bg.brightness 25%   /   angelo settings govee off"
        "\nGuided:      angelo settings   (in a terminal)")


def set_one(settings, name, value):
    if name not in SETTING_DEFS:
        guess = suggest(name, SETTING_DEFS)
        raise UsageError(f"No setting called '{name}'.", (f"Did you mean '{guess}'? " if guess else "")
                         + f"Settings: {', '.join(SETTING_DEFS)}")
    section, key, _explain, parse, show = SETTING_DEFS[name]
    stored = parse(value)
    write_setting(section, key, stored)
    settings.set(section, key, stored)
    say(f"  saved: {name} = {show(stored)}   (used from the next 'angelo' start)")


def settings_add_device(devices):
    """Pick a sound card or paired Bluetooth device from a numbered list, give it a name."""
    taken = {d.mac for d in devices.values() if d.mac} | {d.match for d in devices.values() if d.match}
    options = []
    for sink in sink_names():
        if sink == BUS_SINK or sink.startswith("bluez_output"):
            continue
        short = re.sub(r"^alsa_output\.(pci-0000_)?", "", sink)
        if not any(t and t in sink for t in taken):
            options.append((short, f"sound card: {sink}"))
    for mac, name in paired_bluetooth_devices():
        if mac not in taken:
            options.append((mac, f"Bluetooth: {name}"))
    if not options:
        say("   Nothing new found. Bluetooth: pair it first (bluetoothctl pair/trust <MAC>), then try again.")
        return
    target = ask("Which output do you want to add?", options, default=None)
    while True:
        name = ask("Name to type for it (e.g. soundbar, speakers):").strip().lower()
        try:
            command_device_add([name, target], devices)
            devices.clear()
            devices.update(load_devices())
            return
        except UsageError as exc:
            say(f"   {exc}  {exc.hint}")


def command_settings(words, settings, devices):
    if words and words[0].lower() in ("show", "list", "ls"):
        settings_overview(settings, devices)      # always the overview, also in a terminal
        return 0
    if len(words) >= 2:
        set_one(settings, words[0].lower(), " ".join(words[1:]))
        return 0
    if words:
        name = words[0].lower()
        if name in SETTING_DEFS:
            section, key, explain, _parse, show = SETTING_DEFS[name]
            say(f"{name} = {show(settings.get(section, key, fallback=''))}   ({explain})\n"
                f"Change: angelo settings {name} <value>")
            return 0
        set_one(settings, name, "")      # -> 'no setting called ...' with suggestions
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        settings_overview(settings, devices)
        return 0

    groups = [
        ("defaults", "your default color + preset", ["color", "preset"]),
        ("background", "the glow behind the keys (--bg) and the dark color without it",
         ["bg.color", "bg.brightness", "dark.color", "dark.brightness", "bg.devices"]),
        ("fx", "default speed, detection and overall brightness", ["speed", "detect", "opacity"]),
        ("devices", "audio outputs: add or remove (speakers, headphones, sound cards)", []),
        ("tv", "Philips Ambilight TV", ["tv", "tv.brightness", "tv.strobe", "tv.latency", "tv.side",
                                        "tv.wake", "tv.screen_off", "tv.ips", "tv.macs"]),
        ("govee", "Govee LED strip", ["govee", "govee.mac"]),
    ]
    banner()
    say("angelo settings: optional, saved for every next run. Enter = keep, q = done.")
    try:
        while True:
            group = ask("What do you want to change?",
                        [(g, label) for g, label, _keys in groups] + [("done", "save + quit")], default="done")
            if group == "done":
                break
            if group == "devices":
                action = ask("Audio devices: " + ", ".join(devices),
                             [("add", "add a speaker / headphones / sound card"),
                              ("remove", "remove one"), ("back", "back")], default="back")
                if action == "add":
                    settings_add_device(devices)
                elif action == "remove" and devices:
                    name = ask("Which one?", [(d.name, d.summary()) for d in devices.values()] + [("back", "keep all")],
                               default="back")
                    if name != "back":
                        command_device_remove([name], devices)
                        devices.pop(name, None)
                continue
            keys = next(k for g, _label, k in groups if g == group)
            for name in keys:
                section, key, explain, parse, show = SETTING_DEFS[name]
                now_shown = show(settings.get(section, key, fallback=""))
                choices = None
                if parse is yes_no:
                    choices = YES_NO
                elif name == "tv.side":
                    choices = [("adapter", "the TV is next to the strip's adapter end"),
                               ("far", "the TV is next to the other end")]
                elif name == "preset":
                    choices = [(p.name, p.description) for p in PRESETS.values()]
                elif name == "color":
                    choices = [(en, nl) for en, nl in ENGLISH_COLOR_NAMES.items()]
                explain_lines = [explain]
                if name == "tv.latency" and process_running("fx_director.py.*--philips"):
                    if ask("Test the TV delay live (strip + TV flash together)?", YES_NO, default="no") == "yes":
                        command_tv_sync(settings)
                        settings.read(SETTINGS_FILE)
                        continue
                if name.endswith("color") and name != "color":
                    explain_lines.append("a color name (white, red, cyan ...) or hex like #808080")
                while True:
                    answer = ask(f"{name}", choices, default=now_shown, explain=explain_lines)
                    if answer == now_shown:
                        break
                    try:
                        set_one(settings, name, answer)
                        break
                    except UsageError as exc:
                        say(f"   {exc}  {exc.hint}")
    except WizardQuit:
        pass
    say("\nDone. Overview anytime: angelo settings show")
    return 0


# ---------------------------------------------------------------------------
def main(argv):
    settings = load_settings()
    devices = load_devices()
    words = [w for w in argv if w.strip()]
    first = words[0].lower() if words else ""

    if not words and sys.stdin.isatty() and sys.stdout.isatty():
        return command_wizard(devices, settings)
    if first in EXPLAIN_WORDS:
        banner()
        say(explain_text(settings))
        return 0
    if not words or first in HELP_WORDS:
        banner()
        say(help_text(devices, settings))
        return 0
    if first in COLOR_WORDS:
        say("Colors (English/Dutch both work):\n" + color_overview())
        return 0
    if first == "presets":
        say(presets_text())
        return 0
    if first == "devices":
        return command_device(["list"], devices)
    if first == "device":
        return command_device(words[1:], devices)
    if first in ("settings", "setting", "instellingen", "config"):
        return command_settings(words[1:], settings, devices)
    if first in ("fix", "repair", "herstel"):
        return command_fix()
    if first == "status":
        return command_status(settings)
    if first in ("logs", "log"):
        return command_logs(words[1:])
    if first == "tv":
        return command_tv(words[1:])
    if first in ("ambi", "ambilight"):
        return command_room_light("ambi", words[1:], devices, settings)
    if first == "govee":
        return command_room_light("govee", words[1:], devices, settings)
    if first in OFF_WORDS:
        if len(words) > 1:
            raise UsageError("'off' takes no other words.", "Just type: angelo off")
        return command_off(settings)

    return command_start(parse_start_args(words, devices, settings), settings)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except UsageError as exc:
        print(f"{ERR('angelo:')} {exc}", file=sys.stderr)
        if exc.hint:
            print(f"  {ERR_SOFT(exc.hint)}", file=sys.stderr)
        sys.exit(1)
    except SettingsError as exc:
        print(f"{ERR('angelo: config problem:')} {exc}", file=sys.stderr)
        log.error("config problem: %s", exc)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:  # e.g. 'angelo status | head'
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
    except Exception as exc:  # noqa: BLE001
        log.exception("angelo failed")
        print(f"{ERR('angelo:')} {exc}\n  {ERR_SOFT('Details: ' + str(log_file('angelo')))}", file=sys.stderr)
        sys.exit(1)
