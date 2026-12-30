from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100


def _soft_reverb(sig: np.ndarray, rt60: float = 1.1, wet: float = 0.28) -> np.ndarray:
    n = len(sig)
    out = np.zeros(n + int(rt60 * SR), dtype=np.float64)
    out[:n] += sig
    delays_ms = [29.3, 37.1, 47.9, 61.7, 79.3, 103.1, 131.9, 173.3]
    gains = [0.42, 0.37, 0.33, 0.28, 0.24, 0.20, 0.16, 0.12]
    wet_buf = np.zeros_like(out)
    for d_ms, g in zip(delays_ms, gains, strict=True):
        d = int(d_ms * SR / 1000.0)
        for k in range(1, 5):
            off = d * k
            amp = (g**k) * (0.72 ** (k - 1))
            if off < len(wet_buf):
                end = min(len(wet_buf), off + n)
                wet_buf[off:end] += sig[: end - off] * amp
    alpha = 0.22
    lp = np.zeros_like(wet_buf)
    y = 0.0
    for i in range(len(wet_buf)):
        y = y + alpha * (wet_buf[i] - y)
        lp[i] = y
    res = (1.0 - wet) * out + wet * lp
    return res[: n + int(0.8 * SR)]


def _rhodes_note(freq: float, dur: float, amp: float = 0.35, brightness: float = 0.35) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    atk = np.minimum(1.0, t / 0.014) ** 0.7
    body_env = np.exp(-t * 1.65)
    body = np.sin(2 * np.pi * freq * t) * 0.72 + np.sin(2 * np.pi * 2 * freq * t) * 0.16 * np.exp(-t * 2.8)
    tine_env = np.exp(-t * 11.0)
    mod = np.sin(2 * np.pi * freq * 3.0 * t) * (0.6 * brightness * tine_env)
    tine = np.sin(2 * np.pi * freq * t + mod) * 0.28 * tine_env
    trem = 1.0 - 0.06 * (0.5 - 0.5 * np.cos(2 * np.pi * 3.6 * t))
    rel_len = min(len(t), int(0.25 * SR))
    rel = np.ones_like(t)
    rel[-rel_len:] = np.linspace(1.0, 0.0, rel_len) ** 1.5
    return amp * atk * (body * body_env + tine) * trem * rel


def _felt_marimba_note(freq: float, dur: float, amp: float = 0.42) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    atk = np.minimum(1.0, t / 0.005)
    fund = np.sin(2 * np.pi * freq * t) * np.exp(-t * 6.2)
    harm4 = np.sin(2 * np.pi * 3.98 * freq * t) * np.exp(-t * 28.0) * 0.14
    rng = np.random.default_rng(int(freq * 100))
    noise = rng.standard_normal(len(t)) * np.exp(-t * 120.0) * 0.04
    return amp * atk * (fund + harm4 + noise)


def _warm_pad(freqs: list[float], dur: float, amp: float = 0.12) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    sig = np.zeros_like(t)
    for f in freqs:
        sig += 0.5 * np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * (f * 1.003) * t + 0.4)
        sig += 0.15 * np.sin(2 * np.pi * (f * 2.0) * t)
    sig /= len(freqs)
    fade_in = np.minimum(1.0, t / (dur * 0.35)) ** 1.5
    fade_out = np.minimum(1.0, (dur - t) / (dur * 0.45)) ** 1.8
    return amp * sig * fade_in * fade_out


def _mix_at(canvas: np.ndarray, clip: np.ndarray, start_s: float) -> None:
    i0 = int(start_s * SR)
    i1 = min(len(canvas), i0 + len(clip))
    if i1 > i0:
        canvas[i0:i1] += clip[: i1 - i0]


