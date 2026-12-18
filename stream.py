import sys
import time
import math
import ctypes
from pathlib import Path
from collections import deque

import cv2
import mediapipe as mp
import pydirectinput as keys

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


# If the preview identifies your hands backwards, change this to False.
SWAP_HANDS = True

SMOOTHING = 0.65
X_MIN, X_MAX = 0.08, 0.92
Y_MIN, Y_MAX = 0.08, 0.92

FIST_SCORE_LIMIT = 0.45
FIST_STABLE_FRAMES = 3
CLICK_STABLE_FRAMES = 4

GAS_KEY = "j"
BRAKE_KEY = "k"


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


class GestureWorker(QThread):
    frame_ready = Signal(QImage)
    status_ready = Signal(dict)
    error_ready = Signal(str)

    def __init__(self):
        super().__init__()
        self.keep_running = True

    def stop(self):
        self.keep_running = False

    def run(self):
        model_file = Path(__file__).with_name("gesture_recognizer.task")
        camera = cv2.VideoCapture(0)
        active_keys = set()

        try:
            if not model_file.exists():
                raise FileNotFoundError(
                    f"Model file not found:\n{model_file}\n\n"
                    "Put gesture_recognizer.task beside this Python file."
                )

            if not camera.isOpened():
                raise RuntimeError("Could not open the webcam.")

            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            options = mp.tasks.vision.GestureRecognizerOptions(
                base_options=mp.tasks.BaseOptions(
                    model_asset_path=str(model_file)
                ),
                running_mode=mp.tasks.vision.RunningMode.VIDEO,
                num_hands=2,
            )

            screen_w = ctypes.windll.user32.GetSystemMetrics(0)
            screen_h = ctypes.windll.user32.GetSystemMetrics(1)

            cursor_x = None
            cursor_y = None

            fist_history = {
                "Left": deque(maxlen=FIST_STABLE_FRAMES),
                "Right": deque(maxlen=FIST_STABLE_FRAMES),
            }

            left_fist_was_stable = False
            right_click_frames = 0
            right_click_sent = False

            start_time = time.monotonic()
            last_timestamp = -1
            fps_start = time.monotonic()
            fps_frames = 0
            fps = 0.0

            with mp.tasks.vision.GestureRecognizer.create_from_options(
                options
            ) as recognizer:
                while self.keep_running:
                    ok, frame = camera.read()
                    if not ok:
                        break

                    # Mirror the preview and cursor movement.
                    frame = cv2.flip(frame, 1)
                    frame_h, frame_w = frame.shape[:2]

                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    image = mp.Image(
                        image_format=mp.ImageFormat.SRGB,
                        data=rgb,
                    )

                    timestamp = int(
                        (time.monotonic() - start_time) * 1000
                    )
                    timestamp = max(timestamp, last_timestamp + 1)
                    last_timestamp = timestamp

                    result = recognizer.recognize_for_video(image, timestamp)

                    hand_fists = {"Left": False, "Right": False}
                    pointer_candidates = {}
                    seen_hands = set()

                    left_label = "No hand"
                    right_label = "No hand"
                    click_message = ""

                    for i, hand in enumerate(result.hand_landmarks):
                        if (
                            i >= len(result.handedness)
                            or not result.handedness[i]
                        ):
                            continue

                        side = result.handedness[i][0].category_name

                        if SWAP_HANDS:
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

                        hand_fists[side] = (
                            gesture_name == "Closed_Fist"
                            and gesture_score >= FIST_SCORE_LIMIT
                        )

                        index_alignment = finger_alignment(
                            hand, 5, 6, 8, frame_w, frame_h
                        )
                        index_straight = index_alignment > 0.50

                        if index_straight:
                            pointer_candidates[side] = (
                                hand[8].x,
                                hand[8].y,
                            )

                        if side == "Right":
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
                            index_folded = index_alignment < 0.25

                            if index_folded and other_fingers_straight:
                                right_click_frames += 1

                                if (
                                    right_click_frames
                                    >= CLICK_STABLE_FRAMES
                                    and not right_click_sent
                                ):
                                    keys.rightClick(_pause=False)
                                    right_click_sent = True
                                    click_message = "Right-click"
                            else:
                                right_click_frames = 0
                                right_click_sent = False

                    # Missing hands count as open, so game keys release.
                    for side in ("Left", "Right"):
                        fist_history[side].append(hand_fists[side])

                    stable_fist = {
                        side: (
                            len(fist_history[side])
                            == FIST_STABLE_FRAMES
                            and sum(fist_history[side]) >= 2
                        )
                        for side in ("Left", "Right")
                    }

                    gas_on = stable_fist["Right"]
                    brake_on = stable_fist["Left"]

                    # Left fist clicks once when it first becomes stable.
                    if brake_on and not left_fist_was_stable:
                        keys.leftClick(_pause=False)
                        click_message = "Left-click"

                    left_fist_was_stable = brake_on

                    # Prefer the right index for cursor movement. If it is
                    # not pointing, use the left index instead.
                    pointer = pointer_candidates.get("Right")
                    pointer_side = "Right"

                    if pointer is None:
                        pointer = pointer_candidates.get("Left")
                        pointer_side = "Left"

                    if pointer is not None:
                        tip_x, tip_y = pointer
                        target_x = map_to_screen(
                            tip_x, X_MIN, X_MAX, screen_w
                        )
                        target_y = map_to_screen(
                            tip_y, Y_MIN, Y_MAX, screen_h
                        )

                        if cursor_x is None:
                            cursor_x = target_x
                            cursor_y = target_y
                        else:
                            cursor_x += SMOOTHING * (target_x - cursor_x)
                            cursor_y += SMOOTHING * (target_y - cursor_y)

                        keys.moveTo(
                            int(cursor_x),
                            int(cursor_y),
                            _pause=False,
                        )
                        pointer_status = f"{pointer_side} index moving cursor"
                    else:
                        # No move command: the cursor stays at its last place.
                        pointer_status = "Cursor held at last position"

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

                    fps_frames += 1
                    elapsed = time.monotonic() - fps_start
                    if elapsed >= 1.0:
                        fps = fps_frames / elapsed
                        fps_frames = 0
                        fps_start = time.monotonic()

                    cv2.rectangle(
                        frame,
                        (int(X_MIN * frame_w), int(Y_MIN * frame_h)),
                        (int(X_MAX * frame_w), int(Y_MAX * frame_h)),
                        (255, 180, 0),
                        2,
                    )

                    preview = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    height, width = preview.shape[:2]
                    qimage = QImage(
                        preview.data,
                        width,
                        height,
                        preview.strides[0],
                        QImage.Format.Format_RGB888,
                    ).copy()

                    self.frame_ready.emit(qimage)
                    self.status_ready.emit({
                        "left": left_label,
                        "right": right_label,
                        "gas": gas_on,
                        "brake": brake_on,
                        "pointer": pointer_status,
                        "click": click_message or "None",
                        "fps": fps,
                    })

        except Exception as exc:
            self.error_ready.emit(str(exc))

        finally:
            for key in active_keys:
                keys.keyUp(key)

            camera.release()


