# What changed, and why

## MAVI remembers; a woman's natural voice; a redesigned interface
* **Memory.** The conversation was only kept in RAM (lost on every restart) and only for chat answers, so a follow-up like "what is his age"
  reached a model with no idea who "he" was. Now every exchange is stored (`memory.db`, local), the model gets recent turns + a rolling summary +
  relevant older exchanges + who was mentioned, the planner sees the dialogue, person-pronoun questions go straight to the chat, and a Memory
  window / "forget our conversation" give control. See `mavi/memory.py`.
* **Voice.** MAVI used Windows' *default* voice (often male). She now picks a female voice, can use a natural online neural voice (Neerja /
  Swara, with your consent), speaks text cleaned for talking, and her persona prompt asks for natural, conversational answers. She says she is an AI if asked.
* **Interface.** Scrollable chat bubbles (Markdown, code boxes, Copy), earlier conversation shown above new messages, quick-action chips, a
  cleaner header, Memory and New chat buttons, captions under the floating orbit (what she heard / says), voice ripples on the orbit,
  Voice / Memory / Captions settings with a Test voice button.

## Everything browser-related now opens in YOUR browser (new default)
Settings > Safety & services > **"Use my own browser for EVERYTHING"** (on by default): MAVI never starts its Playwright/Chromium browser.
YouTube, Instagram and WhatsApp Web open in your normal, signed-in Chrome. MAVI cannot click or read buttons in a browser it does not
control, so: opening Instagram / a profile (exact username) / your DMs / WhatsApp Web works fully; searching for a *name* opens a
site-restricted Google search for you to choose from; **sending** a DM / WhatsApp message opens the chat (WhatsApp with the text typed in,
Instagram with the text copied to the clipboard) and *you* press Send; **follow / unfollow / "do I follow X?"** open the profile and say
plainly that nothing was done. None of these is ever reported as successful. Turn the switch off to get the old automation behaviour back.

## YouTube opens in your own Chrome; sharper orbit; 4K+ export
* **"Play a song on YouTube" opened a guest browser where sign-in was impossible.** That was MAVI's Playwright automation browser (separate
  profile, `--no-sandbox` warning bar). Google refuses sign-in in automated browsers. Now MAVI finds the video over plain HTTP and opens it in
  *your own* Chrome (optionally a chosen profile folder), where you are already signed in. Switchable in Settings; the automation path is
  unchanged for everything else, and no longer shows the `--no-sandbox` warning.
* **Pixelated orbit.** My earlier CPU optimisation painted the main-window globe at <= 240 logical px and stretched it (3-4x on a 150-200 %
  or 4K display). The globe is now painted at the screen's native device resolution; "auto" lowers it only if the PC cannot keep up,
  "ultra" never does. The floating orbit size is configurable (96-480 px). `tools/export_globe.py` writes crisp 4096 / 8192 px PNGs.

## Floating orbit / globe restyled to the supplied reference picture
The globe now matches `docs/globe_reference.png`: nine tilted elliptical orbits, each a bundle of three thin streaks that slowly flip about
their long axis (3-D feel) with a tapered travelling highlight; a white-gold flare core with long soft beams and a yellow glow filling the
sphere; gold/white/amber dust (a few soft bokeh dots) around and outside the rings. The glow fades out before the widget edge (no visible
box) and the outer ring is capped so it is never clipped at loud peaks. Audio reactivity, states and timings are unchanged.
CPU: the orbit costs about the same per frame as before (~5 ms), the main-window globe slightly less (~9 vs ~11 ms) because big globes are
painted at <= 240 px and scaled up. See `docs/F8_AUDIT.md` for the F8 / orbit / interface audit and the bugs fixed.

## The recurring `TypeError` - root cause
No log file was supplied, so the failure was reproduced by running your real `CommandRouter` code path headlessly:

```
File "MAVI_claude.py", line ~1911   def A(name: str, **args) -> Action: return Action(name, args)
TypeError: A() got multiple values for argument 'name'
```
Every rule that builds an action with an argument called `name` - `open_app` (any "open <app>" that was not a known website),
`switch_window`, `window_op`, `shortcut` - called `A("open_app", name=...)`, which collides with `A`'s own first parameter.
`CommandRouter.parse()` only caught `ValueError`, so the `TypeError` escaped to `_process()`'s catch-all, which printed
"Something unexpected went wrong (TypeError)". "Instagram"/"Techno Gamerz" requests hit it because no site rule matched them and the
generic `open (.+)` app rule produced `A("open_app", name=...)`. (If you look in `%APPDATA%\MAVI\mavi.log` of the old version you should
find this exact message.)

Fix: `A(action_name, /, **args)` (positional-only) in `mavi/tools.py`; plus every handler result is normalised to `ToolResult`,
arguments are validated against typed specs, unknown arguments are rejected, and unexpected exceptions are logged with a full redacted
traceback and a short `E-XXXXXX` id while the UI shows one concise line. Regression tests: `tests/test_core_logic.py::TypeErrorRegression`
(it also executes your original file to prove the bug existed).

## OCR "Tesseract not installed"
The original cached the first lookup result for the whole session, never ran the executable to check it, had no Settings path, and
never looked at language data. `mavi/vision.py` now detects (Settings, env, PATH, registry, common folders), verifies by running
`tesseract --version/--list-langs`, persists a working path, never caches a failure, checks language data, performs an OCR round-trip in
diagnostics and prints the official installer URL.

## Preserved
Alarms/timers, volume (pycaw), brightness, window management, app discovery (Start Menu index), keyboard/mouse/typing, scroll controller,
power commands (still confirm), browser tab shortcuts, page read/summarise, screen read/analyse, AI provider logic (OpenRouter + Ollama),
settings location. Original file kept in `backup_original/`.

## Replaced
Tk GUI -> PySide6 globe UI + tray + mini-orbit. `pyttsx3.say()` -> render to WAV and play ourselves so the globe can follow real RMS.
Always-on microphone/wake word -> push-to-talk (F8). Regex-only routing -> multilingual intent engine + validated plan, regex kept as fallback.

## Orb-first Talk Mode update

- Replaced the default dashboard with a full-screen orb-only Talk Mode.
- Added a lower-screen caption for recognised user speech and MAVI's reply.
- Added an embedded expandable chat/history + text input layer controlled by two-hand pinch sizing.
- Kept the global F8 push-to-talk listener independent of the embedded text panel.
- Rebuilt the F8 floating indicator as a Dynamic-Island-style capsule with unfold/fold geometry and opacity transitions.
- Gesture tracking is now presentation-only: it drives the main orb instead of opening a second gesture-control window. It remains opt-in from the system tray for camera privacy.


## Pinch reliability and monitor Dynamic Island refinement

- Relaxed thumb/index pinch recognition to tolerate normal webcam landmark variation.
- Kept the two-hand distance calibration through brief missed pinch frames and short hand-tracking dropouts.
- Added duplicate-handedness fallback so both tracked hands remain usable if MediaPipe labels them the same.
- Made orb expansion/collapse thresholds easier to reach and added hysteresis to avoid flicker.
- Rebuilt the F8 island as a wider dark-glass capsule with a subtle metallic edge, sensor-like centre detail, live orb, state text and caption.
- Positioned the capsule 38 logical pixels below the top edge so it sits below a typical monitor's top-centre webcam.
- Added regression tests for brief pinch dropout and duplicate hand labels.
