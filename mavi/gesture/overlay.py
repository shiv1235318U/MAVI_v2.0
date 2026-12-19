"""Lightweight preview annotations; operates on the worker's small OpenCV frame."""
def draw_overlay(cv2, frame, hands, control, source_size, fps=0.0, track_ms=0.0):
    h, w = frame.shape[:2]
    for side, hand in (hands or {}).items():
        x, y = int(hand.x*w), int(hand.y*h)
        colour = (100, 210, 255) if side == "Left" else (70, 170, 255)
        cv2.circle(frame, (x,y), 8, colour, 2, cv2.LINE_AA)
        cv2.putText(frame, f"{side} {'PINCH' if hand.pinching else 'OPEN'}", (max(4,x-48), max(18,y-14)), cv2.FONT_HERSHEY_SIMPLEX, .42, colour, 1, cv2.LINE_AA)
    label = f"{control.mode.upper()}  R={control.radius:.0f}" if control else "WAITING"
    cv2.putText(frame, label, (8,h-12), cv2.FONT_HERSHEY_SIMPLEX, .48, (255,220,150), 1, cv2.LINE_AA)
    return frame
