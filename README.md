# Arch Linux / CachyOS music-reactive ambilight & RGB sync for Logitech, ASRock, Govee H6125 & Philips Ambilight via PipeWire, LedFx & OpenRGB. (`arch-poormans-audiosync-ambilight`)

Full Linux audio-reactive lighting & audio-routing setup. Syncs desk peripherals, room LED strip, motherboard, and TV directly to whatever audio is playing through PipeWire + LedFx, controlled with one Fish command (`angelo`).

Built on Arch Linux (CachyOS), `fish`.

## What `angelo` actually does

Run `angelo box <color>` and everything fires up in one go:

1. Connects directly to your Bluetooth speaker (`box`) or headphones (`koptelefoon`), or any other output you add yourself.
2. Turns on your **Govee H6125** LED strip over **BLE** and switches it to the chosen audio-reactive color preset.
3. Makes your **Philips Ambilight TV** follow the music **in your chosen color** (via the TV's expert `MANUAL_HUE` color; this TV refuses the normal manual mode): **idle** = your color, softly breathing with the music plus the TV's own slow drift; **kicks** = a brighter, whiter flash of your color on every kick; **hard parts** = a new full-power color every half beat (your color / rainbow / white). Flashes are fired on the **predicted** kick (measured BPM grid) minus the TV's ~0.1 s delay, so they land on the beat. `angelo ambi off` puts your own Ambilight style back.
   * **TV already on:** the screen stays on, only the Ambilight follows the music.
   * **TV off:** only the Ambilight lights up (Lounge Light), the screen stays off. *(Wakes it over the network with Wake-on-LAN if needed. Make sure your TV is hooked up with an ethernet cable.)*
   * `angelo off` puts the TV back exactly how it was.
4. Syncs your **Logitech keyboard, mouse, and motherboard** via OpenRGB + LedFx.

A lot of time went into tuning the animations so they stay clean, tight, and actually reactive to the music, not just random flickering. One command turns your entire room into one synced setup in whatever color you want.

If LedFx is already running, `angelo` reuses it, so switching color, preset or output takes about half a second.

### Quick options & examples

* **Full room sync:**

  ```fish
  angelo box yellow
  ```
* **Another preset** (`angelo <preset> <device> <color>`). `dynamic` = slow FX when calm, fast RGB rainbow blinking on the beat, EXTREME full-keyboard rainbow blinking on every kick for techno/hardstyle and kick sequences, a subtle charge-up when the tempo really climbs:

  ```fish
  angelo dynamic koptelefoon cyan
  ```
* **Desk only (`noleds`):** Keeps the Govee strip and Ambilight TV off, only lights up your keyboard & mouse (handy when you just want audio + desk).

  ```fish
  angelo box noleds
  ```
* **Dark-room visibility (`--bg`):** Can't see your keys when the LEDs dip during silence? Add `--bg` to keep a subtle background color on so your keyboard never hits 0% opacity in the dark. Works with every preset; the color & brightness are set in [`config/angelo/settings.conf`](config/angelo/settings.conf).

  ```fish
  angelo box noleds yellow --bg
  ```
* **Calmer or wilder FX (`speed:`):** `25%` calm … `100%` normal … `300%` wild (`--speed=0.5` still works). The default lives in `settings.conf`.

  ```fish
  angelo koptelefoon red speed:50%
  ```
* **When the wild FX kick in (`detect:`):** `100%` normal, `200%` much sooner, `50%` only on really hard parts. Aliases: `intensity:`, `sensitivity:`.
* **Dimmer (`opacity:`):** `opacity:60%` makes all lights dimmer (LedFx global brightness + Govee); nothing else changes.

  ```fish
  angelo dynamic koptelefoon yellow detect:200% opacity:70%
  ```
* **Just type `angelo`:** it asks everything step by step (device, preset, color, lights, glow, speed, detect, opacity), explains each option, shows the direct command for next time and starts it. Direct commands keep working as always.
* **Which room lights:** `nogovee` (TV on, Govee off), `notv` (Govee on, TV off), `noleds` (both off). While it's running, switch one light without stopping the rest (~0.5 s):

  ```fish
  angelo ambi off      # TV Ambilight off
  angelo ambi on
  angelo govee off     # Govee strip off
  angelo govee on
  ```
* **Turn everything off:**

  ```fish
  angelo off
  ```

## `angelo` CLI usage

In a terminal, `angelo` shows its output in the dennyangelo house style: yellow for names and commands, dark yellow for steps and numbers, with the dennyangelo banner on `angelo`, `angelo help`, `angelo settings` and `angelo status`. Piped or with `NO_COLOR=1` it's plain text.

Starting the lights in a terminal shows a **startup screen**: your logo (`config/angelo/logo.txt`, replace it with any ASCII art) with a yellow shimmer running over it, and the steps underneath (✓ done, animated dots on the busy one). It waits until the Govee strip is connected over Bluetooth and the TV takes the colors (they need a few seconds, max 20 s) before it says *Ready*. The logo (38 × 75) also heads `angelo`, `angelo help`, `angelo settings`, `angelo status` and `angelo ?`; the animated startup screen needs a terminal of about 76 × 42 (smaller ones get the dennyangelo banner). When loading is done the logo disappears and only the list of steps + *Ready* stays; `angelo status` shows the animated logo while it collects, then just the status. The original big version is kept in `config/angelo/logo-large.txt` (copy it over `logo.txt` to use it).

`angelo ?` explains how it works, including the **Bus**: all sound goes through the virtual output `LedFx_Bus` and that's what the lights listen to, so its volume (volume mixer / pavucontrol) is the easiest sensitivity knob: louder bus = the lights react sooner and harder, softer = calmer.

```fish
angelo                                         # help (also: angelo help)
angelo <device> [color] [options]              # default preset
angelo <preset> <device> [color] [options]     # another preset, e.g. dynamic
angelo off                                     # stop everything, room lights off
angelo                                         # questions that explain every option, then start
angelo ambi on|off   /   angelo govee on|off   # one room light on/off, the rest keeps going

angelo colors | presets | devices              # what you can choose from
angelo status                                  # what is running + recent errors
angelo tv                                      # what the TV reports (power, Ambilight)
angelo logs [name]                             # show logs (angelo, fx_director, govee, ambilight, ...)
angelo device scan                             # list sound cards + paired Bluetooth devices
angelo device add <name> <MAC | sound card>    # add an audio output
angelo device remove <name>
```

* Words can be in any order: `angelo red koptelefoon --bg` works too.
* **Devices:** `koptelefoon` (alias `headphones`), `box` (alias `speaker`), plus anything you add.
* **Presets:** `default` (the classic look), `dynamic`.
* **Options:**
  * `noleds` / `nolights`: desk peripherals only (Govee & TV off)
  * `--bg` / `bg`: background glow from `settings.conf` (default `#808080` at `0.40`)
  * `nogovee` / `tvonly`: keyboard, mouse + TV Ambilight (Govee off)
  * `notv` / `noambi`: keyboard, mouse + Govee strip (TV off)
  * `speed:<25-300>%` (or `--speed=0.5`): how fast the FX move
  * `detect:<25-400>%`: how easily the wild FX kick in (`dynamic`)
  * `opacity:<5-100>%`: global brightness of all lights
  * `--restart`: force a full LedFx restart (slower; use when something looks stuck)
* **Colors:** `rood`/`red`, `oranje`/`orange`, `geel`/`yellow`, `groen`/`green`, `cyaan`/`cyan`, `blauw`/`blue`, `paars`/`purple`, `roze`/`pink`
* Typos get a clear message with a suggestion, e.g. `angelo koptelefon red` → *I don't know 'koptelefon'. Did you mean 'koptelefoon'?*

## Presets

| Preset | Look |
| --- | --- |
| `default` | Smooth `wavelength` in your color with white peaks; gets brighter, faster and more contrasty on drops. Exactly the original `angelo` look. |
| `dynamic` | Follows the song in stages, driven by the real measured BPM. **Scenes:** the loudness is followed over ~1 s against the loudest part of the song: a real drop in loudness *without* the kick pattern = slow part, a short gap inside a drop doesn't count, each stage stays at least a few seconds (no flapping), except that a breakdown switches right away and a **drop** (loud again with kicks right after a soft part) jumps straight into EXTREME. The kick pattern counts as gone after ~2 missed kicks. The FX tempo ignores short BPM slips (a big jump must hold 4 s) and uses the kick tempo when the BPM measurement is unsure. **Calm** (slow part, or no regular kick pattern for 2.5 s; 3× longer while the music stays loud): never dark: your color softly on as a base, the **melody** (mids) gently moves over it from the center, in your color only. **Pulse** (a few kicks inside calm music, or kicks in a soft part: never EXTREME there): every kick blooms from the center in **your color gradient** (dark → color → light → a touch of white), no rainbow. **Groove** (a **regular kick pattern**: the kicks keep an even interval or sit on the measured beat grid, so piano chords and singing never start it): the *Trippy Visualizer* blinking: your color underneath, the peaks are **R + G + B side by side that blend into white**, real white and your color, rolling at max speed. **Synth** (held synth notes, detected with an FFT: clear notes that hold, unlike drums or vocals): the keyboard plays the **melody** in R+G+B→white and your color. **EXTREME** (techno / hardstyle: tempo ≥ 138 BPM with kicks, a kick sequence with loud bass, or a big drop, AND the loud part of the song: the same kicks at half loudness stay on the groove's your color + white gradient; the loudest part with a kick pattern goes rainbow at any tempo): every kick slams the rainbow (your color in between, white bursts) across the **whole keyboard** with soft edges and fades out over ~40% of a beat (a smooth tail, not a hard blink), black in between. On the **loudest parts** (loudest scene or white-out) the keyboard and mouse also **strobe white** with the TV: a ~60 ms white flash on every kick and one on the off-beat. **Absolute max** (the loudest part of the song, regular kicks, held ~1.5 s): first ~6 s of the trippy rainbow, then the colors turn **white kick by kick**, from the center keys outward (every kick still slams the whole keyboard, black in between: never a static white). It stays white at least 8 s, then eases smoothly (~3.5 s) back, through a warm white of your color, into the trippy colors, and the next white-out waits 15 s. The **TV** follows the stage the keyboard shows (a white punch when the drop hits) and `opacity:` dims the TV too. **Build-up** (the tempo really climbs for ~12 s): the trippy look on the kick band, bars growing and flashes getting snappier. The **G logo + 4 top LEDs and the mouse** only flash while a real kick pattern plays (otherwise a soft base, no blinking on piano/vocals), together on every kick (in EXTREME: every kick bursts in the trippy rainbow and eases into white as it fades), and the logo **switches sides on every kick**. The **mouse** does exactly the keyboard's kick effect (same band, gradient and fade, so the same kicks at the same moment) but not mirrored: every flash runs left → right over its 8 LEDs and fades out (center out ↔ edges in); in EXTREME the keyboard does that too. **Groove** flows over the whole keyboard (kick + bass, mirrored, long soft tail, rolling colors). **Transitions:** out of EXTREME into a slower part a long soft landing (*Dissolve* 2–3.5 s with a smooth brightness dip); otherwise a LedFx transition per stage (slow *Dissolve* into calm/synth, *Iris* into groove, *Push* into build-up, a quick flash *Through White* into EXTREME) plus a brightness fade-in (slow glow into calm, instant full power into EXTREME). **Build-up → drop:** when the loudness climbs for seconds toward a drop (riser, snare roll, filter opening, or a tempo build-up), keyboard + mouse, TV and Govee strobe together on an accelerating grid (every beat → half → quarter beat), darker between the hits and the TV whiter as it climbs; the strobe steps sit on the song's beat grid (so the speed-ups land on the beats); the drop is detected from a fast (~0.15 s) loudness and after a build-up its first kick already counts as the drop, and the drop's white strobe grows in over the first ~3 s (kick only first, then kick + off-beat). The TV fades its flashes with the keyboard's own fade timing per stage. **Shading:** every stage's gradient fades through darker shades of the colors (rolling dark ↔ bright = moving opacity) and blends via neighbor hues into your color (e.g. yellow → amber → orange), and in EXTREME every rainbow color blends into your color and dips into its own dark. `detect:` scales all thresholds. The **Govee strip**'s white kick flashes become fast rainbow flashes. |

