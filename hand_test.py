import time
from pathlib import Path

import cv2
import mediapipe as mp

model_file = Path(__file__).with_name("hand_landmarker.task")

options = mp.tasks.vision.HandLandmarkerOptions(
    base_options=mp.tasks.BaseOptions(model_asset_path=str(model_file)),
    running_mode=mp.tasks.vision.RunningMode.VIDEO,
    num_hands=1,
)

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    raise RuntimeError("Could not open webcam")

try:
    with mp.tasks.vision.HandLandmarker.create_from_options(options) as tracker:
        start_time = time.monotonic()
        last_timestamp = -1

        while True:
            ok, frame = camera.read()
            if not ok:
                break

            frame = cv2.flip(frame, 1)
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(
                image_format=mp.ImageFormat.SRGB,
                data=rgb_frame,
            )

            timestamp = int((time.monotonic() - start_time) * 1000)
            timestamp = max(timestamp, last_timestamp + 1)
            last_timestamp = timestamp

            result = tracker.detect_for_video(image, timestamp)

            if result.hand_landmarks:
                height, width = frame.shape[:2]

                for point in result.hand_landmarks[0]:
                    x = int(point.x * width)
                    y = int(point.y * height)
                    cv2.circle(frame, (x, y), 5, (0, 255, 0), -1)

                label = "HAND DETECTED"
            else:
                label = "NO HAND"

            cv2.putText(
                frame, label, (20, 40),
                cv2.FONT_HERSHEY_SIMPLEX, 1,
                (0, 255, 0), 2,
            )

            cv2.imshow("Hand test - press Q to quit", frame)

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
finally:
    camera.release()
    cv2.destroyAllWindows()