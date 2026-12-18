import time
import math
import ctypes
from pathlib import Path
from collections import deque

import cv2
import mediapipe as mp
import pydirectinput as keys


SMOOTHING = 0.65
X_MIN, X_MAX = 0.08, 0.92
Y_MIN, Y_MAX = 0.08, 0.92

FIST_SCORE_LIMIT = 0.45
CLICK_STABLE_FRAMES = 4
FIST_STABLE_FRAMES = 3

GAS_KEY = "j"
BRAKE_KEY = "k"

model_file = Path(__file__).with_name("gesture_recognizer.task")

options = mp.tasks.vision.GestureRecognizerOptions(
    base_options=mp.tasks.BaseOptions(model_asset_path=str(model_file)),
    running_mode=mp.tasks.vision.RunningMode.VIDEO,
    num_hands=2,
)

screen_w = ctypes.windll.user32.GetSystemMetrics(0)
screen_h = ctypes.windll.user32.GetSystemMetrics(1)

camera = cv2.VideoCapture(0)
camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

if not camera.isOpened():
    raise RuntimeError("Could not open webcam")


def finger_alignment(hand, mcp_index, pip_index, tip_index, frame_w, frame_h):
    mcp = hand[mcp_index]
    pip = hand[pip_index]
    tip = hand[tip_index]

    ax = (pip.x - mcp.x) * frame_w
    ay = (pip.y - mcp.y) * frame_h
    bx = (tip.x - pip.x) * frame_w
    by = (tip.y - pip.y) * frame_h

    length_a = math.hypot(ax, ay)
    length_b = math.hypot(bx, by)

    if length_a == 0 or length_b == 0:
        return -1.0

    return (ax * bx + ay * by) / (length_a * length_b)


def map_to_screen(value, low, high, screen_size):
    value = max(low, min(high, value))
    position = (value - low) / (high - low)
    return int(position * (screen_size - 1))


cursor_x = None
cursor_y = None

fist_history = {
    "Left": deque(maxlen=FIST_STABLE_FRAMES),
    "Right": deque(maxlen=FIST_STABLE_FRAMES),
}

left_fist_was_stable = False
left_click_frames = 0
left_click_sent = False

right_click_frames = 0
right_click_sent = False

active_keys = set()

