import unittest
from mavi.gesture.geometry import CircleController, HandPose, MAX_RADIUS, MIN_RADIUS, resolve_hands

class GestureGeometryTests(unittest.TestCase):
    def hands(self, distance=0.5):
        return {"Left": HandPose("Left", 0.5-distance/2, 0.5, 0.1, pinching=True),
                "Right": HandPose("Right", 0.5+distance/2, 0.5, 0.1, pinching=True)}
    def test_two_hand_pinch_establishes_baseline_then_resizes(self):
        c = CircleController()
        self.assertEqual(c.update(self.hands(), 1.0).mode, "confirming")
        c.update(self.hands(), 1.1)
        state = c.update(self.hands(0.8), 1.2)
        self.assertEqual(state.mode, "resizing")
        self.assertGreater(state.radius, 82)
    def test_radius_is_clamped(self):
        c = CircleController(); c.update(self.hands(), 1.0)
        for i in range(1, 80): state = c.update(self.hands(5.0), 1+i*.03)
        self.assertLessEqual(state.radius, MAX_RADIUS)
        self.assertGreaterEqual(state.radius, MIN_RADIUS)
    def test_missing_hand_reports_prompt(self):
        state = CircleController().update({}, 1.0)
        self.assertEqual(state.mode, "lost")
        self.assertIn("both hands", state.message.lower())
    def test_resolve_normalized_landmarks(self):
        points = [{"x": .5, "y": .5} for _ in range(21)]
        points[0] = {"x": .5, "y": .8}; points[9] = {"x": .5, "y": .6}
        points[4] = {"x": .48, "y": .4}; points[8] = {"x": .52, "y": .4}
        result = resolve_hands([{"landmarks": points, "label": "Left", "score": .9}], 640, 480)
        self.assertIn("Left", result)
        self.assertTrue(result["Left"].pinching)

    def test_calibration_survives_brief_pinch_landmark_dropout(self):
        c = CircleController()
        c.update(self.hands(0.5), 1.0)
        c.update(self.hands(0.5), 1.1)
        # One frame where one hand loses the pinch should not erase calibration.
        open_hands = self.hands(0.5)
        open_hands["Left"].pinching = False
        self.assertEqual(c.update(open_hands, 1.2).mode, "ready")
        state = c.update(self.hands(0.7), 1.3)
        self.assertEqual(state.mode, "resizing")
        self.assertGreater(state.radius, 82)

    def test_duplicate_handedness_still_returns_two_hands(self):
        def points(x):
            lm = [{"x": x, "y": .5} for _ in range(21)]
            lm[0] = {"x": x, "y": .8}; lm[9] = {"x": x, "y": .6}
            lm[4] = {"x": x-.01, "y": .4}; lm[8] = {"x": x+.01, "y": .4}
            return lm
        result = resolve_hands([{"landmarks": points(.25), "label": "Right"},
                                {"landmarks": points(.75), "label": "Right"}], 640, 480, True)
        self.assertEqual(set(result), {"Left", "Right"})

if __name__ == "__main__": unittest.main()
