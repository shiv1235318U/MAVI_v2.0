# Test report

Command: `python run_tests.py`  ->  **132 tests, 0 failures, 0 errors** (about 95 s; most of that is the browser tests). Per file: test_core_logic 23, test_intent 21, test_services 24, test_media 22, test_vision 19, test_browser_fixtures 23.

- Environment: Linux sandbox, Python 3.12.3, **no Windows, no PySide6, no microphone/sound card, no internet**.
- Available there: real Tesseract 5.3.4, real headless Chromium (via Playwright), Xvfb, numpy, Pillow.

## Results by area

| Area | Test file | How it was tested | Result |
|---|---|---|---|
| Recurring TypeError | test_core_logic | The original file is executed and shown to raise `TypeError: A() got multiple values for argument 'name'`; every legacy command sample is parsed and validated against the registry; handler exceptions give a short message + logged traceback | pass |
| Result/tool schema, validation, confirmations, rate limits, plan validation | test_core_logic | unit tests with fake gate; hallucinated tools / bad args rejected | pass |
| Multilingual intent (English/Hindi/Devanagari/Hinglish, typos, slang, follow-ups) | test_intent | all example phrases from the brief + variants | pass |
| Pipeline (slot filling, cancel, no repeat of done actions, stop-on-failure, chat fallback, spoken text strips code) | test_core_logic | headless `MaviCore` with fake UI | pass |
| Project creation / run / debug / overwrite protection / VS Code (missing, launched, window verified, window not found) / templates | test_services | real files in a temp "Desktop"; subprocess runs; fake Tk for game logic | pass (real Tk games NOT run) |
| Path security (traversal, symlink escape, reserved names) | test_services | unit | pass |
| Contacts, duplicates, overwrite/delete confirmation, missing-detail questions | test_services | unit + pipeline | pass |
| SMS (not configured, Twilio mocked, ambiguous recipient) | test_services | mocked HTTP | pass (real Twilio NOT called) |
| OCR with **real Tesseract** (detect, verify, bad saved path, no caching of failure, install message, diagnostics, round-trip, redaction boxes, masked text sent) | test_vision | real binary + rendered images | pass |
| Vision-model selection (image only if model supports it, consent, cloud screenshots off, nothing available -> diagnostic, blank capture, region crop, capability lookups) | test_vision | fakes/mocks | pass |
| Screen capture | manual (Xvfb) | `ImageGrab` under Xvfb captured 1280x1024; blank-screen detector fired on the empty virtual screen | pass (manual check) |
| Audio sync (RMS of real WAV samples -> meter -> globe size monotonic; smoothing; return to idle; no jerk) | test_media | generated WAVs through the same `WavStream` path as the audio callback | pass (real sound card NOT used) |
| TTS queue (ordering, no overlap, barge-in, mute) | test_media | fake synth/player; found+fixed a busy-counter leak | pass |
| Push-to-talk state machine (hold/release, auto-repeat, fallback combo, modifier release, stuck key, max hold) + core F8 flow | test_media | pure logic + fake recorder/transcriber | pass (real keyboard hook NOT run) |
| Browser automation in **real Chromium** against local fake YouTube/Instagram/WhatsApp pages (play creator's newest, verified playback, pause, login required, exact username, candidate confirmation, follow/unfollow/no-op/decline, DM send/decline/unavailable, trusted recipient, WhatsApp send/login/invalid) | test_browser_fixtures | Playwright + route fixtures | pass (live sites NOT reached) |
| Autostart registry value / single instance | test_media | fake registry / POSIX lock | pass |
| GUI modules | /tmp smoke script | import + painting maths with a stub Qt | imports and `paintEvent` ran; **real Qt NOT run** |
| Globe look | tests/preview_qt.py, tests/test_qt_gui.py | the real Qt widget rendered offscreen vs the supplied reference (`docs/globe_reference.png`, `docs/globe_preview_qt.png`); automated checks for warm-gold palette, white-hot core, dark surround, no clipping/box, reduced-size buffer | pass; **visual match is a judgement call - please review the preview** |

## Bugs found by the tests and fixed
stale Instagram login page being trusted; WhatsApp composer not focused before Enter; speech "busy" counter never returning to 0 after an
interruption; TTS availability guard blocking custom synths; "is" losing its demonstrative meaning in "is contact ko save kar do"; save-clause
splitting "…game and save it on my Desktop…" from its project request.

## Not tested (see KNOWN_LIMITATIONS.md)
Real Qt UI, tray, overlay focus behaviour, global hook, microphone, speech recognition, SAPI voices, Windows-only desktop control,
live YouTube/Instagram/WhatsApp, real SMS, performance on the i3-4150.