try:
    with mp.tasks.vision.GestureRecognizer.create_from_options(options) as recognizer:
        start_time = time.monotonic()
        last_timestamp = -1

        while True:
            ok, frame = camera.read()
            if not ok:
                break

            # Mirror the webcam preview and cursor movement.
            frame = cv2.flip(frame, 1)
            frame_h, frame_w = frame.shape[:2]

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

            timestamp = int((time.monotonic() - start_time) * 1000)
            timestamp = max(timestamp, last_timestamp + 1)
            last_timestamp = timestamp

            result = recognizer.recognize_for_video(image, timestamp)

            hand_fists = {"Left": False, "Right": False}
            seen_hands = set()
            pointer_candidates = {}

            left_label = "No hand"
            right_label = "No hand"
            action_messages = []

            for i, hand in enumerate(result.hand_landmarks):
                if i >= len(result.handedness) or not result.handedness[i]:
                    continue

                side = result.handedness[i][0].category_name

                # The input frame is mirrored, so swap MediaPipe's side label.
                if side == "Left":
                    side = "Right"
                elif side == "Right":
                    side = "Left"

                if side not in ("Left", "Right"):
                    continue

                seen_hands.add(side)

                gesture_name = ""
                gesture_score = 0.0
                if i < len(result.gestures) and result.gestures[i]:
                    gesture = result.gestures[i][0]
                    gesture_name = gesture.category_name or ""
                    gesture_score = gesture.score or 0.0

                if side == "Left":
                    left_label = gesture_name or "Hand detected"
                else:
                    right_label = gesture_name or "Hand detected"

                # Fists hold the game controls.
                hand_fists[side] = (
                    gesture_name == "Closed_Fist"
                    and gesture_score >= FIST_SCORE_LIMIT
                )

                # Either index finger can move the cursor.
                index_alignment = finger_alignment(
                    hand, 5, 6, 8, frame_w, frame_h
                )
                index_straight = index_alignment > 0.50
                index_folded = index_alignment < 0.25

                middle_alignment = finger_alignment(
                    hand, 9, 10, 12, frame_w, frame_h
                )
                ring_alignment = finger_alignment(
                    hand, 13, 14, 16, frame_w, frame_h
                )
                pinky_alignment = finger_alignment(
                    hand, 17, 18, 20, frame_w, frame_h
                )
                other_fingers_straight = (
                    middle_alignment > 0.45
                    and ring_alignment > 0.45
                    and pinky_alignment > 0.45
                )

                if index_straight:
                    pointer_candidates[side] = (
                        hand[8].x,
                        hand[8].y,
                        hand[8].x,
                        hand[8].y,
                    )

                # Right index bent, other fingers straight: right-click.
                if side == "Right":
                    if index_folded and other_fingers_straight:
                        right_click_frames += 1

                        if (
                            right_click_frames >= CLICK_STABLE_FRAMES
                            and not right_click_sent
                        ):
                            keys.rightClick(_pause=False)
                            right_click_sent = True
                            action_messages.append("Right-click")
                    else:
                        right_click_frames = 0
                        right_click_sent = False

            # Update fist history; missing hands count as open.
            for side in ("Left", "Right"):
                fist_history[side].append(hand_fists[side])

            stable_fist = {
                side: (
                    len(fist_history[side]) == FIST_STABLE_FRAMES
                    and sum(fist_history[side]) >= 2
                )
                for side in ("Left", "Right")
            }

            gas_on = stable_fist["Right"]
            brake_on = stable_fist["Left"]

            # Left fist makes one click when it first becomes stable.
            if brake_on and not left_fist_was_stable:
                keys.leftClick(_pause=False)
                action_messages.append("Left-click")

            left_fist_was_stable = brake_on

            if brake_on:
                action_messages.append("Brake")
            if gas_on:
                action_messages.append("Gas")

            # Prefer the right index for cursor movement. Use the left index
            # if the right index is not pointing.
            pointer = pointer_candidates.get("Right")
            pointer_side = "Right"

            if pointer is None:
                pointer = pointer_candidates.get("Left")
                pointer_side = "Left"

            if pointer is not None:
                tip_x, tip_y, _, _ = pointer

                target_x = map_to_screen(tip_x, X_MIN, X_MAX, screen_w)
                target_y = map_to_screen(tip_y, Y_MIN, Y_MAX, screen_h)

                if cursor_x is None:
                    cursor_x = target_x
                    cursor_y = target_y
                else:
                    cursor_x += SMOOTHING * (target_x - cursor_x)
                    cursor_y += SMOOTHING * (target_y - cursor_y)

                keys.moveTo(int(cursor_x), int(cursor_y), _pause=False)
                action_messages.append(f"{pointer_side} index: cursor")

            # Send key changes only when gas or brake switches on/off.
            wanted_keys = set()
            if gas_on:
                wanted_keys.add(GAS_KEY)
            if brake_on:
                wanted_keys.add(BRAKE_KEY)

            for key in active_keys - wanted_keys:
                keys.keyUp(key)
            for key in wanted_keys - active_keys:
                keys.keyDown(key)

            active_keys = wanted_keys

            if not action_messages:
                action_messages.append("Cursor stays at last position")

            cv2.putText(
                frame, f"Left hand: {left_label}", (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 0), 2
            )
            cv2.putText(
                frame, f"Right hand: {right_label}", (12, 55),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 0), 2
            )
            cv2.putText(
                frame,
                f"Gas J: {'ON' if gas_on else 'OFF'}  Brake K: {'ON' if brake_on else 'OFF'}",
                (12, 82),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 0), 2
            )
            cv2.putText(
                frame, " | ".join(action_messages)[:85], (12, 109),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 2
            )
            cv2.putText(
                frame, "Press Q to quit", (12, 136),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 0), 2
            )

            cv2.imshow("Gesture controls - press Q to quit", frame)

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

finally:
    for key in active_keys:
        keys.keyUp(key)

    camera.release()
    cv2.destroyAllWindows()