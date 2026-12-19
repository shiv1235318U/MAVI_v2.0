# MAVI 2.0 - F8 push-to-talk, floating orbit and main interface: audit

Source of truth: the supplied `MAVI_2_0.zip`. Nothing was rewritten; 8 source files received targeted fixes, the globe was restyled to your reference picture, and 3 test files were added.
Everything below is labelled **VERIFIED** (executed here, on Linux, real PySide6 6.12 on Qt's *offscreen* platform, fake microphone/sound
card), **FIXED-UNVERIFIED-ON-WINDOWS**, or **NOT TESTED**. No Windows machine was available.

---------------------------------------------------------------------------------------------------------------------------------

## 1. How F8 works (as built)

```
 keyboard  --WH_KEYBOARD_LL-->  WindowsHotkeys (thread "mavi-hotkey")                      voice/hotkey.py
                                   proc(): real key-down AND key-up, ignores injected keys, never blocks
                                   PushToTalkMachine.on_key()  -> "start" | "stop" | None   (locked, auto-repeat ignored)
                                   watchdog thread (only while a key is held): polls GetAsyncKeyState every 60 ms, after 0.25 s grace
                                   -> missed key-up (UAC, lock screen) or 30 s max hold => "stop"
                                        |  on_start / on_stop  (just queue work)
                                        v
 MaviQtApp._ptt_down / _ptt_up  ->  ThreadPoolExecutor(1) "mavi-ptt"  (start/stop strictly ordered)   qt_app.py
                                        v
 MaviCore.begin_recording()  (Qt-free)                                                             core.py
     _recording=True -> ui.set_state("listening") -> tts.stop() (barge-in) -> MicRecorder.start()  (mic opens, mic_meter fed)
 MaviCore.end_recording()    (runs exactly once: guarded by _rec_lock)
     MicRecorder.stop() (mic released) -> busy+1 -> ui.set_state("thinking") -> worker pool:
     Transcriber.transcribe() (Google or faster-whisper, 15 s network timeout) -> handle() -> present() -> TTSEngine.say()
     -> ui.set_state("speaking") while the WAV plays (tts_meter fed by the real blocks) -> idle
```

* **Hold to talk, release to submit.** Only the documented fallback (`RegisterHotKey`, used when the hook cannot be installed) toggles.
* Fallback combo `Ctrl+Alt+Space` works in hold mode too (key-up of space *or* a required modifier ends it).
* Keys are configurable (Settings > Hotkeys; applies after restart - existing behaviour, unchanged). Invalid keys are now rejected.
* Never polls when idle: the watchdog thread exists only between key-down and key-up.

## 2. The floating orbit

* `OrbitOverlay` (`ui/overlay.py`): one instance created in `MaviQtApp.__init__`, reused forever. Flags `Frameless | StaysOnTop | Tool |
  DoesNotAcceptFocus | NoDropShadow`, attributes `Translucent | ShowWithoutActivating | TransparentForMouse`, `NoFocus`; on Windows
  `WS_EX_NOACTIVATE | TOOLWINDOW | TRANSPARENT | LAYERED` are added after `show()`.
* 132 px globe + label beneath; placed at `availableGeometry` of the primary screen, horizontally centred, 10 px from the top.
* Created hidden, opacity 0. `show_state(state)` cancels any pending hide, sets the globe state/label, shows it, fades in (220 ms).
  `schedule_hide(800)` -> `fade_out()` -> `hide()`; hiding stops the `GlobeWidget` timer (no CPU while hidden).
* Which events show it: a **push-to-talk session starts when the GUI receives `listening`** (and `Settings > overlay` is on); it follows
  `thinking` and `speaking`; on `idle` it fades out after 800 ms. Typed commands do not show it (unchanged).