class ImageBackgroundWidget(QWidget):
    def __init__(self, image_path):
        super().__init__()
        self.background_pixmap = QPixmap(str(image_path))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        if not self.background_pixmap.isNull():
            scaled = self.background_pixmap.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            crop_x = max(0, (scaled.width() - self.width()) // 2)
            crop_y = max(0, (scaled.height() - self.height()) // 2)
            visible = scaled.copy(
                crop_x, crop_y, self.width(), self.height()
            )
            painter.drawPixmap(0, 0, visible)
            painter.fillRect(self.rect(), QColor(5, 10, 20, 185))
        else:
            painter.fillRect(self.rect(), QColor("#080d19"))

        painter.end()

class GestureRacerWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.worker = None
        self.latest_image = None
        self.banner_pixmap = None

        self.setWindowTitle("Gesture Racer | Motion Control")
        self.resize(1280, 820)
        self.setMinimumSize(1080, 720)

        self.setStyleSheet("""
            QMainWindow {
                background-color: #080d19;
            }
            QWidget {
                color: #edf4ff;
                font-family: "Segoe UI";
                font-size: 14px;
            }
            QLabel {
                background: transparent;
                border: none;
            }
            QFrame#card {
                background-color: rgba(16, 26, 44, 232);
                border: 1px solid #293d5d;
                border-radius: 20px;
            }
            QLabel#eyebrow {
                color: #66e3ff;
                font-size: 11px;
                font-weight: 900;
                letter-spacing: 3px;
            }
            QLabel#title {
                color: #ffffff;
                font-size: 38px;
                font-weight: 900;
            }
            QLabel#subtitle {
                color: #9fb3d1;
                font-size: 15px;
            }
            QLabel#section {
                color: #e7f0ff;
                font-size: 15px;
                font-weight: 900;
                letter-spacing: 1px;
            }
            QLabel#micro {
                color: #91a5c3;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QLabel#infoRow {
                color: #dae6f7;
                background-color: #0b1424;
                border: 1px solid #21324d;
                border-radius: 12px;
                padding: 12px 14px;
                font-size: 14px;
                font-weight: 600;
            }
            QLabel#hint {
                color: #b7c8e0;
                background-color: #0b1424;
                border: 1px solid #21324d;
                border-radius: 14px;
                padding: 15px;
                font-size: 13px;
                line-height: 1.4;
            }
            QLabel#preview {
                background-color: #060b14;
                border: 2px solid #263b5b;
                border-radius: 16px;
                color: #8da4c6;
                font-size: 17px;
                font-weight: 700;
            }
            QLabel#banner {
                color: #67e8f9;
                background-color: #101c31;
                border: 1px dashed #3c5a7e;
                border-radius: 15px;
                font-size: 13px;
                font-weight: 900;
                letter-spacing: 2px;
            }
            QPushButton {
                border: none;
                border-radius: 13px;
                padding: 15px 18px;
                font-size: 15px;
                font-weight: 900;
            }
            QPushButton#start {
                color: #031b19;
                background: qlineargradient(
                    x1:0, y1:0, x2:1, y2:1,
                    stop:0 #22d3ee, stop:0.52 #2dd4bf, stop:1 #a3e635
                );
            }
            QPushButton#start:hover {
                background: qlineargradient(
                    x1:0, y1:0, x2:1, y2:1,
                    stop:0 #67e8f9, stop:0.52 #5eead4, stop:1 #bef264
                );
            }
            QPushButton#start:disabled {
                color: #7b9695;
                background-color: #1a3938;
            }
            QPushButton#stop {
                color: #ffe4e6;
                background-color: #3b2036;
                border: 1px solid #74435e;
            }
            QPushButton#stop:hover {
                background-color: #552b46;
                border: 1px solid #a44d72;
            }
            QPushButton#stop:disabled {
                color: #78869b;
                background-color: #202a3a;
                border: 1px solid #2b3a50;
            }
        """)

        background_path = Path(__file__).with_name("racing_background.jpg")
        if not background_path.exists():
            background_path = Path(__file__).with_name("racing_background.png")
        root = ImageBackgroundWidget(background_path)
        root.setObjectName("appRoot")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(22)

        # Branded header
        header = QHBoxLayout()
        header.setSpacing(20)

        title_box = QVBoxLayout()
        title_box.setSpacing(4)

        eyebrow = QLabel("PROJECT  /  HAND INTERACTION")
        eyebrow.setObjectName("eyebrow")

        title = QLabel("GESTURE RACER")
        title.setObjectName("title")

        subtitle = QLabel("Control your ride with natural hand movement")
        subtitle.setObjectName("subtitle")

        title_box.addWidget(eyebrow)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        self.banner = QLabel("ADD CAR IMAGE\nhill_climb_car.png")
        self.banner.setObjectName("banner")
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner.setFixedSize(190, 104)

        banner_path = Path(__file__).with_name("hill_climb_car.png")
        if banner_path.exists():
            self.banner_pixmap = QPixmap(str(banner_path))
            self.update_banner()

        header.addWidget(self.banner)

        self.connection_badge = QLabel("SYSTEM STOPPED")
        self.connection_badge.setMinimumSize(170, 50)
        self.connection_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_badge(self.connection_badge, "SYSTEM STOPPED", False)
        header.addWidget(self.connection_badge)

        outer.addLayout(header)

        # Main dashboard
        content = QHBoxLayout()
        content.setSpacing(20)
        outer.addLayout(content, 1)

        # Camera panel
        preview_card = QFrame()
        preview_card.setObjectName("card")
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(20, 20, 20, 18)
        preview_layout.setSpacing(15)

        camera_header = QHBoxLayout()
        preview_title = QLabel("CAMERA PREVIEW")
        preview_title.setObjectName("section")

        preview_hint = QLabel("LIVE  •  LOCAL CAMERA")
        preview_hint.setObjectName("micro")
        preview_hint.setStyleSheet(
            "color:#75e7ff; background:#0d2634; border:1px solid #1c5362;"
            "border-radius:10px; padding:8px 11px;"
        )
        camera_header.addWidget(preview_title)
        camera_header.addStretch()
        camera_header.addWidget(preview_hint)
        preview_layout.addLayout(camera_header)

        self.preview = QLabel("Press START CONTROLLER to activate the camera")
        self.preview.setObjectName("preview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(600, 440)
        preview_layout.addWidget(self.preview, 1)

        footer = QHBoxLayout()
        camera_note = QLabel("GESTURE TRACKING  •  TWO HANDS")
        camera_note.setObjectName("micro")
        self.fps_label = QLabel("FPS  --")
        self.fps_label.setObjectName("micro")
        self.fps_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fps_label.setStyleSheet(
            "color:#d8c5ff; background:#211a3a; border:1px solid #4a3974;"
            "border-radius:10px; padding:8px 12px;"
        )
        footer.addWidget(camera_note)
        footer.addStretch()
        footer.addWidget(self.fps_label)
        preview_layout.addLayout(footer)

        content.addWidget(preview_card, 3)

        # Live controls panel
        control_card = QFrame()
        control_card.setObjectName("card")
        control_card.setMinimumWidth(390)
        control_layout = QVBoxLayout(control_card)
        control_layout.setContentsMargins(20, 20, 20, 20)
        control_layout.setSpacing(14)

        controls_title = QLabel("LIVE CONTROLS")
        controls_title.setObjectName("section")
        controls_subtitle = QLabel("Pedal and mouse status")
        controls_subtitle.setObjectName("subtitle")
        control_layout.addWidget(controls_title)
        control_layout.addWidget(controls_subtitle)

        pedal_row = QHBoxLayout()
        pedal_row.setSpacing(12)

        self.gas_badge = QLabel()
        self.brake_badge = QLabel()
        self.gas_badge.setMinimumHeight(102)
        self.brake_badge.setMinimumHeight(102)

        self.set_badge(self.gas_badge, "GAS\nJ KEY  •  OFF", False)
        self.set_badge(self.brake_badge, "BRAKE\nK KEY  •  OFF", False)

        pedal_row.addWidget(self.gas_badge, 1)
        pedal_row.addWidget(self.brake_badge, 1)
        control_layout.addLayout(pedal_row)

        tracking_title = QLabel("TRACKING")
        tracking_title.setObjectName("micro")
        control_layout.addWidget(tracking_title)

        self.left_hand_label = QLabel("LEFT HAND  ·  No hand")
        self.left_hand_label.setObjectName("infoRow")
        self.left_hand_label.setWordWrap(True)

        self.right_hand_label = QLabel("RIGHT HAND  ·  No hand")
        self.right_hand_label.setObjectName("infoRow")
        self.right_hand_label.setWordWrap(True)

        self.pointer_label = QLabel("CURSOR  ·  Waiting")
        self.pointer_label.setObjectName("infoRow")
        self.pointer_label.setWordWrap(True)

        self.click_label = QLabel("MOUSE ACTION  ·  None")
        self.click_label.setObjectName("infoRow")
        self.click_label.setWordWrap(True)

        control_layout.addWidget(self.left_hand_label)
        control_layout.addWidget(self.right_hand_label)
        control_layout.addWidget(self.pointer_label)
        control_layout.addWidget(self.click_label)

        control_layout.addStretch(1)

        self.start_button = QPushButton("▶   START CONTROLLER")
        self.start_button.setObjectName("start")
        self.start_button.setMinimumHeight(54)
        self.start_button.setToolTip("Start camera and gesture controls")
        self.start_button.clicked.connect(self.start_controller)
        control_layout.addWidget(self.start_button)

        self.stop_button = QPushButton("■   STOP")
        self.stop_button.setObjectName("stop")
        self.stop_button.setMinimumHeight(48)
        self.stop_button.setEnabled(False)
        self.stop_button.setToolTip("Stop camera and release game keys")
        self.stop_button.clicked.connect(self.stop_controller)
        control_layout.addWidget(self.stop_button)

        instructions = QLabel(
            "RIGHT FIST   Gas\n"
            "LEFT FIST   Brake + one left-click\n"
            "STRAIGHT INDEX   Move cursor\n"
            "BENT RIGHT INDEX   Right-click"
        )
        instructions.setObjectName("hint")
        instructions.setWordWrap(True)
        control_layout.addWidget(instructions)

        content.addWidget(control_card, 2)

    def set_badge(self, label, text, active):
        is_brake = text.startswith("BRAKE")

        if active and is_brake:
            background = "#48251d"
            foreground = "#ffe0c2"
            border = "#bf5c32"
        elif active:
            background = "#103b38"
            foreground = "#b7fff0"
            border = "#12a88a"
        else:
            background = "#1b2a42"
            foreground = "#b8c9e2"
            border = "#344c6e"

        label.setText(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(
            f"background:{background}; color:{foreground}; "
            f"border:1px solid {border}; border-radius:15px; "
            "padding:12px 10px; font-size:16px; font-weight:900;"
        )

    def start_controller(self):
        if self.worker is not None and self.worker.isRunning():
            return

        self.worker = GestureWorker()
        self.worker.frame_ready.connect(self.show_frame)
        self.worker.status_ready.connect(self.update_status)
        self.worker.error_ready.connect(self.show_error)
        self.worker.finished.connect(self.controller_finished)

        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.set_badge(self.connection_badge, "SYSTEM STARTING", True)
        self.preview.setText("Connecting to camera…")
        self.worker.start()

    def stop_controller(self):
        if self.worker is not None:
            self.worker.stop()
            self.set_badge(self.connection_badge, "STOPPING", False)
            self.stop_button.setEnabled(False)

    def show_frame(self, image):
        self.latest_image = image
        self.update_preview()

    def update_preview(self):
        if self.latest_image is None:
            return

        pixmap = QPixmap.fromImage(self.latest_image)
        self.preview.setPixmap(
            pixmap.scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def update_banner(self):
        if self.banner_pixmap is None or self.banner_pixmap.isNull():
            return

        self.banner.setPixmap(
            self.banner_pixmap.scaled(
                self.banner.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_preview()
        self.update_banner()

    def update_status(self, data):
        self.set_badge(self.connection_badge, "SYSTEM LIVE", True)

        gas_on = data["gas"]
        brake_on = data["brake"]

        self.set_badge(
            self.gas_badge,
            f"GAS\nJ KEY  •  {'ON' if gas_on else 'OFF'}",
            gas_on,
        )
        self.set_badge(
            self.brake_badge,
            f"BRAKE\nK KEY  •  {'ON' if brake_on else 'OFF'}",
            brake_on,
        )

        self.left_hand_label.setText(f"LEFT HAND  ·  {data['left']}")
        self.right_hand_label.setText(f"RIGHT HAND  ·  {data['right']}")
        self.pointer_label.setText(f"CURSOR  ·  {data['pointer']}")
        self.click_label.setText(f"MOUSE ACTION  ·  {data['click']}")
        self.fps_label.setText(f"FPS  {data['fps']:.1f}")

    def show_error(self, message):
        QMessageBox.critical(self, "Gesture Racer", message)

    def controller_finished(self):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.set_badge(self.connection_badge, "SYSTEM STOPPED", False)
        self.worker = None

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait()
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = GestureRacerWindow()
    window.show()
    sys.exit(app.exec())


