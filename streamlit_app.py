from __future__ import annotations

import math
import tempfile
import time
from pathlib import Path
from threading import Lock

import av
import cv2
import mediapipe as mp
import streamlit as st
from streamlit_webrtc import VideoProcessorBase, WebRtcMode, webrtc_streamer


st.set_page_config(
    page_title="Gesture Racer – Hand Detection",
    page_icon="✋",
    layout="wide",
)

st.title("✋ Gesture Racer – Hand Detection")
st.caption(
    "Cloud dashboard for webcam hand detection. Windows keyboard and game controls "
    "remain in your local gesture_racer_gui.py application."
)

MODEL_PATH = Path(__file__).with_name("gesture_recognizer.task")


def count_fingers(hand_landmarks, handedness: str) -> int:
    """Estimate raised fingers from MediaPipe hand landmarks."""
    count = 0

    # For the four non-thumb fingers, the fingertip is usually above the PIP joint.
    for tip_id, pip_id in ((8, 6), (12, 10), (16, 14), (20, 18)):
        if hand_landmarks[tip_id].y < hand_landmarks[pip_id].y:
            count += 1

    # Thumb direction depends on which hand MediaPipe identifies.