* Audio reactivity: `GlobeWidget._tick` reads `level_source()` = `mic_meter.level()` while recording else `tts_meter.level()`. The mic meter
  is fed by the `sounddevice` input callback; the TTS meter by the RMS of each block sent to the sound card. `LevelSmoother` (fast attack,
  slower release) smooths it; `GlobeScene` uses it for size/glow/sparks. Random numbers only place decorative particles.

## 3. Main window walkthrough (`ui/main_window.py`)

| Element | Behaviour |
|---|---|
| Globe | same `GlobeWidget`/`GlobeScene` as the orbit; follows the state |
| Mic dot | dim, red only in `listening` |
| State label | `IDLE / LISTENING / THINKING / SPEAKING` |
| Status | `Ready - hold F8 to talk`, `Listening...`, `Transcribing...`/`Processing request...`, `Speaking...` (now derived from the state) |
| Response panel | hidden until needed; shows the latest request and the answer; Markdown and code blocks rendered |
| Type / Ctrl+K | shows/hides the input; Enter submits (`sig_text` -> `core.submit`) |
| Settings | opens `SettingsDialog` (voice, hotkeys, AI, screen, safety) |
| Hide / close (X) | hides to the tray; hotkey, orbit and all background work keep running |
| Exit / tray Exit | `QApplication.quit()` -> `aboutToQuit` -> `MaviQtApp.cleanup()` |

Default 520x680, minimum 460x560. Tray menu: Show, Hide, Voice On, Settings, Exit.

## 4. Bugs found, root causes, fixes