Both presets drive the keyboard, mouse and TV. The Govee strip always runs its own BLE renderer (kick punches) in the same color; a preset can pass it extra flags via `govee_args` (`dynamic` uses `--rainbow-peaks`).

**`dynamic` on the room lights.** The stages also run on the TV and the Govee strip, within what each can take:

| Stage | TV Ambilight (one color, ≤ ~5 changes/s — faster crashed its API server) | Govee strip (15 segments in 5 zones, smoothed like the keyboard) |
|---|---|---|
| calm | the strip's look continued (same formula): low opacity, small lighter tints of your color wandering by on the melody | low opacity but always moving: a dim layer of your color drifting over the strip, plus two small glows in lighter tints (amber/lime around yellow) wandering up and down strip + TV, faster and brighter while the melody plays. The melody is measured against its own recent level, so it works at any volume; loudness only sets how far it opens up |
| pulse | your color blooms on every kick | the kick blooms from the center out over a dim, slowly moving base |
| groove / build | your color flash on kicks with bass (every other one almost white), easing down to a bass-following glow | your color + white flowing over the strip on the tempo, **off → on on every kick** (almost dark between the kicks) |
| synth | the TV's own color drift, wider + faster | R → G → B → white → your color, slowly rolling, with a light wave on the tempo |
| EXTREME | every kick a flash in the same rainbow as the Govee (your color mixed in every other one), as bright as the bass hits, easing down in steps to a glow that follows the bass; no flashes on non-bass sounds | the trippy rainbow (your color between every color) rolling over the strip on the tempo (2 colors per beat), **off → on on every kick** |
| loudest part / white-out | **strobe**: color flash → dim → white flash on the off-beat, every beat (~8 changes/s, the TV's max) | the rolling trippy rainbow melts into white |

The TV can only show one base color (per-LED colors are ignored by this model); its *colorDelta* spreads that color over the LEDs (a wide hue spread on the EXTREME flashes, your color ↔ white in groove). Its flashes land on a beat grid built from the kick intervals themselves (only when the kicks line up; otherwise it follows the live kicks). Because it's on WiFi, flashes are sent ahead of the kick: `latency_ms` in `[tv]` (default 150, change with `angelo settings tv.latency 200`) plus whatever extra the network is measured to take right now. Every flash carries a touch of white, every 4th is a white punch. Going back to a calmer part, the TV glides (~2.5 s) from what it showed to your color instead of jumping. Between the kicks the TV glides through the same rolling trippy rainbow as the Govee's center, every TV flash is sent to the Govee bridge (UDP 4049: moment + color) so the strip pulses at the same moment in the same color, and on the heaviest parts the strip strobes along with the TV. The director sends the strip its live state over UDP 4049 every frame change (stage, white-out, tempo, the desk's fade brightness), plus the keyboard's white strobes and build-up on/off steps, so strip and keyboard/mouse switch, strobe and fade at the same moment (`~/.cache/angelo/fx_state.json` is the fallback). The strip fires every kick from its own kick detector right away (no waiting on the TV's delayed flash, which then only brings its color), and in stage mode it renders at full FPS without waiting for LedFx data. The TV is the strip's continuation: between the kicks it shows exactly what the strip's next zone past its adapter end would show (same formula, same clock, computed ahead by the TV's delay), so the effect flows from the strip on into the Ambilight; `angelo settings tv.side far` if your TV sits at the other end. More TV settings in `angelo settings` → *tv*: `tv.brightness` (max Ambilight brightness), `tv.strobe` (strobe on the heaviest parts yes/no), `tv.wake` (wake a sleeping TV with Wake-on-LAN yes/no), `tv.latency`, `tv.macs`. TV and strip run ONE shared room mode (calm / pulse / groove / build-up / drop), so they always switch together; it holds: into the drop or a build-up is instant, anything else must last 1 s and a mode stays at least 2.5 s (the drop 4 s), so a flickering detection can't make them jump back and forth. With a beat grid, everything runs on the same clock: the TV flashes, the strip's kicks and the white strobes on keyboard, mouse and strip are all scheduled on the predicted kick and the exact half beat (no detection delay, no drift); the strip's own kick detector only fills in when there's no grid. Between the kicks the TV goes low like the strip (off → on on the kick). **Line the TV up with the strip: `angelo tv sync`** (also offered in `angelo settings` → tv → tv.latency while the lights run): the strip and the TV flash white together once a second; TV after the strip → right arrow (send it earlier), before → left (later), up/down = 50 ms steps, Enter saves `tv.latency` and the running lights use it right away. The color gradients on strip and TV move with the music: on the beat grid each beat they glide one step on (eased, in the first ~60% of the beat) and rest until the next kick, the same on both. Dim light on the strip is sent in finer steps (exact below 64, a brightness-scaled change threshold), so low-opacity fades stay smooth and keep their tint. Calm parts are dark, fast parts run at 100% (every drop kick full on strip and TV); between the kicks the opacity swells back up on the half beat (same beat clock on both), and going from your color to the colored rainbow happens gradually with the loudness instead of in one switch (no white punch): only after the kicks have run ≥ 8 s at the loudest part of the song, easing in over ~4 s (the drop goes colored right away). Synth parts use your color's tints, not red/green/blue. TV and strip use your color's neighbor tints too (e.g. yellow → amber/orange and lime): rolling through them in groove, drifting slowly in calm and pulse, and the TV's kick flashes step through them. The strobe only comes at the real top (the white-out, or the loudest part held ≥ 6 s in a drop) and the build-up strobe starts halfway the build-up. White only shows at real max power (loud parts, white-out, the end of a build-up); in calm parts and silence the TV and strip dim with the real loudness. Stage changes crossfade on the strip (~1.5 s, out of the drop ~2.5 s), and coming out of a strobe or build-up it eases back (~0.6 s); the hits themselves stay instant. **Strip + TV as one light (measured):** the TV renders the strip's own formula for the zone past the adapter end, *including the kicks* (the same kick bump + fade, gradient roll, opacity swell and white scene), at the same kick moments: while the director runs the strip only takes the director's kicks (its own detector is the fallback without it), so the flashes land together (measured: 129 of 130 within 60 ms). The gradient is finer (neighbor zones half a color apart), so the TV continues it instead of jumping to another color. The strip sends its zones as 5 colors (no more 15 blended colors of which only 3 got through per frame = stutter; BLE takes ~17 ms a packet, so 3 per frame keeps ~17-20 FPS). Strobe only during the white-out, on the kicks, and the strip snaps straight back to its gradient after it. Looks hold ≥ 4 s and must be wanted 1.5 s before switching (no flickering between looks). Calm: the hue (amber ↔ your color ↔ lime) and opacity visibly scroll over strip + TV. Debug: `touch ~/.cache/angelo/trace_on` + restart logs what strip and TV show to `~/.cache/angelo/trace_govee.log` / `trace_tv.log`. Between the kicks strip and TV keep a soft glow (no hard on/off stutter) with longer kick tails, and after a strobe there's no dark gap any more. **White scene** (the white-out at the absolute max): every kick flashes white on strip and TV, and in between the rainbow melts into your color's warm tints (gold/amber), not a washed-out pastel; the TV's strobe is just the kick flash + an off-beat white, fading out smoothly.

**Keyboard split:** the keyboard has two LedFx virtuals: `pro-gaming-keyboard-keys` (the keys) and `pro-gaming-keyboard-logo` (G logo + Caps/Scroll/Game Mode/Lighting LEDs), so the logo can follow the beat on its own. The original whole-keyboard virtual `pro-gaming-keyboard` is still there for your LedFx Scenes; LedFx switches between them automatically.

**Adding a preset:** open [`presets.py`](presets.py), copy `DynamicPreset`, give it a new `name` + `description`, and add it to `PRESETS` at the bottom. It's then usable as `angelo <name> <device> <color>`, with `--bg`, `--speed` and `noleds` working automatically.

## Adding your own audio device

```fish
angelo device scan
#   alsa_output.pci-0000_03_00.1.hdmi-stereo-extra3
#       -> angelo device add <name> 03_00.1.hdmi-stereo-extra3
#   40:C1:F6:92:40:F6  JBL Boombox 3
#       -> angelo device add <name> 40:C1:F6:92:40:F6

angelo device add soundbar AA:BB:CC:DD:EE:FF      # Bluetooth (pair it once first)
angelo device add monitor hdmi-stereo             # wired / HDMI output
angelo soundbar red                               # use it
```

Or edit [`config/angelo/devices.conf`](config/angelo/devices.conf) by hand:

```ini
[soundbar]
type = bluetooth
mac = AA:BB:CC:DD:EE:FF
govee_fast = no
aliases = sb
description = Living room soundbar
```

`type = soundcard` uses `match = <part of the sink name>` and an optional `profile = output:analog-stereo`. `govee_fast = yes` runs the Govee strip at 60 FPS (lowest latency, nice for wired outputs).

## Settings

Everything you'd want to tweak is in [`config/angelo/settings.conf`](config/angelo/settings.conf). Edit, save, run `angelo` again; no reinstall needed.

**Without editing files: `angelo settings`.** A guided menu (separate from a run, everything optional) for your default color + preset, the `--bg` glow color/brightness and the dark color without it, default speed / detect / opacity, audio devices (add one from a numbered list of your sound cards + paired Bluetooth devices, or remove one), the Philips Ambilight (on/off, max brightness, strobe, flash timing, which end of the strip it continues, wake-up, screen, IPs/MACs) and Govee on/off. Comments in the file are kept. Direct: `angelo settings show`, `angelo settings <name> <value>`, e.g. `angelo settings bg.color white`, `angelo settings bg.brightness 25%`, `angelo settings govee off`.

| Section | What |
| --- | --- |
| `[defaults]` | Color / preset used when you don't type one |
| `[background]` | `--bg` glow color + brightness, the glow without `--bg`, and which devices get it |
| `[fx]` | `speed`: how dynamic the FX are (0.25 – 3), `detect` (e.g. `100%`), `opacity` (e.g. `100%`) |
| `[tv]` | TV IPs, MACs (Wake-on-LAN), `screen_off_if_tv_was_off`, on/off |
| `[govee]` | Govee MAC, venv python, on/off |

## Hardware

* **Keyboard:** Logitech G Pro Gaming Keyboard (`pro-gaming-keyboard`, OpenRGB ID `1`, 93 pixels)
* **Mouse:** Logitech G502 X PLUS Wireless (`g502-x-plus`, OpenRGB ID `0`, 8 pixels)
* **Motherboard:** ASRock B650M Pro RS WiFi (`asrock-b650m-pro-rs`, OpenRGB ID `2`, 1 pixel)
* **LED Strip:** Govee H6125 (Bluetooth LE via `bleak`)
* **TV:** Philips 55PUS6262 Ambilight TV (Wake-on-LAN over ethernet, JointSpace API port `1925` (Ambilight colors driven by `fx_director.py --philips`), IPs `192.168.2.30` / `192.168.2.20`)
* **Audio outputs:**
  * `koptelefoon`: DT 770 Pro (Ryzen HD Audio, `10_00.6` analog stereo)
  * `box`: Bluetooth speaker (`40:C1:F6:92:40:F6`)

## How it works

```text
Audio (browser / system)
        │
        ▼
PipeWire null sink: LedFx_Bus  ──►  active output (any device from devices.conf)
        │  (monitor)
        ├─► LedFx (127.0.0.1:8888)
        │     ├─► OpenRGB SDK server (127.0.0.1:6742)
        │     │     ├─► Logitech G502 X PLUS (id 0)
        │     │     ├─► Logitech G Pro Gaming Keyboard (id 1)
        │     │     └─► ASRock B650M Pro RS WiFi (id 2)
        │     ├─► DDP 4048 ─► govee_ledfx.py ─► Govee H6125 (BLE)
        │     └─► DDP 4049 ─► philips_ambilight_ddp.py ─► Philips TV (JointSpace)
        │
        └─► fx_director.py (kick / tempo / drop detection)
              └─► preset (presets.py) ─► LedFx effects on keyboard, mouse & TV
```

* **LedFx_Bus is created automatically:** permanently by `install.sh` (`~/.config/pipewire/pipewire.conf.d/99-ledfx-bus.conf`) and on the fly by `angelo` if it's missing. `angelo` links the bus to the output you picked; `scripts/route_yt_bus.sh --watch` keeps new streams (browser, YouTube Music, …) routed into it.
* **Fast switching:** a healthy LedFx is reused (~0.5 s). LedFx is restarted from the golden config when it isn't running, when OpenRGB had to be restarted, when it lost its audio input, or with `--restart`.
* **Single OpenRGB instance:** `openrgb.service` (`systemd --user`) runs the SDK server on port `6742`. The duplicate `~/.config/autostart/OpenRGB.desktop` entry is removed so OpenRGB doesn't scan devices twice (`0..5`). The service starts with your desktop (`graphical-session.target`), not at boot: OpenRGB needs a screen and crashed when it started before login.
* **Auto-recovery:** If a USB device is replugged or port `6742` stops responding, `angelo` restarts OpenRGB cleanly, waits until `6742` is listening, and writes the live OpenRGB IDs into `~/.ledfx/config.json`.
* **Golden config:** `~/.ledfx/config.json.golden` is restored whenever LedFx (re)starts so broken sessions don't stick around.
* **Logs:** every part logs to `~/.cache/angelo/logs/<name>.log` (`angelo logs`, `angelo status` shows recent errors).

## Repo structure

| Path | What it does |
| --- | --- |
| `angelo.py` | The `angelo` command: argument parsing, help & error messages, audio routing, starting everything |
| `fish/angelo.fish` | Thin Fish wrapper (symlinked to `~/.config/fish/functions/angelo.fish`); finds the repo and runs `angelo.py` |
| `config/angelo/settings.conf` | Your settings: `--bg` glow, FX speed, TV, Govee |
| `config/angelo/devices.conf` | Your audio outputs (`koptelefoon`, `box`, …) |
| `presets.py` | Light presets (`default`, `dynamic`) |
| `rgb_repair.py` | Re-attaches the keyboard/mouse in LedFx after unplugging + replugging (`angelo fix`) |
| `fx_director.py` | Background process that runs the chosen preset on the LedFx desk/TV virtuals |
| `audio_monitor.py` | Audio levels from `LedFx_Bus` + kick/tempo/drop detection |
| `govee_ledfx.py` | Govee H6125 BLE bridge (runs inside `~/govee-env`) |
| `philips_ambilight_ddp.py` | Old DDP bridge (`4049/udp`), not used anymore: this TV refuses manual Ambilight colors |
| `philips_tv.py` | TV power / Lounge Light / Wake-on-LAN logic (`python3 philips_tv.py status`) |
| `angelo_common.py` | Shared paths, colors, settings loader, logging, LedFx API helpers |
| `scripts/route_yt_bus.sh` | Keeps audio routed into `LedFx_Bus` |
| `config/ledfx_config.json` | Golden LedFx config (copied to `~/.ledfx/config.json.golden`) |
| `config/ledfx_stock.json` | Base LedFx effect per virtual |
| `plugins/dennyangelo.py` | Custom LedFx effect plugin |
| `systemd/openrgb.service` | `systemd --user` unit for OpenRGB SDK server (`6742`) |
| `systemd/ledfx.service` | Optional `systemd --user` unit for a standalone LedFx (port 8000); not enabled, because `angelo` starts LedFx itself |
| `autostart/OpenRGB.desktop` | Backup copy of the removed duplicate autostart entry |

**Only the keyboard's top buttons light up?** OpenRGB can number the devices differently after a reboot, so the keyboard gets the mouse's few LEDs. Every `angelo` start waits until OpenRGB has detected keyboard + mouse and checks the numbers; if they changed, LedFx is restarted with the right ones (LedFx only reads them when it starts, so changing them in its settings while it runs does nothing).

## Install on a fresh machine

```fish
git clone https://github.com/dennyangelo/arch-poormans-audiosync-ambilight.git ~/arch-poormans-audiosync-ambilight
cd ~/arch-poormans-audiosync-ambilight
chmod +x install.sh
./install.sh
```

The repo can live anywhere: `install.sh` symlinks the Fish function, which finds its way back to the repo (or set `set -Ux ANGELO_DIR /path/to/repo`).

After installing:

1. Pair the Bluetooth speaker (`40:C1:F6:92:40:F6`) once if you use `angelo box`.
2. Make sure `ledfx` is installed (`angelo` checks `PATH`, Flatpak, and `~/govee-env`).
3. Check the IPs / MACs of your TV and the Govee MAC in `config/angelo/settings.conf`. Connect the TV via ethernet for Wake-on-LAN.
4. Run `./install.sh --check` to verify everything.

## Troubleshooting

* **Something doesn't light up:** `angelo status` shows what runs and the latest errors; `angelo logs <name>` shows the full log.
* **Lights don't react to the music:** `angelo <device> <color> --restart` restarts LedFx from the golden config.
* **Keyboard or mouse dark after unplugging it:** fixed by itself a few seconds after plugging it back in while the lights run (OpenRGB keeps a dead handle for it: angelo restarts OpenRGB, through your `openrgb.service` if that runs, waits until the keyboard is listed again, reconnects the LedFx devices and restores the logo/keys split). By hand: `angelo fix`.
* **TV went to sleep and the Ambilight with it:** while the lights run, angelo checks the TV every 5 s: Ambilight off -> back on; TV not answering -> Wake-on-LAN, then screen off + Ambilight on (it fell asleep, so nobody's watching; `angelo tv screen on` keeps the screen on instead). Screen off by hand with the Ambilight still running: `angelo tv screen off`.
* **TV screen turns on although the TV was off:** your TV drops off the network in standby, so Lounge Light can't be reached. `angelo logs ambilight` says so. Check *Switch on with Wi-Fi / network standby* in the TV settings, or set `screen_off_if_tv_was_off = no`.
* **`angelo tv screen off` and the Ambilight stops following the music:** some TVs (like the 55PUS6262, even on ethernet) only answer for a few seconds in standby (Lounge Light), so the music colors can't reach it (the Ambilight stays on one color). Keep the TV on and switch the picture off with the TV's own menu instead: *Settings → Eco settings → Screen off* (any key turns it back on); the Ambilight keeps following the music. After a screen-off the keep-alive waits 90 s before waking the TV, so the switch to Lounge Light isn't undone.
* **Keyboard resets to default Logitech wave after unplugging:** run `angelo <device> [color]`. It checks Direct mode on the keyboard and restarts OpenRGB cleanly if the handle went stale.
* **Duplicate OpenRGB devices (`0..5`):** check `pgrep -af openrgb` and `ls ~/.config/autostart/` to make sure only `openrgb.service` is launching it.
* **OpenRGB timeout:** verify port `6742` is listening with `ss -tulpn | grep 6742`.
* **Bluetooth device won't connect:** pair & trust it once: `bluetoothctl pair <MAC>; bluetoothctl trust <MAC>`.
