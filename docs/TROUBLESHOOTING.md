# Troubleshooting

First run `python mavi_app.py --diagnose` (or `run_mavi_console.bat`). Logs: `%APPDATA%\MAVI\mavi.log` (secrets are redacted).
A message ending "Log id E-1A2B3C" means the full traceback is in the log under that id.

| Symptom | Cause / fix |
|---|---|
| Nothing happens when I hold F8 | Check the hint MAVI printed at start-up. Another program may own F8 or security software blocks keyboard hooks: change the key (Settings > Hotkeys) or use `Ctrl+Alt+Space`. If MAVI says "toggle mode", press once to start and again to stop. Apps running **as Administrator** do not deliver keys to a normal-user hook - run MAVI as admin too if you need F8 there. |
| "No microphone found" / "couldn't open the microphone" | Windows Settings > Privacy > Microphone: allow desktop apps; pick the default input device; close apps that hold the mic exclusively. |
| "speech-recognition service is unreachable" | The default engine (Google) needs internet. Type commands, or install `faster-whisper` and choose `whisper` (slower on an i3). |
| MAVI asks "whom are you talking about?" / forgets what we just said | MAVI now keeps the conversation (Memory, on by default; Settings > General > Remember our conversations). If it is off, or you pressed *Forget everything*, she starts fresh. Check *Memory* in the main window: it lists exactly what she remembers. |
| The voice is male / robotic | Settings > General > *Voice engine*: pick *Natural online voice* (needs `pip install edge-tts miniaudio` and internet) or leave *Auto* and say Yes to the one-time question. Offline she needs a *female* Windows voice: Settings > Time & Language > Speech > Add voices (Heera / Zira / Hazel). Use *Test voice* to hear it. |
| It answers but I hear nothing | Settings > General > Speak answers; Windows needs a SAPI voice (Settings > Time & Language > Speech). Hindi text is read by an English voice unless a Hindi voice is installed. Check `--diagnose` "Audio playback". |
| Globe doesn't move with my voice | It follows the real audio RMS. If `sounddevice` is missing MAVI falls back to a clock-driven envelope of the same samples (see `--diagnose`). |
| "Tesseract OCR is not installed" | Install from https://github.com/UB-Mannheim/tesseract/wiki, restart MAVI or set the path in Settings > Screen > Detect. "screen diagnostics" lists every check (language data, round-trip). For Hindi OCR tick the Hindi data in the installer and set OCR languages to `eng+hin`. |
| "can't interpret the screen" | No vision model and no OCR text. Configure a vision model (Settings > AI) **that really supports images** or install Tesseract. |
| Black screenshot | DRM/protected windows and locked screens cannot be captured. |
| Instagram / WhatsApp open in my browser but MAVI won't follow / send for me | By design in own-browser mode (default): MAVI can't click buttons in your own Chrome. It opens the profile/chat; you press Follow/Send. To let MAVI click, switch off Settings > Safety & services > "Use my own browser for EVERYTHING" - then it uses its separate automation browser (log in there once; Google sign-in is not possible in it). |
| YouTube opens in a "guest" Chrome and I can't sign in / warning "unsupported command-line flag --no-sandbox" | That was MAVI's *automation* browser (separate profile). Google does not allow sign-in in automated browsers, and MAVI does not try to hide automation. Now YouTube opens in **your own Chrome** (Settings > Safety & services > "Play YouTube in my own Chrome", on by default). Several Chrome profiles? Put the folder name (e.g. `Profile 1`; see `chrome://version` > Profile Path) in "Chrome profile folder". The warning bar is also gone from the automation browser. |
| "I couldn't read the results ... click the one you want" | YouTube's page could not be read (offline, consent screen, layout change). MAVI opened the results in your Chrome instead of guessing. |
| The orbit / globe looks pixelated or soft | Settings > General > "Globe sharpness": `auto` (default) paints at full screen resolution and only lowers it if your PC cannot keep up; `ultra` never lowers it; `performance` is deliberately low-res. "Floating orbit size" makes the orbit bigger (96-480 px). Both apply after a restart. A 4K / 8K picture of the orbit: `python tools/export_globe.py --size 4096`. |
| YouTube/Instagram only "opens the page" | Browser automation is missing: `pip install playwright` and have Chrome or Edge installed (or `playwright install chromium`). |
| "You're not logged in to Instagram" | A MAVI browser window opened; log in there once (its profile is kept in `%APPDATA%\MAVI\browser_profile`). |
| "I couldn't find the Follow button / layout may have changed" | The site changed. MAVI will not guess screen coordinates. Report it (the selectors are in `mavi/social.py`, top of file). |
| "Slow down - I wait N seconds between actions" / daily limit | Deliberate safety limits (Settings > Safety & services). |
| SMS: "no SMS service is connected" | See `env.example.txt`; only Twilio is supported. |
| "VS Code isn't installed" | Install it, or ensure `code` is on PATH. Files are still created. |
| Game "tkinter is missing" | Re-run the Python installer with "tcl/tk and IDLE" ticked. |
| MAVI is "already running" | Look in the tray (hidden icons). |
| High CPU | Lower "Globe frame rate" (Settings > General); the animation stops completely while the window is hidden. |
| Everything fails after an update | Delete `%APPDATA%\MAVI\settings.json` (keeps contacts); your original script is in `backup_original/`. |