| # | Bug | Root cause | Evidence | Fix | Regression test |
|---|---|---|---|---|---|
| B1 | **F8 while MAVI is speaking: the orbit vanishes** (window says LISTENING, orbit fades out 0.8 s later) | The interrupted speech reports "finished" -> `_tts_speaking(False)` judged "idle" from `recorder.recording` (only true *after* the mic opens) -> `_on_state("idle")` ended the overlay session; the following `listening` no longer showed the orbit. The session was also a flag written from the hook thread. | Real-Qt probe: GUI saw `['idle','listening']`, orbit hidden while holding F8 (mic open delay 0.15 s). VERIFIED, reproduced and fixed. | `MaviCore.idle` = single truth (not recording, nothing busy, TTS silent); `_tts_speaking` uses it; `_on_state` drops an `idle` that is stale; a session starts from the `listening` state. | `FullAppF8Flow.test_f8_interrupts_speech_{fast,slow}_microphone`, `test_stale_idle_event_is_ignored_while_recording` |
| B2 | New F8 press while the *previous* request is still running: UI/orbit go IDLE with the microphone open | `_finish()` only looked at TTS; transcription was not counted as work | states `[..,'listening','idle']` with `recording=True`. VERIFIED. | `_finish` uses `idle`; transcription now holds the busy count from `end_recording` until the request ends | `CoreStateConsistency.test_new_press_while_previous_request_finishes_keeps_listening`, `test_transcription_counts_as_work_in_flight` |
| B3 | A mistyped hotkey saved in Settings **stops MAVI from starting** | `PushToTalkMachine.__init__` raises `ValueError`; `_start_hotkeys` did not catch it; Settings did not validate | `WindowsHotkeys(['f88',..])` raises. VERIFIED. | `resolve_combos()` falls back to `f8` / `ctrl+alt+space` and tells the user; Settings refuses to save invalid keys | `HotkeyConfig.*` |
| B4 | One key-release could fire `on_stop` twice; a stale watchdog could stop a *newer* press | `PushToTalkMachine` state changed from two threads (hook + watchdog) without a lock | interleaving test emitted two stops. VERIFIED. | lock + per-press `serial`; the OS key poll happens outside the lock and is re-validated | `HotkeyThreadSafety.*`, `WatchdogTiming.test_old_watchdog_exits_...` |
| B5 | Watchdog polled `GetAsyncKeyState` the instant the key-down arrived. Inside/just after a low-level hook the key still reads "up", so recording could be cancelled immediately (and auto-repeat would restart it) | known low-level-hook behaviour (key state updates after the hook returns) | **Not reproduced - needs Windows.** | first poll after a 0.25 s grace period | `WatchdogTiming.test_no_instant_poll_right_after_key_down` (logic only) |
| B6 | Toggle fallback: no protection against forgetting to stop (`LISTENING` stuck after 30 s) and the toggle flag desynced after a mic error (two presses to restart) | no watchdog in toggle mode; flag never re-synced | logic read + unit tests | auto-stop after max hold; re-sync from `core.recording` | `ToggleFallback.*` |
| B7 | Orbit appeared only after the microphone device had opened (brief says "immediately, at the same time") | `listening` was emitted after `recorder.start()` | code order; VERIFIED by test | `listening` is emitted before the (slow) mic open; failure still reverts to idle | `test_listening_is_announced_before_the_microphone_finishes_opening` |
| B8 | A non-`MaviError` exception from `recorder.start()` left `_recording=True`: F8 dead until restart | only `MaviError` was caught | VERIFIED | catch everything, clear the flag, show a friendly error | `test_unexpected_microphone_exception_does_not_brick_f8` |
| B9 | Google recognition had no network timeout -> `THINKING` forever on a stalled connection | `Recognizer.operation_timeout` defaults to `None` | VERIFIED (value) | 15 s timeout; timeouts become the friendly "unreachable" message | `SttRobustness.*` |
| B10 | Status text did not follow the state: stale `Ready` while speaking, no `Speaking...`, `F8` hard-coded | only `Ready`/`Listening...`/`Transcribing...` existed | VERIFIED | status derived from the state (shows the configured key); specific activity texts still override | `MainWindowTests.test_state_label_status_and_mic_indicator_follow_the_state` |
| B11 | The response panel dropped the user's request when the answer arrived (brief: show both) | `show_message` replaced the text | VERIFIED | latest request kept above the answer | `test_response_panel_shows_request_and_answer_...` |
| B12 | A late answer to the previous request was spoken over the user's new recording | `speak()` did not look at the recording state | VERIFIED | `speak()` is skipped while recording (text still shown) | `test_no_speech_while_the_user_is_recording` |
| B13 | At peak speech the outer ring was cut off by the 132 px overlay edge | `R = 0.86 * half * scale` reaches 68 px > 66 px | measured edge alpha 255. VERIFIED. | radius capped 4 px inside the widget | `OrbitOverlayTests.test_globe_is_not_clipped_...` |
| B14 | Errors (e.g. microphone cannot open) were invisible when the main window is hidden | `show_message` only updates the hidden window | logic | tray balloon for errors while hidden | **NOT TESTED** (offscreen has no tray) |
| B15 | Exit left the PTT pool and IPC server to the interpreter | not released in `cleanup()` | read | `cleanup()` shuts the pool, closes IPC, hides the orbit | `FullAppF8Flow.test_z_exit_...` |

## 5. Files changed

`mavi/voice/hotkey.py`, `mavi/core.py`, `mavi/qt_app.py`, `mavi/ui/main_window.py`, `mavi/ui/settings_dialog.py`, `mavi/ui/globe_widget.py`,
`mavi/voice/stt.py`, `mavi/ui/scene.py` (globe geometry); new `tests/test_f8_audit.py` (31 tests, pure Python), `tests/test_qt_gui.py` (43 tests, real Qt, skipped without PySide6), `tests/test_youtube_own_browser.py` (19 tests), `tests/test_own_browser_social.py` (16 tests), `tests/preview_qt.py` and `tools/export_globe.py`.

**Behaviour changes you should know about** (all deliberate): the orbit/"LISTENING" appears a moment *before* the microphone has finished
opening; MAVI no longer starts speaking while you are holding F8; invalid hotkeys fall back to the defaults instead of crashing; the status
line text is derived from the state.

## 6. Verification summary

