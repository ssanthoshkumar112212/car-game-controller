from __future__ import annotations

import tempfile
import time
from pathlib import Path
from threading import Lock

import av
import cv2
import mediapipe as mp
import streamlit as st
from streamlit_webrtc import WebRtcMode, VideoProcessorBase, webrtc_streamer


st.set_page_config(
    page_title="Gesture Racer | Motion Control",
    page_icon="🏎️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# --------------------------- Styling -----------------------------------------
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&display=swap');

    html, body, [data-testid="stAppViewContainer"] {
        background: #080d19;
        color: #edf4ff;
        font-family: 'Inter', sans-serif;
    }
    [data-testid="stHeader"] { background: transparent; }
    [data-testid="stToolbar"] { right: 1rem; }
    .block-container {
        max-width: 1600px;
        padding: 1.4rem 1.6rem 2rem 1.6rem;
    }
    .hero {
        display:flex; align-items:center; justify-content:space-between;
        gap:20px; margin-bottom:22px; flex-wrap:wrap;
    }
    .eyebrow {
        color:#66e3ff; font-size:11px; font-weight:900;
        letter-spacing:4px; margin-bottom:10px;
    }
    .main-title {
        color:#fff; font-size:clamp(32px,4vw,48px); line-height:1.05;
        font-weight:900; margin:0;
    }
    .subtitle { color:#9fb3d1; font-size:15px; margin-top:12px; }
    .system-pill {
        min-width:170px; padding:22px 25px; text-align:center;
        border-radius:18px; background:#103b38; color:#b7fff0;
        border:1px solid #12a88a; font-weight:900; letter-spacing:1px;
    }
    .panel {
        background:rgba(16,26,44,.96); border:1px solid #293d5d;
        border-radius:20px; padding:20px; min-height:100%;
    }
    .panel-title {
        color:#e7f0ff; font-size:16px; font-weight:900;
        letter-spacing:1px; margin:0 0 16px 0;
    }
    .live-tag {
        color:#75e7ff; background:#0d2634; border:1px solid #1c5362;
        border-radius:10px; padding:8px 11px; font-size:11px;
        font-weight:800; letter-spacing:1px;
    }
    .section-label {
        color:#91a5c3; font-size:11px; font-weight:800;
        letter-spacing:1.5px; margin:18px 0 9px 0;
    }
    .status-row {
        color:#dae6f7; background:#0b1424; border:1px solid #21324d;
        border-radius:12px; padding:13px 14px; margin:9px 0;
        font-size:13px; font-weight:600;
    }
    .pedal {
        text-align:center; padding:22px 10px; border-radius:16px;
        background:#1b2a42; border:1px solid #344c6e;
        color:#b8c9e2; font-weight:900; min-height:88px;
    }
    .pedal-on-gas {
        background:#103b38; border:1px solid #12a88a; color:#b7fff0;
    }
    .pedal-on-brake {
        background:#48251d; border:1px solid #bf5c32; color:#ffe0c2;
    }
    .hint {
        color:#b7c8e0; background:#0b1424; border:1px solid #21324d;
        border-radius:14px; padding:15px; font-size:13px; line-height:1.8;
        margin-top:15px;
    }
    div[data-testid="stVideo"] { border:2px solid #263b5b; border-radius:16px; overflow:hidden; }
    div[data-testid="stButton"] button {
        border-radius:12px; min-height:48px; font-weight:900;
        border:1px solid #2dd4bf;
    }
    .footer-note { color:#91a5c3; font-size:12px; margin-top:18px; }
    </style>
    """,
    unsafe_allow_html=True,
)

# ----------------------- MediaPipe processor ---------------------------------
def raised_finger_count(hand, handedness: str) -> int:
    count = 0
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        if hand[tip].y < hand[pip].y:
            count += 1

    # Thumb direction is mirrored because the preview is mirrored.
    if handedness == "Right":
        if hand[4].x < hand[3].x:
            count += 1
    elif hand[4].x > hand[3].x:
        count += 1
    return count


class GestureProcessor(VideoProcessorBase):
    def __init__(self, model_path: str):
        self.lock = Lock()
        self.model_path = model_path
        self.last_timestamp = 0
        self.status = {
            "hands": 0,
            "left": "No hand",
            "right": "No hand",
            "fingers": "—",
            "gesture": "Waiting for hand",
            "confidence": "—",
        }
        options = mp.tasks.vision.GestureRecognizerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=model_path),
            running_mode=mp.tasks.vision.RunningMode.VIDEO,
            num_hands=2,
        )
        self.recognizer = mp.tasks.vision.GestureRecognizer.create_from_options(options)

    def recv(self, frame: av.VideoFrame) -> av.VideoFrame:
        image = frame.to_ndarray(format="bgr24")
        image = cv2.flip(image, 1)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        now_ms = int(time.monotonic() * 1000)
        now_ms = max(now_ms, self.last_timestamp + 1)
        self.last_timestamp = now_ms

        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = self.recognizer.recognize_for_video(mp_image, now_ms)

        left, right = "No hand", "No hand"
        finger_text, gesture_text, confidence_text = "—", "Waiting for hand", "—"
        details = []

        for i, hand in enumerate(result.hand_landmarks or []):
            side = "Unknown"
            if i < len(result.handedness) and result.handedness[i]:
                side = result.handedness[i][0].category_name

            fingers = raised_finger_count(hand, side)
            gesture, score = "Unclassified", 0.0
            if i < len(result.gestures) and result.gestures[i]:
                category = result.gestures[i][0]
                gesture = category.category_name or gesture
                score = float(category.score or 0.0)

            if side == "Left":
                left = f"{gesture} · {fingers} fingers"
            elif side == "Right":
                right = f"{gesture} · {fingers} fingers"

            details.append(f"{side}: {fingers} fingers")
            finger_text = " | ".join(details)
            gesture_text = gesture
            confidence_text = f"{score:.0%}"

            h, w = image.shape[:2]
            points = [(int(p.x * w), int(p.y * h)) for p in hand]
            for point in points:
                cv2.circle(image, point, 3, (0, 220, 255), -1)
            for a, b in ((0,1),(1,2),(2,3),(3,4),(0,5),(5,6),(6,7),(7,8),
                         (5,9),(9,10),(10,11),(11,12),(9,13),(13,14),(14,15),
                         (15,16),(13,17),(17,18),(18,19),(19,20),(0,17)):
                cv2.line(image, points[a], points[b], (0, 210, 255), 2)

        status = {
            "hands": len(result.hand_landmarks or []),
            "left": left,
            "right": right,
            "fingers": finger_text,
            "gesture": gesture_text,
            "confidence": confidence_text,
        }
        with self.lock:
            self.status = status

        overlay_height = 88
        cv2.rectangle(image, (12, 12), (image.shape[1] - 12, overlay_height), (12, 22, 38), -1)
        cv2.putText(image, f"HANDS: {status['hands']}   FINGERS: {finger_text[:65]}",
                    (25, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (110, 245, 220), 2, cv2.LINE_AA)
        cv2.putText(image, f"GESTURE: {gesture_text}   CONFIDENCE: {confidence_text}",
                    (25, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (235, 242, 255), 2, cv2.LINE_AA)
        return av.VideoFrame.from_ndarray(image, format="bgr24")

    def get_status(self):
        with self.lock:
            return dict(self.status)

    def __del__(self):
        try:
            self.recognizer.close()
        except Exception:
            pass


# ------------------------------ Header ---------------------------------------
st.markdown(
    """
    <div class="hero">
      <div>
        <div class="eyebrow">PROJECT&nbsp; / &nbsp;HAND INTERACTION</div>
        <h1 class="main-title">GESTURE RACER</h1>
        <div class="subtitle">Control your ride with natural hand movement</div>
      </div>
      <div class="system-pill">WEB DASHBOARD</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# Model can be committed to the repo root or uploaded from the browser.
model_file = Path(__file__).with_name("gesture_recognizer.task")
model_path = str(model_file) if model_file.is_file() else None

with st.expander("Gesture model setup", expanded=model_path is None):
    st.write("Add `gesture_recognizer.task` to the repository root, or upload it here.")
    uploaded = st.file_uploader("Upload MediaPipe model", type=["task"])
    if uploaded is not None:
        saved_model = Path(tempfile.gettempdir()) / "gesture_recognizer_uploaded.task"
        saved_model.write_bytes(uploaded.getvalue())
        model_path = str(saved_model)
        st.success("Model uploaded. Start the camera below.")

# ------------------------------- Dashboard -----------------------------------
camera_col, controls_col = st.columns([1.55, 1], gap="large")

with camera_col:
    st.markdown('<div class="panel">', unsafe_allow_html=True)
    st.markdown(
        '<div style="display:flex;justify-content:space-between;align-items:center;">'
        '<div class="panel-title">CAMERA PREVIEW</div>'
        '<div class="live-tag">LIVE &nbsp;•&nbsp; BROWSER CAMERA</div></div>',
        unsafe_allow_html=True,
    )
    if model_path:
        ctx = webrtc_streamer(
            key="gesture-racer-web-camera",
            mode=WebRtcMode.SENDRECV,
            video_processor_factory=lambda: GestureProcessor(model_path),
            media_stream_constraints={"video": True, "audio": False},
            async_processing=True,
        )
        st.caption("Allow camera permission in your browser when prompted.")
    else:
        st.warning("Upload `gesture_recognizer.task` or add it to the GitHub repository root.")
        ctx = None
    st.markdown(
        '<div class="footer-note">GESTURE TRACKING &nbsp;•&nbsp; TWO-HAND DETECTION '
        '&nbsp;•&nbsp; LIVE PREVIEW</div>',
        unsafe_allow_html=True,
    )
    st.markdown("</div>", unsafe_allow_html=True)

with controls_col:
    st.markdown('<div class="panel">', unsafe_allow_html=True)
    st.markdown('<div class="panel-title">LIVE CONTROLS</div>', unsafe_allow_html=True)
    st.markdown('<div style="color:#9fb3d1;margin-bottom:15px;">Hand and gesture status</div>',
                unsafe_allow_html=True)

    if ctx and ctx.state.playing and ctx.video_processor:
        status = ctx.video_processor.get_status()
        system_text = "SYSTEM LIVE"
        gas_class = "pedal-on-gas" if status["right"] != "No hand" else ""
        brake_class = "pedal-on-brake" if status["left"] != "No hand" else ""
    else:
        status = {
            "hands": 0, "left": "No hand", "right": "No hand",
            "fingers": "—", "gesture": "Camera stopped", "confidence": "—",
        }
        system_text = "SYSTEM STOPPED"
        gas_class = ""
        brake_class = ""

    st.markdown(
        f'<div class="system-pill" style="width:100%;margin-bottom:14px;">{system_text}</div>',
        unsafe_allow_html=True,
    )
    gas_col, brake_col = st.columns(2, gap="small")
    with gas_col:
        st.markdown(
            f'<div class="pedal {gas_class}">RIGHT HAND<br><span style="font-size:12px;">{status["right"]}</span></div>',
            unsafe_allow_html=True,
        )
    with brake_col:
        st.markdown(
            f'<div class="pedal {brake_class}">LEFT HAND<br><span style="font-size:12px;">{status["left"]}</span></div>',
            unsafe_allow_html=True,
        )

    st.markdown('<div class="section-label">TRACKING</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="status-row">HANDS DETECTED &nbsp;·&nbsp; {status["hands"]}</div>',
                unsafe_allow_html=True)
    st.markdown(f'<div class="status-row">FINGER COUNT &nbsp;·&nbsp; {status["fingers"]}</div>',
                unsafe_allow_html=True)
    st.markdown(f'<div class="status-row">GESTURE &nbsp;·&nbsp; {status["gesture"]}</div>',
                unsafe_allow_html=True)
    st.markdown(f'<div class="status-row">CONFIDENCE &nbsp;·&nbsp; {status["confidence"]}</div>',
                unsafe_allow_html=True)

    st.markdown(
        '<div class="hint"><b>GESTURE GUIDE</b><br>'
        'OPEN PALM &nbsp; Hand visible<br>'
        '1–5 FINGERS &nbsp; Finger count<br>'
        'FIST / THUMBS UP / OTHER &nbsp; MediaPipe gesture label<br><br>'
        '<span style="color:#fbbf24;">Note:</span> This hosted website detects and displays '
        'gestures only. It cannot press keys or control a Windows game running on your laptop.</div>',
        unsafe_allow_html=True,
    )
    st.markdown("</div>", unsafe_allow_html=True)

st.markdown(
    '<div class="footer-note">GESTURE RACER &nbsp;•&nbsp; STREAMLIT WEB DASHBOARD '
    '&nbsp;•&nbsp; LOCAL WINDOWS GAME CONTROL REMAINS IN YOUR DESKTOP APP</div>',
    unsafe_allow_html=True,
)
