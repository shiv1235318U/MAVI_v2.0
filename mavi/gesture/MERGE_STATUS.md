# MAVI orb-first interaction update

- Main application opens full-screen with the animated orb as the only idle visual.
- Recognised user speech and MAVI replies appear as a lower-screen caption; the normal transcript is retained in the embedded conversation panel.
- The expanded panel is part of the main window and contains chat history plus text input. The global F8 hotkey remains application-wide and is not replaced by the panel's text mode.
- Optional two-hand pinch tracking drives the orb radius and opens/closes the embedded panel at separate expand/collapse thresholds.
- The F8 overlay is now a top-centre Dynamic-Island-style capsule with a scale/fade transition, orb, state label and optional caption.
- The webcam is not opened automatically: enable **Orb Pinch Control** from the MAVI tray menu. Camera frames and hand landmarks remain local.

## Validation

All Python modules compile. Automated suite: 238 passed, 104 skipped. The current build environment does not have PySide6, OpenCV, MediaPipe or a physical Windows webcam, so the actual Qt rendering, microphone transcription timing, camera operation and global F8 behavior still need a run on the target Windows PC. Speech captions are shown after the existing speech recognizer completes (when F8 is released); this build does not yet provide word-by-word live streaming transcription while the key is held.