* Original project: `python run_tests.py` -> 132 tests OK. After the changes: **338 tests OK** (132 original + 206 new), repeated runs of the new
  tests stable. Each new fix was also checked by *re-introducing the bug* in a scratch copy and confirming a test fails (12 mutations; one
  weak test was found and strengthened).
* **VERIFIED (real Qt, offscreen, fake mic/audio, real `MaviCore`/`TTSEngine`/bridge/overlay/window):** state sequence
  listening -> thinking -> speaking -> idle with the main window hidden; orbit flags/attributes, size 132, top-centre position, labels;
  orbit and window stay in sync; orbit follows the (fake) mic level and TTS level through the real meters; hide-delay cancel without a second
  window; animation timer stops when hidden; barge-in (fast and slow mic); stale idle ignored; repeated key-down/up callbacks -> one
  recording, one stop, one transcription; mic failure / recognition failure / empty recording recover; cross-thread signals run on the GUI
  thread; event loop stays responsive during slow recognition; main-window size, Ctrl+K, Enter, close-to-hide, Hide button; clean exit
  through `main()` (exit code 0, no non-daemon threads left, 0.0 % CPU while hidden).
* **NOT TESTED (needs Windows):** the real `WH_KEYBOARD_LL` hook (key-down/up delivery, swallowing, being foreground-independent), the
  `RegisterHotKey` fallback, the watchdog against a real keyboard (UAC / lock screen), B5's assumption, real focus/click-through/
  always-on-top/translucency of the overlay (`WS_EX_*`), real `sounddevice` latency and levels, SAPI voices, Google/Whisper recognition,
  tray icon and balloon, DPI/multi-monitor placement, whether *minimising* (as opposed to hiding) stops the globe timer, performance on the
  target PC.

## 7. Observed but deliberately not changed

* `TTSEngine._play_loop` clears the stop flag after checking the generation without a lock: a barge-in landing in that microsecond window
  would let one sentence finish. Never observed; left alone.
* Hotkey changes need a restart (already stated in the dialog).
* If no system tray exists the window is still hidden on close (the log message says "minimised").
* Sparks intentionally fly past the ring and are clipped by the overlay edge as they fade.

## 8. Running and testing on Windows

```
cd MAVI
pip install -r requirements.txt
python run_tests.py                 # expect: Ran 338 tests ... OK  (Qt tests run headless/offscreen)
python mavi_app.py                  # add --background to start hidden in the tray
```

Manual checklist (the unverified items above):
1. Press **Hide**. Open Notepad and keep typing. Hold **F8**: orbit appears top-centre showing LISTENING; Notepad keeps focus and your
   typing continues; clicks pass through the orbit. Speak, release: THINKING, SPEAKING, then it fades out.
2. While MAVI is speaking, hold F8 again: speech stops immediately and the orbit stays on LISTENING.
3. Tap F8 quickly: "too short" message, orbit disappears. Hold F8 for 35 s: recording ends by itself at 30 s.
4. Hold F8 and press **Win+L** (or trigger a UAC prompt), unlock: the microphone must not stay on.
5. Unplug the microphone: error shown (balloon if hidden); plug it in: F8 works again without restarting.
6. Settings > Hotkeys: type `f88`: rejected. Use `ctrl+alt+space` after a restart: hold-to-talk works.
7. Force the fallback: temporarily change `WH_KEYBOARD_LL = 13` to `99` in `hotkey.py`; F8 becomes press-to-start/press-again-to-stop.
8. Tray > Exit: the Python process disappears from Task Manager, the microphone indicator goes away. Idle with the window hidden: ~0 % CPU.

## 9. Orbit / globe look (your reference picture)

`docs/globe_reference.png` (your picture) was used as the visual target; `docs/globe_preview_qt.png` is the real widget rendered offscreen
(`python tests/preview_qt.py`): main-window globe idle / listening / speaking, then the 132 px orbit in all four states.

