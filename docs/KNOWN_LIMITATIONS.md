# Known limitations (honest list)

**Not testable on the development machine (Linux sandbox) - written carefully, but unverified until you run them on Windows**
* The whole PySide6 GUI: window layout, tray icon/menu, transparency, always-on-top, "never steals focus" overlay flags
  (`WS_EX_NOACTIVATE`), region picker, confirmation dialogs, alarm pop-up. Only imports and painting maths were exercised with a stub Qt.
* The Windows low-level keyboard hook (F8 key-down/key-up), the stuck-key watchdog against a real keyboard, the `RegisterHotKey` fallback.
* Real microphone capture, real Google/Whisper recognition, Hindi/Hinglish recognition quality.
* SAPI/pyttsx3 synthesis and `sounddevice` playback on real hardware (the amplitude pipeline is tested with generated audio).
* pycaw volume, brightness, window enumeration, Start-menu index, power commands (original code, unchanged, not run here).
* Windows registry autostart (tested against a fake registry only), Windows mutex single-instance (POSIX fallback tested).
* Launching the generated tkinter games (the sandbox Python has no Tk); their logic was run against a stand-in tkinter.
* Performance on the i3-4150 / HD 4400 was designed for (30 fps cap, timers stop when hidden, microphone only open while F8 is held, no
  polling when idle) but **not measured**.

**Live sites**
* **Memory is stored in plain text on this PC** (`memory.db`, SQLite, not encrypted; secrets are redacted first). Anyone with access to your
  Windows profile can read it - use Memory > Forget everything, or switch it off. The *summary* of old conversations is produced by your AI
  provider (it is sent that older text once); turn "Summarize old conversations" off to avoid that. Follow-up resolution relies on the model
  reading the remembered turns: it is much better than before but not infallible, and only person pronouns (he/she/his/her/they/...)
  are routed specially - "it/that" questions go through the normal path, which now also sees the dialogue.
* **The natural voice is Microsoft's online "Edge read-aloud" service via the unofficial `edge-tts` package**: it needs internet, sends the
  spoken text to Microsoft, and Microsoft could change or block it at any time (MAVI then silently uses the offline voice). I could not
  listen to any voice here - **how it sounds is unverified**; the tests cover the logic (voice choice, consent, fallback, WAV output).
  Offline quality depends on the female Windows voices you have installed (Heera/Zira/Hazel); without one, Windows' default voice is used.
* **The new interface was checked headlessly** (screenshots in `docs/ui_preview_*.png`, automated tests); I have not seen it on a real
  display, with DPI scaling, or with your fonts. Orbit captions and ripples are likewise untested on a real Windows desktop.
* **Own-browser mode (default) trades automation for your real, signed-in browser.** A normal Chrome cannot be remote-controlled (Chrome blocks
  remote debugging on a normal profile, and Google blocks sign-in in automated browsers), so MAVI cannot press Follow/Unfollow/Send, read your
  follow status, or resolve a display name to an account there; those are hand-offs (the page opens, the result says "I did NOT ...").
  Instagram DMs use `ig.me/<user>` and copy your text to the clipboard (paste with Ctrl+V); WhatsApp uses the click-to-chat link with the text
  typed in. The Settings switch restores automation (separate MAVI browser profile, you log in there; Google sign-in will not work in it).
  Tested with fakes only - not against real Instagram/WhatsApp pages or a real Chrome.
* **YouTube now plays in your own Chrome by default.** MAVI finds the video by reading YouTube's public search page over plain HTTP (the
  `ytInitialData` blob), then opens the watch page in your normal, signed-in Chrome. This parser was tested against a fixture shaped like
  that page, **not against live YouTube** (it can change without notice); if it cannot read the results MAVI opens the search page instead
  and says so. Because your own browser is not automated, MAVI cannot confirm playback or click "skip ad" there; media keys still work.
  "Play something" opens your YouTube home (your recommendations) - it cannot read them. Turn the option off to use the automation browser.
* YouTube, Instagram and WhatsApp Web selectors were tested only against local fixture pages that follow the DOM MAVI assumes. Real sites
  change often; expect to adjust selectors. No network was available.
* Instagram has no official API for follow/unfollow/DM on personal accounts, and its terms restrict automation. Use sparingly; account
  restrictions are possible. MAVI will not evade bot checks, 2FA or limits.
* "Latest video" means the newest upload found by YouTube's upload-date sort for that creator/query - MAVI says so and shows the age text
  instead of claiming it is the absolute latest. A pre-roll ad may play first (MAVI reports it and does not skip ads).
* WhatsApp needs a phone number; MAVI can only confirm the message appears in the chat, not delivery/read.

**Product limits**
* The globe now follows your reference picture (`docs/globe_reference.png`): tilted gold streak-bundle ellipses that flip slowly in 3-D,
  a white-gold flare with soft beams, a yellow interior glow and gold dust. It is an *interpretation*, not a pixel copy (the picture is a
  static render; MAVI's globe animates and reacts to audio). Compare with `docs/globe_preview_qt.png` (`python tests/preview_qt.py`).
  Palette/ring/dust parameters are at the top of `mavi/ui/scene.py`. Large globes (main window) are painted at <= 240 px and scaled up
  to keep CPU low, so streaks there are slightly softer than at native resolution (`GlobeWidget.MAX_RENDER`).
* Screenshot redaction depends on OCR; with OCR missing MAVI warns that secrets could not be masked.
* Original Tk-only pieces (old popups) were re-created simply in Qt.
