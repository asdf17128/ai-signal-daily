from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100
BPM = 104.0
BEAT = 60.0 / BPM          # 0.576923 s
BAR = 4.0 * BEAT           # 2.307692 s


def _soft_reverb(sig: np.ndarray, rt60: float = 0.55, wet: float = 0.18) -> np.ndarray:
    """Tight, modern studio room ambience (crisp & upbeat, never sleepy spa reverb)."""
    n = len(sig)
    out = np.zeros(n + int(rt60 * SR), dtype=np.float64)
    out[:n] += sig
    delays_ms = [19.7, 27.3, 37.9, 51.1, 67.3, 89.1]
    gains = [0.34, 0.29, 0.24, 0.19, 0.14, 0.10]
    wet_buf = np.zeros_like(out)
    for d_ms, g in zip(delays_ms, gains, strict=True):
        d = int(d_ms * SR / 1000.0)
        for k in range(1, 4):
            off = d * k
            amp = (g**k) * (0.65 ** (k - 1))
            if off < len(wet_buf):
                end = min(len(wet_buf), off + n)
                wet_buf[off:end] += sig[: end - off] * amp
    alpha = 0.28
    lp = np.zeros_like(wet_buf)
    y = 0.0
    for i in range(len(wet_buf)):
        y = y + alpha * (wet_buf[i] - y)
        lp[i] = y
    res = (1.0 - wet) * out + wet * lp
    return res[: n + int(0.35 * SR)]


def _kick(amp: float = 0.52) -> np.ndarray:
    dur = 0.16
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    # Smooth pitch sweep 120Hz -> 48Hz for tight warm lo-fi thump
    freq_inst = 48.0 + 72.0 * np.exp(-t * 42.0)
    phase = 2.0 * np.pi * np.cumsum(freq_inst) / SR
    env = np.minimum(1.0, t / 0.003) * np.exp(-t * 24.0)
    return amp * np.sin(phase) * env


def _rim_click(amp: float = 0.28, seed: int = 7) -> np.ndarray:
    dur = 0.055
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    wood = (
        np.sin(2.0 * np.pi * 880.0 * t) * np.exp(-t * 95.0) * 0.55
        + np.sin(2.0 * np.pi * 1920.0 * t) * np.exp(-t * 130.0) * 0.45
    )
    rng = np.random.default_rng(seed)
    burst = rng.standard_normal(len(t)) * np.exp(-t * 110.0) * 0.35
    # Simple 1-pole highpass to keep snap crisp
    hp = np.diff(burst, prepend=0.0) * 0.8
    return amp * (wood + hp)


def _shaker(amp: float = 0.09, seed: int = 13, accent: float = 1.0) -> np.ndarray:
    dur = 0.06
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    rng = np.random.default_rng(seed)
    n = rng.standard_normal(len(t))
    # High-pass twice to isolate airy 5-9kHz brush whisper
    n = np.diff(n, prepend=0.0)
    n = np.diff(n, prepend=0.0)
    env = np.minimum(1.0, t / 0.012) * np.exp(-t * 58.0)
    return amp * accent * n * env * 0.45


def _plucked_bass(freq: float, dur: float = 0.38, amp: float = 0.34) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    atk = np.minimum(1.0, t / 0.008)
    env = np.exp(-t * 6.5)
    sig = (
        np.sin(2.0 * np.pi * freq * t) * 0.72
        + np.sin(2.0 * np.pi * 2.0 * freq * t) * 0.24 * np.exp(-t * 9.0)
        + np.sin(2.0 * np.pi * 3.0 * freq * t) * 0.07 * np.exp(-t * 16.0)
    )
    rel_n = min(len(t), int(0.05 * SR))
    rel = np.ones_like(t)
    rel[-rel_n:] = np.linspace(1.0, 0.0, rel_n)
    return amp * atk * env * sig * rel


def _rhodes_stab(freqs: list[float], dur: float = 0.55, amp: float = 0.26, brightness: float = 0.42) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    atk = np.minimum(1.0, t / 0.008) ** 0.7
    body_env = np.exp(-t * 3.8)
    tine_env = np.exp(-t * 16.0)
    sig = np.zeros_like(t)
    for f in freqs:
        body = np.sin(2.0 * np.pi * f * t) * 0.75 + np.sin(2.0 * np.pi * 2.0 * f * t) * 0.16 * np.exp(-t * 5.0)
        mod = np.sin(2.0 * np.pi * f * 3.0 * t) * (0.55 * brightness * tine_env)
        tine = np.sin(2.0 * np.pi * f * t + mod) * 0.26 * tine_env
        sig += body * body_env + tine
    sig /= max(1, len(freqs))
    rel_n = min(len(t), int(0.08 * SR))
    rel = np.ones_like(t)
    rel[-rel_n:] = np.linspace(1.0, 0.0, rel_n) ** 1.4
    return amp * atk * sig * rel


