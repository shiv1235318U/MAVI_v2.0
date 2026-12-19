# Orb-first MAVI UI

## Idle and talk surface

MAVI opens full-screen. The animated energy orb is the only idle visual; the lower caption is hidden until a recognised utterance or response is available. Holding the configured global F8 key starts recording; releasing it submits the captured audio through the existing speech recogniser.

## Expanded conversation surface

Enable **Orb Pinch Control** from the system tray. The webcam remains off until this explicit action. Pinch thumb and index finger on both hands, then move the hands apart to enlarge the orb. At the expansion threshold, the conversation layer appears inside the orb. It contains chat history and a text input. Pinching smaller collapses the panel. F8 remains a global hotkey and is not bound to the text input.

## F8 Dynamic Island

The top-centre F8 indicator starts as a small capsule, unfolds into a rounded island with the animated orb and current state, displays the recognised phrase/reply when available, then folds and fades away after the turn.

## Speech caption timing

The current speech-recognition pipeline transcribes the complete recording after F8 is released. Therefore the lower caption shows the recognised words after transcription completes; this implementation does not yet show word-by-word interim transcription while the microphone is recording.

## Privacy and performance

Hand tracking is opt-in and camera frames are processed locally. The gesture worker runs off the UI thread and does not open a separate gesture window in orb-first mode. The application still needs target-PC verification with PySide6, OpenCV, MediaPipe, microphone hardware and a Windows F8 hook.