| Reference feature | In MAVI now |
|---|---|
| black background, warm yellow-gold light | transparent/near-black, palette white-gold `(255,250,228)`, gold `(255,214,112)`, amber only at the fringes |
| ~9 large tilted elliptical orbits, thin streak bundles | 9 tilted ellipses x 3 thin strands, slow flip about the long axis (3-D feel), soft glow under each main strand |
| streaks brighten and fade along their length | three nested arcs taper a travelling white-gold highlight on every ring (more active when listening/thinking/speaking) |
| blazing flare with soft radial beams, yellow interior | small white-gold core inside a large bloom, 40 long beams (every 4th a wide soft ray), yellow glow filling the sphere |
| dense gold dust, a few soft bokeh dots, also outside the rings | 280 dust specks (white / gold / amber, twinkling, drifting) + 110 riding the rings + comet trails, 3.5 % soft bokeh |

Not a pixel copy: the picture is a static render, MAVI's globe animates and reacts to the microphone/TTS level. Audio reactivity, states and
timings were not touched. **VERIFIED:** warm-gold palette, white-hot core and dark surround (automated, both sizes); glow fades to 0 before the
widget edge in all four states (no box); peak-volume ring not clipped; painted at full native resolution (see section 10).
**NOT TESTED:** how it looks on a real Windows desktop (translucent window compositing, DPI scaling) - please check the overlay on your screen.

CPU, measured per frame on this Linux sandbox (software raster, same Qt code path): 132 px orbit ~4.5 ms before vs ~6 ms now; the
main-window globe at full native resolution ~25 ms (the "auto" mode lowers resolution only if that exceeds ~70 % of the frame budget).
Windows/target-PC performance is untested.

## 10. Follow-up: YouTube in a guest browser, and a pixelated orbit

**"Play a song on YouTube" opened a guest browser where I could not sign in.** Cause: `youtube_play` always drove MAVI's *automation* browser
(Playwright, separate profile `browser_profile`, launched with `--no-sandbox`). (1) Google does not allow sign-in in automated browsers; MAVI
deliberately does not hide its automation, so that cannot be "fixed" there. (2) Playwright adds `--no-sandbox` unless told otherwise, which
produced the warning bar in your screenshot (VERIFIED with the real Playwright: flag present with the default, absent with
`chromium_sandbox=True`). Fix: new setting **Safety & services > "Play YouTube in my own Chrome"** (default ON). MAVI reads YouTube's public
search page over HTTP, picks the video (creator / latest / "another" logic unchanged) and opens it in your normal Chrome, where you are already
signed in; optional "Chrome profile folder" for several profiles. If the results cannot be read it opens the search page and says so. With the
setting off, the automation browser is used as before (now without the warning bar). Consequences: MAVI cannot confirm playback or skip ads in
your own browser (it says "should start by itself"); "play something" opens your YouTube home.
**NOT TESTED:** the HTTP parser against live YouTube (no internet here; fixture only) and real Chrome profile switching on Windows.

**Pixelated orbit.** Cause (mine): the earlier CPU optimisation painted the main-window globe at <= 240 *logical* px and stretched it - 3-4x on a
150-200 % or 4K display. Fix: the globe is painted at the screen's native *device* resolution. Settings > General > **Globe sharpness**:
`auto` (default; dynamic resolution - lowered only when painting exceeds ~70 % of the frame budget, never below 50 %, raised again with
headroom), `ultra` (never lowered), `performance` (fixed low-res). **Floating orbit size** 96-480 px (default 132). Details that were fixed
pixel sizes (dust, bokeh, sparks, soft rays) are now proportional, so the look is identical at any size. `tools/export_globe.py` writes
transparent PNGs at any size: `mavi_orbit_4096.png` (4096 x 4096) and `mavi_orbit_8192.png` are included; a 1:1 crop of the 4096 image is
razor-sharp. VERIFIED: a 2x display gets measurably more detail than a stretched 1x render (test), defaults never upscale, the adapter steps
down/up/never below the floor, "ultra" is never reduced. **NOT TESTED:** how it looks and performs on your real 4K display.

