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