def _write_cue_wav(path: Path, sig: np.ndarray, target_lufs: float = -21.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(sig))) + 1e-9
    sig = sig / max(peak, 1.0) * 0.85
    raw_wav = path.with_suffix(".raw.wav")
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(raw_wav),
            "-af",
            f"highpass=f=60,lowpass=f=6500,loudnorm=I={target_lufs}:TP=-3.0:LRA=8",
            "-ar",
            str(SR),
            "-ac",
            "1",
            str(path),
        ],
        check=True,
    )
    raw_wav.unlink(missing_ok=True)
    return path


def ensure_sonic_branding_cues(sfx_dir: Path) -> dict[str, Path]:
    """Ensure the 4 royalty-free D-Major-9 warm podcast cues exist; preserves user custom overrides."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "intro": sfx_dir / "intro_sting.wav",
        "tick": sfx_dir / "news_tick.wav",
        "bridge": sfx_dir / "section_bridge.wav",
        "outro": sfx_dir / "outro_bed.wav",
    }

    if not paths["intro"].exists():
        intro = np.zeros(int(3.4 * SR))
        _mix_at(intro, _warm_pad([146.83, 220.0, 369.99], 3.2, amp=0.14), 0.0)
        _mix_at(intro, _rhodes_note(293.66, 2.2, amp=0.30, brightness=0.35), 0.05)
        _mix_at(intro, _rhodes_note(369.99, 2.1, amp=0.28, brightness=0.35), 0.24)
        _mix_at(intro, _rhodes_note(440.00, 2.0, amp=0.28, brightness=0.38), 0.43)
        _mix_at(intro, _rhodes_note(554.37, 2.2, amp=0.24, brightness=0.30), 0.64)
        _mix_at(intro, _rhodes_note(659.25, 2.3, amp=0.22, brightness=0.25), 0.88)
        _write_cue_wav(paths["intro"], _soft_reverb(intro, rt60=1.2, wet=0.30), target_lufs=-20.0)

    if not paths["tick"].exists():
        tick = np.zeros(int(0.65 * SR))
        _mix_at(tick, _felt_marimba_note(440.00, 0.35, amp=0.36), 0.02)
        _mix_at(tick, _felt_marimba_note(587.33, 0.50, amp=0.40), 0.14)
        _write_cue_wav(paths["tick"], _soft_reverb(tick, rt60=0.55, wet=0.22), target_lufs=-22.0)

    if not paths["bridge"].exists():
        bridge = np.zeros(int(2.1 * SR))
        _mix_at(bridge, _warm_pad([220.0, 293.66, 369.99], 1.9, amp=0.10), 0.05)
        _mix_at(bridge, _felt_marimba_note(369.99, 0.6, amp=0.30), 0.08)
        _mix_at(bridge, _felt_marimba_note(440.00, 0.6, amp=0.30), 0.28)
        _mix_at(bridge, _rhodes_note(587.33, 1.5, amp=0.28, brightness=0.25), 0.48)
        _mix_at(bridge, _rhodes_note(329.63, 1.4, amp=0.20, brightness=0.20), 0.50)
        _write_cue_wav(paths["bridge"], _soft_reverb(bridge, rt60=0.95, wet=0.28), target_lufs=-21.0)

    if not paths["outro"].exists():
        outro = np.zeros(int(5.0 * SR))
        _mix_at(outro, _warm_pad([146.83, 220.0, 293.66, 369.99], 4.8, amp=0.15), 0.0)
        _mix_at(outro, _rhodes_note(659.25, 2.2, amp=0.22, brightness=0.22), 0.20)
        _mix_at(outro, _rhodes_note(554.37, 2.2, amp=0.22, brightness=0.22), 0.85)
        _mix_at(outro, _rhodes_note(440.00, 2.5, amp=0.25, brightness=0.22), 1.55)
        _mix_at(outro, _rhodes_note(293.66, 3.0, amp=0.30, brightness=0.20), 2.25)
        _mix_at(outro, _rhodes_note(146.83, 3.0, amp=0.24, brightness=0.15), 2.25)
        _write_cue_wav(paths["outro"], _soft_reverb(outro, rt60=1.4, wet=0.32), target_lufs=-21.0)

    return paths
