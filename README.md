# MAVI 2.0 - autonomous AI desktop assistant (Windows)

Upgrade of your original single-file `MAVI_claude.py`. Everything that worked (apps/windows, volume, brightness, alarms,
typing, mouse, scrolling, power, screen reading, AI chat) is preserved; the Tk window was replaced by a PySide6 energy-globe
interface, and the command layer was rebuilt around validated tools. **Read `docs/TEST_REPORT.md` first: it says exactly
what was tested and what could only be written, not run, on the development machine (no Windows, no Qt, no microphone).**

## Quick start (Windows 10/11, Python 3.10+)

1. Double-click `install_windows.bat` (creates `.venv`, installs `requirements.txt`, prints an environment check).
2. Optional but recommended: Tesseract OCR (<https://github.com/UB-Mannheim/tesseract/wiki>), Chrome or Edge, VS Code.
3. Set your AI key once (Command Prompt): `setx OPENROUTER_API_KEY "sk-or-..."` - or use Settings > AI. See `env.example.txt`.
4. Double-click `run_mavi.bat`. MAVI starts with the globe; closing the window hides it to the system tray.
   `run_mavi_console.bat` shows start-up errors; `python mavi_app.py --diagnose` prints an environment report without the GUI.

## Using MAVI

* **Hold F8** and speak, **release** to send. A small glowing orbit appears at the top-centre of the screen (LISTENING ->
  THINKING -> SPEAKING) even if MAVI is hidden. F8 also interrupts MAVI while it is talking. Fallback key: `Ctrl+Alt+Space`
  (change both in Settings > Hotkeys). If Windows blocks the keyboard hook, MAVI falls back to press-to-start / press-again-to-stop.
* Or type: **Type** button (or `Ctrl+K`) in the main window.
* Tray menu: Show, Hide, Voice On/Off, Settings, Exit. Start-with-Windows is **off** until you tick it in Settings > General.

### Things you can say (English, Hindi, Hinglish, mixed, typos tolerated)

| Goal | Examples |
|---|---|
| Open things | "Open Instagram." - "Instagram kholo." - "VS Code kholo" - "open calculator" |
| Search a profile | "Open Instagram and search Techno Gamerz." - "Instagram kholo aur Techno Gamerz ko search karo." - "Instagram par Techno Gamerz ko dhoondo." |
| Play video | "Play Techno Gamerz's latest Resident Evil video." - "YT pe kuch mast laga." - "Koi badiya si video chala do." - "Find a Python tutorial." - "Open another video by this creator." - "Stop the video." |
| Projects | "Create a Python game and save it on my Desktop inside a folder named py_game. Open it in VS Code and run it." - "VS Code khol ke Python game bana." - "run it" - "debug my project" |
| Social | "Follow this account." - "Techno Gamerz ko follow karo." - "Isko unfollow kar do." - "Check whether I already follow this profile." - "Open my messages." |
| Messages | "Message Rahul on Instagram saying hello." - "Usko message bhej do." - "Rahul ko WhatsApp pe 'kal milte hain' bhej do." |
| Contacts / SMS | "Save Rahul's number 9876543210." - "Show my saved contacts." - "Find Rahul." - "Update Rahul's phone number." - "Send SMS to Rahul saying hi" (needs an SMS service) |
| Screen | "What's on my screen?" - "Meri screen pe kya hai?" - "What is this error?" - "Read the text on my screen." - "Select a region and explain it." - "screen diagnostics" |
| System (unchanged) | "set volume to 40 percent", "mute", "set brightness to 60", "set an alarm for 7 AM", "set a timer for 10 minutes", "scroll down slower", "lock the computer", "shut down" (asks first) |
| Math | "What is 25 x 4?" -> "100." |

Follow-ups work: after MAVI opens a profile, "usko message bhej do" / "is account ko unfollow karna hai" refer to it; after creating a
project, "open it in VS Code" and "run it" refer to it. If a detail is missing MAVI asks one short question.

## Answers: voice vs screen
MAVI answers in one short sentence by default. The voice never reads code blocks, Markdown symbols or URLs; long answers are
summarised aloud ("The rest is on screen.") and shown in full under the globe. Only actions that were actually verified are reported
as done; unverified results say so.

## Memory and voice
**She remembers.** Every exchange (what you said, what she answered) is stored in `memory.db` on *this PC only*, for 365 days by default,
so a follow-up such as *"how old is he?"* / *"what is his age?"* works - also after a restart. Secrets (API keys, passwords) are redacted
before storing. What is sent to your AI provider for a request is only the last 16 turns, a short summary of older conversation and the few
older exchanges that match the question. Open **Memory** in the main window to search, export, switch off or **Forget everything**
(or say *"forget our conversation"*). Settings > General: remember on/off, how long, summarise old conversations on/off.
**Her voice** is a woman's: with the optional `edge-tts` + `miniaudio` packages and your OK (asked once) she uses Microsoft's natural online
voice (default *Neerja*, Indian English; Hindi text uses *Swara*) - **the text she speaks is sent to Microsoft**; otherwise (or offline) a
female Windows voice (Heera/Zira/Hazel...). Settings > General > *Voice engine* / *Test voice*. Replies are phrased like talking, not reading.

## Social media and messaging (read this before using it)
Supported through a registered action system (`mavi/social.py`, `mavi/sites.py`):

> **Default (own-browser mode):** pages open in *your* browser; follow / unfollow / send / status checks are handed to you (MAVI cannot click there). The automation described below applies only when Settings > "Use my own browser for EVERYTHING" is switched off.

| Platform | Actions | How | Login |
|---|---|---|---|
| Instagram | open, search, open profile, follow status, follow, unfollow, open inbox, send DM | Browser automation of **your own** logged-in session (Playwright + Chrome/Edge). No official API exists for these actions on personal accounts. | Log in once in the MAVI browser window. MAVI never sees/stores your password; 2FA is yours to complete. |
| WhatsApp | open, send message | WhatsApp Web click-to-chat link (needs a phone number) | Scan the QR code once. |
| SMS | send | Twilio (your own account) only | env vars; otherwise MAVI says SMS isn't available. |

Safety rules enforced in code (and covered by tests): the exact account is used (an exact username directly; a display name only proposes a
candidate you must confirm); the current follow state is read first and never clicked if already in the requested state; follow/unfollow and
messages need your confirmation (messages show recipient and text; only a recipient you list under "Trusted message recipients", or the
"follow without asking" switch, skips the prompt); a minimum gap and a daily cap apply; no bulk actions; delivery/"read" is never claimed;
no coordinates are clicked. **Instagram's terms restrict automated actions** - use sparingly; an account can still be rate-limited or flagged
by the platform. The selectors were verified only against local fixture pages, not live Instagram/WhatsApp (see Known limitations).

## Projects
`project_create` resolves your real Desktop (OneDrive-aware), inspects the folder, never overwrites without confirmation (keeps `.bak`),
writes complete projects (Snake/Pong/Tic-tac-toe, calculator, website, Node starter, script), syntax-checks, checks dependencies, launches
and captures crashes, opens VS Code and verifies its window, then reports each step.

## Screen analysis
Order: compatible vision model (verified to accept images) -> Tesseract OCR text -> both when useful -> actionable diagnostic.
Tesseract is found via Settings path, `TESSERACT_CMD`, PATH, the registry and the usual install folders, then *run* to prove it works.
Screenshots sent to a cloud model are confirmed first and obvious secrets are blacked out when OCR works. "screen diagnostics" (or
Settings > Screen > Detect) shows every check.

## Where things live
`%APPDATA%\MAVI\` : `settings.json` (no secrets), `mavi.log` (redacted, full tracebacks with an `E-XXXXXX` id), `contacts.json`,
`projects.json`, `browser_profile\` (the automation browser's logins - not used for YouTube by default), `alarms.json`,
`memory.db` (**what you and MAVI said - see "Memory" below**). Your original MAVI settings carry over.

## Code map
```
mavi_app.py            launcher (--background, --diagnose, --no-hotkey)
mavi/core.py           Qt-free orchestrator: pipeline, confirmations, context, push-to-talk flow
mavi/tools.py          Action/ToolResult schema, validators, registry, executor (confirm, rate-limit, error handling)
mavi/intent/           multilingual lexicon, intent engine, context, LLM planner (proposes JSON only), safe math
mavi/legacy_router.py  your original command rules + handlers (TypeError fixed)
mavi/winctl.py         your original Windows control (windows, apps, volume, scroll, keys, power)
mavi/web.py social.py  Playwright worker, YouTube, Instagram, WhatsApp
mavi/projects.py templates.py contacts.py sms.py security.py vision.py browser.py ai.py alarms.py
mavi/voice/            tts.py (real-amplitude playback), stt.py (push-to-talk), hotkey.py (global key-down/up)
mavi/ui/               scene.py (globe geometry), globe_widget.py, overlay.py, main_window.py, settings_dialog.py, bridge.py ...
tests/                 132 tests;  python run_tests.py
backup_original/       your untouched MAVI_claude.py
```


## Orb-first Talk Mode and optional webcam gesture control

Install the optional dependencies with `pip install opencv-python mediapipe` (or install the updated optional requirements). MAVI opens in an orb-only full-screen Talk Mode. Use the system-tray menu **Enable Orb Pinch Control...** to enable the webcam; pinch thumb and index finger on BOTH hands, then move your hands apart/together to expand or shrink the orb. Pinch detection tolerates brief webcam tracking dropouts; expanding the orb reveals the embedded chat history and text input. The camera remains off until you enable this control. On first run MAVI asks permission to download Google's MediaPipe Hand Landmarker model (about 8 MB); it is stored locally under MAVI's application data. Camera frames and hand landmarks are processed locally and are not uploaded.

Show both hands to the camera. Pinch thumb and index finger on both hands to establish the starting distance; then move your hands apart to enlarge the holographic circle or together to shrink it. Press **R** to recalibrate, **P** to toggle the preview, and **Esc** or **Stop** to release the camera. Camera control is opt-in and does not start automatically.