def _felt_marimba_note(freq: float, dur: float = 0.34, amp: float = 0.36) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float64) / SR
    atk = np.minimum(1.0, t / 0.004)
    fund = np.sin(2.0 * np.pi * freq * t) * np.exp(-t * 8.5)
    harm4 = np.sin(2.0 * np.pi * 3.98 * freq * t) * np.exp(-t * 34.0) * 0.16
    rng = np.random.default_rng(int(freq * 100))
    noise = rng.standard_normal(len(t)) * np.exp(-t * 140.0) * 0.035
    return amp * atk * (fund + harm4 + noise)


def _mix_at(canvas: np.ndarray, clip: np.ndarray, start_s: float) -> None:
    i0 = int(round(start_s * SR))
    i1 = min(len(canvas), i0 + len(clip))
    if i1 > i0 and i0 >= 0:
        canvas[i0:i1] += clip[: i1 - i0]


def _render_groove_bars(num_bars: int = 4, include_melody: bool = False) -> np.ndarray:
    """Render an upbeat 104 BPM G-Major-9 morning coffee-shop lo-fi groove."""
    total = int(round(num_bars * BAR * SR))
    buf = np.zeros(total, dtype=np.float64)

    # Sunny morning chord progression: Gmaj9 -> Em9 -> Cmaj9 -> D9sus4
    chords = [
        [196.00, 246.94, 293.66, 369.99, 440.00],  # Gmaj9
        [164.81, 196.00, 246.94, 293.66, 369.99],  # Em9
        [130.81, 196.00, 246.94, 293.66, 329.63],  # Cmaj9
        [146.83, 196.00, 261.63, 329.63, 392.00],  # D9sus4
    ]
    bass_roots = [98.00, 82.41, 130.81, 146.83]   # G2, E2, C3, D3
    bass_fifths = [146.83, 123.47, 98.00, 110.00] # D3, B2, G2, A2

    kick_hit = _kick(amp=0.44)
    kick_soft = _kick(amp=0.28)
    swing = 0.56 * (BEAT / 2.0)  # subtle 56% lo-fi swing on 8th off-beats

    for bar_idx in range(num_bars):
        b0 = bar_idx * BAR
        ch = chords[bar_idx % len(chords)]
        br = bass_roots[bar_idx % len(bass_roots)]
        bf = bass_fifths[bar_idx % len(bass_fifths)]

        # Tight upbeat drum pattern: Kick on 1, 2-and(soft), 3; Rim on 2 & 4
        _mix_at(buf, kick_hit, b0 + 0.0)
        _mix_at(buf, _rim_click(amp=0.22, seed=10 + bar_idx), b0 + 1.0 * BEAT)
        _mix_at(buf, kick_soft, b0 + 1.5 * BEAT + 0.02)
        _mix_at(buf, kick_hit, b0 + 2.0 * BEAT)
        _mix_at(buf, _rim_click(amp=0.24, seed=20 + bar_idx), b0 + 3.0 * BEAT)

        # Feather-light 8th-note shaker pulse
        for step in range(8):
            is_off = step % 2 == 1
            t_pos = b0 + (step // 2) * BEAT + (swing if is_off else 0.0)
            acc = 0.65 if is_off else 1.0
            _mix_at(buf, _shaker(amp=0.065, seed=100 + bar_idx * 8 + step, accent=acc), t_pos)

        # Bouncy plucked bass
        _mix_at(buf, _plucked_bass(br, dur=0.42, amp=0.30), b0 + 0.0)
        _mix_at(buf, _plucked_bass(br, dur=0.28, amp=0.22), b0 + 1.5 * BEAT + 0.02)
        _mix_at(buf, _plucked_bass(bf, dur=0.40, amp=0.26), b0 + 2.0 * BEAT)
        _mix_at(buf, _plucked_bass(br * 1.122 if bar_idx == 3 else bf, dur=0.26, amp=0.20), b0 + 3.5 * BEAT)

        # Syncopated crisp Rhodes comping (bouncy & awake, never droning!)
        _mix_at(buf, _rhodes_stab(ch, dur=0.62, amp=0.24, brightness=0.44), b0 + 0.0)
        _mix_at(buf, _rhodes_stab(ch[1:], dur=0.42, amp=0.18, brightness=0.48), b0 + 1.5 * BEAT + 0.02)
        _mix_at(buf, _rhodes_stab(ch, dur=0.50, amp=0.20, brightness=0.40), b0 + 3.0 * BEAT)

        if include_melody:
            # Bright morning marimba signature hook
            if bar_idx % 2 == 0:
                motif = [(0.0, 587.33), (0.5, 659.25), (1.0, 783.99), (2.0, 987.77), (2.5, 783.99)]
            else:
                motif = [(0.0, 880.00), (0.5, 783.99), (1.0, 659.25), (2.0, 783.99), (3.0, 587.33)]
            for beat_off, freq in motif:
                _mix_at(buf, _felt_marimba_note(freq, dur=0.34, amp=0.22), b0 + beat_off * BEAT)

    return buf


def _write_cue_wav(path: Path, sig: np.ndarray, target_lufs: float = -19.0, extra_af: str = "") -> Path:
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
    af = f"highpass=f=45,{extra_af + ',' if extra_af else ''}lowpass=f=8500,loudnorm=I={target_lufs}:TP=-2.5:LRA=8"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(raw_wav),
            "-af",
            af,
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


def ensure_sonic_branding_cues(sfx_dir: Path, *, force_rebuild: bool = False) -> dict[str, Path]:
    """Ensure the upbeat 104 BPM Morning Coffee podcast sonic kit exists (inspired by 声动早咖啡)."""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "intro": sfx_dir / "morning_intro.wav",
        "bed": sfx_dir / "morning_bed.wav",
        "tick": sfx_dir / "morning_tick.wav",
        "bridge": sfx_dir / "morning_bridge.wav",
        "outro": sfx_dir / "morning_outro.wav",
    }

    if force_rebuild or not paths["intro"].exists():
        # 2-bar crisp upbeat intro hook (~4.6s): lively morning wake-up that seamlessly hands off to bed
        intro = _render_groove_bars(num_bars=2, include_melody=True)
        # Gentle tail fade over last 0.4s for clean crossfade into news bed
        fade_n = int(0.45 * SR)
        intro[-fade_n:] *= np.linspace(1.0, 0.25, fade_n)
        _write_cue_wav(paths["intro"], _soft_reverb(intro, rt60=0.45, wet=0.14), target_lufs=-18.5)

    if force_rebuild or not paths["bed"].exists():
        # 4-bar seamless loopable groove bed (~9.23s), EQ-scooped in vocal midband (300-3500Hz) so voice floats cleanly!
        bed = _render_groove_bars(num_bars=4, include_melody=False)
        # Tiny 8ms cross-edge de-click for glitch-free tiling
        edge = int(0.008 * SR)
        bed[:edge] *= np.linspace(0.0, 1.0, edge)
        bed[-edge:] *= np.linspace(1.0, 0.0, edge)
        pocket_eq = "highpass=f=135,equalizer=f=380:t=q:w=1.0:g=-5.0,equalizer=f=1250:t=q:w=0.8:g=-8.0,equalizer=f=2800:t=q:w=1.0:g=-5.5,lowpass=f=6500"
        _write_cue_wav(paths["bed"], bed, target_lufs=-20.5, extra_af=pocket_eq)

    if force_rebuild or not paths["tick"].exists():
        # Crisp 0.45s upbeat marimba + soft woodblock double-tap (for snapping between news briefs)
        tick = np.zeros(int(0.55 * SR))
        _mix_at(tick, _rim_click(amp=0.16, seed=42), 0.01)
        _mix_at(tick, _felt_marimba_note(587.33, dur=0.22, amp=0.34), 0.015)   # D5
        _mix_at(tick, _felt_marimba_note(783.99, dur=0.32, amp=0.38), 0.13)    # G5
        _write_cue_wav(paths["tick"], _soft_reverb(tick, rt60=0.30, wet=0.12), target_lufs=-19.5)

    if force_rebuild or not paths["bridge"].exists():
        # Snappy 1-bar (~2.3s) upbeat turnaround wake-up between chapters
        bridge = _render_groove_bars(num_bars=1, include_melody=True)
        # Resolve brightly on final beat with crisp Gmaj9 chime
        tail = np.zeros(len(bridge) + int(0.65 * SR))
        tail[: len(bridge)] = bridge
        _mix_at(tail, _rhodes_stab([293.66, 369.99, 440.00, 587.33], dur=0.55, amp=0.26, brightness=0.45), BAR - 0.02)
        fade_n = int(0.35 * SR)
        tail[-fade_n:] *= np.linspace(1.0, 0.0, fade_n) ** 1.4
        _write_cue_wav(paths["bridge"], _soft_reverb(tail, rt60=0.45, wet=0.14), target_lufs=-19.0)

    if force_rebuild or not paths["outro"].exists():
        # 2-bar upbeat closing groove (~5.2s) ending on a crisp sunny Gmaj9 chord
        outro = _render_groove_bars(num_bars=2, include_melody=True)
        tail = np.zeros(len(outro) + int(0.95 * SR))
        tail[: len(outro)] = outro
        _mix_at(tail, _kick(amp=0.40), 2.0 * BAR)
        _mix_at(tail, _plucked_bass(98.00, dur=0.65, amp=0.30), 2.0 * BAR)
        _mix_at(tail, _rhodes_stab([196.00, 246.94, 293.66, 369.99, 440.00], dur=0.90, amp=0.32, brightness=0.48), 2.0 * BAR)
        _mix_at(tail, _felt_marimba_note(783.99, dur=0.65, amp=0.28), 2.0 * BAR + 0.02)
        fade_n = int(0.45 * SR)
        tail[-fade_n:] *= np.linspace(1.0, 0.0, fade_n) ** 1.5
        _write_cue_wav(paths["outro"], _soft_reverb(tail, rt60=0.55, wet=0.16), target_lufs=-18.5)

    return paths
