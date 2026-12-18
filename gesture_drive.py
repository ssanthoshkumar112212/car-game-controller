import time
from collections import deque
from pathlib import Path

import cv2
import mediapipe as mp
import pydirectinput as keys

SEND_KEYS = True
SCORE_LIMIT = 0.40
STABLE_FRAMES = 3

model_file = Path(__file__).with_name("gesture_recognizer.task")

options = mp.tasks.vision.GestureRecognizerOptions(
    base_options=mp.tasks.BaseOptions(model_asset_path=str(model_file)),
    running_mode=mp.tasks.vision.RunningMode.VIDEO,
    num_hands=2,
)

camera = cv2.VideoCapture(0)
if not camera.isOpened():
    raise RuntimeError("Could not open webcam")

sides = ("Left", "Right")
fist_history = {
    side: deque(maxlen=STABLE_FRAMES)
    for side in sides
}
labels = {"Left": "No hand", "Right": "No hand"}

gas_on = False
brake_on = False
active_keys = set()

try:
    with mp.tasks.vision.GestureRecognizer.create_from_options(options) as recognizer:
        start_time = time.monotonic()
        last_timestamp = -1

        while True:
            ok, frame = camera.read()
            if not ok:
                break

            # Keep the image unmirrored so left/right match your hands.
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

            timestamp = int((time.monotonic() - start_time) * 1000)
            timestamp = max(timestamp, last_timestamp + 1)
            last_timestamp = timestamp

            result = recognizer.recognize_for_video(image, timestamp)

            closed_now = {"Left": False, "Right": False}
            labels = {"Left": "No hand", "Right": "No hand"}

            for i, hand_gestures in enumerate(result.gestures):
                if i >= len(result.handedness) or not result.handedness[i]:
                    continue
                if not hand_gestures:
                    continue

                side = result.handedness[i][0].category_name
                if side not in sides:
                    continue

                gesture = hand_gestures[0]
                name = gesture.category_name or "Unknown"
                score = gesture.score or 0.0
                labels[side] = f"{name} {score:.2f}"

                if name == "Closed_Fist" and score >= SCORE_LIMIT:
                    closed_now[side] = True

            # A closed right fist holds gas; a closed left fist holds brake.
            for side in sides:
                fist_history[side].append(closed_now[side])
                fist_is_held = (
    len(fist_history[side]) == STABLE_FRAMES
    and sum(fist_history[side]) >= 2
)

                if side == "Right":
                    gas_on = fist_is_held
                else:
                    brake_on = fist_is_held

            wanted_keys = set()
            if SEND_KEYS:
                if gas_on:
                    wanted_keys.add("j")
                if brake_on:
                    wanted_keys.add("k")

            for key in active_keys - wanted_keys:
                keys.keyUp(key)
            for key in wanted_keys - active_keys:
                keys.keyDown(key)
            active_keys = wanted_keys

            cv2.putText(
                frame,
                f"Left: {labels['Left']} | Brake: {'ON' if brake_on else 'OFF'}",
                (15, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2,
            )
            cv2.putText(
                frame,
                f"Right: {labels['Right']} | Gas: {'ON' if gas_on else 'OFF'}",
                (15, 70),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2,
            )
            cv2.putText(
                frame,
                "Closed fist = hold; open hand or no hand = release",
                (15, 105),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 255, 0),
                2,
            )

            cv2.imshow("Gesture Racer - press Q to quit", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
finally:
    for key in active_keys:
        keys.keyUp(key)
    camera.release()
    cv2.destroyAllWindows()