## 11. Follow-up: nothing may run in MAVI's Chromium

New master switch **Settings > Safety & services > "Use my own browser for EVERYTHING"** (`own_browser_only`, default ON). With it on, MAVI never
starts its automation browser (a test makes any use of the worker fail). Instagram and WhatsApp Web open in the user's own Chrome.
Because a normal Chrome cannot be driven (and Google blocks sign-in in automated ones), actions that need clicking are **hand-offs**, reported
as *not done* (`ok=False`, "I did NOT ..."): follow, unfollow, follow status, sending an Instagram DM (chat opened via `ig.me/<user>`, text
copied to the clipboard) and sending a WhatsApp message (click-to-chat link with the text typed in). Opens (home, profile by exact username,
inbox, WhatsApp Web) work fully; a *name* opens a site-restricted Google search. **NOT TESTED** against real Instagram/WhatsApp or Chrome.

## 12. Follow-up: memory, a woman's voice, interface upgrade

**Diagnosis (corrected).** I first suspected the LLM planner (it is called without history). Tracing your exact sentences showed
"how old is he" / "what is his age" never reach the planner (engine, legacy router and the planner gate all pass on them): they go straight to
the chat model. The real cause: the dialogue lived **only in RAM** (gone after every restart) and **only for chat-path turns** (anything
answered by a tool left no trace), so the model sometimes had no idea who "he" was and asked. The planner point is still a real hole for
follow-ups that contain an app/platform word ("what is his instagram"), now closed too.

**Memory** (`mavi/memory.py`, SQLite + FTS5, local): every exchange stored after MAVI goes idle (a DB write never delays the UI); secrets redacted;
retention 365 days; recent turns + rolling summary + relevant older exchanges + recently mentioned people go to the model; planner receives the
dialogue; person-pronoun questions skip the planner; "forget our conversation" (confirmed) and a Memory window (search / export / switch off / forget).
VERIFIED with the real core + AIClient (only the network call faked): the PM-of-India scenario, across a simulated restart, memory off, failed
requests not stored, cancelled requests not stored, FTS and LIKE search, retention, forget, corrupt location. **NOT TESTED:** answer quality with a real model.

**Voice** (`mavi/voice/tts.py`): previously `voice_id=""` = Windows' default voice. Now: female voice picking (Heera > Zira > Hazel; male and
wrong-language voices never chosen), optional natural online voice (`edge-tts` + `miniaudio`; default Neerja, Hindi text -> Swara) used only with the
user's consent (asked once) or explicit choice, 90 s back-off after a failure, speech text cleaned for talking (symbols, brackets, dashes), calmer default
rate, persona prompt rewritten for natural conversational answers (an AI that says so if asked). VERIFIED: logic, consent, fallbacks, WAV
output (fakes shaped like the real APIs; the real libraries fail fast and cleanly without a network). **NOT TESTED: how any voice sounds.**
(Your sentence about the voice being "recognised as an AI voice" was ambiguous; I read it as wanting a natural, human-sounding voice. She never
claims to be human.)

**Interface** (`docs/ui_preview_main.png`, `docs/ui_preview_orbit.png`, `python tests/preview_ui.py`): scrollable bubbles with Markdown/code boxes/Copy/
timestamps (a real bug found by a test: new messages used to yank you to the bottom while reading old ones - fixed), remembered conversation shown above
the first new message, quick-action chips, state chip header, Memory + New chat + Send controls, globe blends into the window; orbit: captions
(what she heard, then what she says) and voice ripples driven by the real output level; Settings: voice engine / voice / Test voice, memory,
captions. VERIFIED headlessly with 60+ tests. **NOT TESTED** on a real display.

