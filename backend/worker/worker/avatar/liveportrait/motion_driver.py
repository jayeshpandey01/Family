import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class MotionFrameState:
    """Per-frame LivePortrait latent expression deltas and retargeting controls."""

    exp_delta: np.ndarray  # (1, 21, 3) float32
    retarget_eye: np.ndarray  # (1, 3) float32
    retarget_lip: np.ndarray  # (1, 2) float32
    pitch_deg: float
    yaw_deg: float
    roll_deg: float


class AudioToMotionProtocol(Protocol):
    """Optional diffusion audio-to-motion hook (e.g. antgroup/ditto-talkinghead Apache-2.0 or JoyVASA MIT)."""

    def step(
        self,
        t_sec: float,
        viseme: str,
        rms_energy: float,
        mood: str,
    ) -> MotionFrameState: ...


_VISEME_MOUTH_AMPLITUDE: dict[str, tuple[float, float]] = {
    "viseme_sil": (0.0, 0.0),
    "viseme_PP": (0.08, 0.02),
    "viseme_FF": (0.18, 0.08),
    "viseme_TH": (0.25, 0.12),
    "viseme_DD": (0.30, 0.15),
    "viseme_kk": (0.38, 0.18),
    "viseme_CH": (0.42, 0.22),
    "viseme_SS": (0.35, 0.15),
    "viseme_nn": (0.28, 0.10),
    "viseme_RR": (0.40, 0.20),
    "viseme_aa": (0.90, 0.55),
    "viseme_E": (0.65, 0.35),
    "viseme_I": (0.55, 0.25),
    "viseme_O": (0.80, 0.65),
    "viseme_U": (0.70, 0.70),
}


class LivePortraitMotionDriver:
    """Maps audio RMS / Oculus visemes + mood actions directly to LivePortrait exp (1, 21, 3)."""

    def __init__(self, blink_period_sec: float = 3.4) -> None:
        self._blink_period_sec = blink_period_sec

    def step(
        self,
        t_sec: float,
        viseme: str = "viseme_sil",
        rms_energy: float = 0.0,
        mood: str = "neutral",
    ) -> MotionFrameState:
        exp = np.zeros((1, 21, 3), dtype=np.float32)

        # 1. Mouth/jaw perturbation (indices 14, 17, 19, 20)
        jaw_amp, lip_round = _VISEME_MOUTH_AMPLITUDE.get(viseme, (0.0, 0.0))
        openness = max(jaw_amp, min(rms_energy * 1.4, 1.0))
        exp[0, 14, 1] = -openness * 0.018
        exp[0, 17, 1] = openness * 0.015
        exp[0, 19, 1] = openness * 0.028
        exp[0, 20, 1] = openness * 0.022
        exp[0, 20, 2] = lip_round * 0.014

        # 2. Stochastic blink + micro-saccades (indices 1, 2, 11, 13, 15, 16)
        phase = t_sec % self._blink_period_sec
        blink = math.sin((phase / 0.15) * math.pi) if phase < 0.15 else 0.0
        exp[0, 11, 1] = -blink * 0.022
        exp[0, 13, 1] = -blink * 0.022
        exp[0, 15, 1] = blink * 0.012

        saccade_x = 0.003 * math.sin(t_sec * 1.7)
        saccade_y = 0.002 * math.cos(t_sec * 1.3)
        exp[0, 1, 0] = saccade_x
        exp[0, 2, 0] = saccade_x
        exp[0, 16, 1] = saccade_y

        # 3. Mood-modulated head pose
        mood_scale = 1.4 if mood in {"happy", "warm", "curious"} else 0.8
        pitch_deg = 2.0 * mood_scale * math.sin(t_sec * 0.9)
        yaw_deg = 3.2 * mood_scale * math.sin(t_sec * 0.55)
        roll_deg = 1.2 * mood_scale * math.cos(t_sec * 0.7)

        eye_open = max(0.05, 1.0 - blink * 0.95)
        retarget_eye = np.array([[eye_open, eye_open, eye_open]], dtype=np.float32)
        retarget_lip = np.array([[openness * 0.85, lip_round * 0.5]], dtype=np.float32)

        return MotionFrameState(
            exp_delta=exp,
            retarget_eye=retarget_eye,
            retarget_lip=retarget_lip,
            pitch_deg=pitch_deg,
            yaw_deg=yaw_deg,
            roll_deg=roll_deg,
        )
