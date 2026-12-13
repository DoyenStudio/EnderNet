# coding=utf-8
"""用多组整数周期谐波叠加合成奇点稳定器黑洞循环环境噪声（单声道 44.1kHz OGG）。

    python -B scripts/gen_singularity_sound.py          # 生成 OGG 音效
    python -B scripts/gen_singularity_sound.py --check  # 校验文件与基础格式

所有正弦分量及其低频调制包络均取时长 `DURATION_SEC` 的整数倍周期，
确保首尾波形及各阶导数严格连续，实现无爆音的无缝循环。
"""

import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_OGG = ROOT / "endernet_rp" / "sounds" / "endernet" / "sfx" / "singularity_hum.ogg"

SAMPLE_RATE = 44100
DURATION_SEC = 12.0
SEED = 20261209


def _synthesize_samples():
    import numpy as np

    n = int(round(SAMPLE_RATE * DURATION_SEC))
    t = np.arange(n, dtype=np.float64) / float(SAMPLE_RATE)
    w0 = 2.0 * math.pi / DURATION_SEC
    rng = np.random.default_rng(SEED)

    y = np.zeros(n, dtype=np.float64)

    # 1. 深沉引力基频与微失谐拍频谐波（参考英仙座黑洞 B-flat 低频轰鸣，同时照顾手机/笔记本扬声器频段）
    # 所有频率均写成 k * (1 / DURATION_SEC)，保证 12 秒首尾相位完全闭合
    drone_partials = [
        # (cycles_in_loop, amp, fm_cycles, fm_depth)
        (348, 0.16, 2, 0.25),   # ~29.00 Hz 亚低频引力底噪
        (350, 0.14, 3, 0.20),   # ~29.17 Hz 与 348 形成 6 秒慢拍
        (522, 0.18, 2, 0.30),   # ~43.50 Hz 低音五度支撑
        (525, 0.15, 3, 0.25),   # ~43.75 Hz
        (696, 0.30, 1, 0.35),   # ~58.00 Hz 主引力基频（B-flat 附近）
        (699, 0.32, 2, 0.40),   # ~58.25 Hz 与 696 形成 4 秒引力潮汐拍频
        (703, 0.22, 3, 0.30),   # ~58.58 Hz
        (989, 0.09, 2, 0.35),   # ~82.42 Hz 微弱暗色三全音张力
        (1044, 0.20, 2, 0.30),  # ~87.00 Hz 纯五度共鸣
        (1048, 0.18, 3, 0.25),  # ~87.33 Hz
        (1395, 0.17, 2, 0.35),  # ~116.25 Hz 二次泛音（确保小扬声器也有厚重感）
        (1399, 0.15, 4, 0.25),  # ~116.58 Hz
        (1746, 0.09, 3, 0.30),  # ~145.50 Hz 泛音层
        (2094, 0.07, 2, 0.35),  # ~174.50 Hz
    ]
    for cycles, amp, fm_cyc, fm_depth in drone_partials:
        phi = float(rng.uniform(0.0, 2.0 * math.pi))
        fm_phi = float(rng.uniform(0.0, 2.0 * math.pi))
        phase = (cycles * w0) * t + phi + fm_depth * np.sin((fm_cyc * w0) * t + fm_phi)
        y += amp * np.sin(phase)

    # 2. 密集谐波叠加黑洞噪声：160 条对数分布的整数周期正弦叠加，形成流动的暗色引力湍流噪声
    # 按 4 个频带分组，每组叠以不同的慢速潮汐包络，产生吸积盘旋转起伏听感
    band_lfo_cycles = (1, 2, 3, 5)
    band_lfos = []
    for lfo_c in band_lfo_cycles:
        lfo_phi = float(rng.uniform(0.0, 2.0 * math.pi))
        lfo = 0.72 + 0.28 * np.sin((lfo_c * w0) * t + lfo_phi)
        band_lfos.append(lfo)

    num_partials = 160
    # 覆盖 38 Hz ~ 620 Hz 的密集谐波噪声带
    log_freqs = np.geomspace(38.0, 620.0, num_partials)
    used_k = set()
    noise_acc = [np.zeros(n, dtype=np.float64) for _ in band_lfos]

    for idx, f_target in enumerate(log_freqs):
        k = int(round(f_target * DURATION_SEC))
        while k in used_k:
            k += 1
        used_k.add(k)
        freq = float(k) / DURATION_SEC

        # 粉红/棕红噪声谱倾角 + 双共振峰（~96 Hz 与 ~215 Hz，模拟吸积腔体与事件视界回响）
        rolloff = (55.0 / max(freq, 35.0)) ** 0.92
        hi_damp = 1.0 / (1.0 + (freq / 340.0) ** 2.4)
        lo_guard = 1.0 - math.exp(-((freq / 36.0) ** 3.0))
        formant1 = 1.0 + 0.75 * math.exp(-(((freq - 96.0) / 38.0) ** 2.0))
        formant2 = 1.0 + 0.55 * math.exp(-(((freq - 215.0) / 68.0) ** 2.0))
        amp = 0.085 * rolloff * hi_damp * lo_guard * formant1 * formant2
        amp *= float(rng.uniform(0.75, 1.25))

        phi = float(rng.uniform(0.0, 2.0 * math.pi))
        band_idx = idx % len(band_lfos)
        noise_acc[band_idx] += amp * np.sin((k * w0) * t + phi)

    for band_sig, lfo in zip(noise_acc, band_lfos):
        y += band_sig * lfo

    # 3. 幽微的相对论弯曲高次泛音（空灵虚空回响，音量克制且缓慢呼吸，久听不刺耳）
    shimmer_specs = [
        (2796, 0.032, 2),   # ~233.0 Hz
        (2801, 0.028, 3),   # ~233.4 Hz 微拍频
        (3522, 0.024, 1),   # ~293.5 Hz
        (4188, 0.020, 2),   # ~349.0 Hz
        (5592, 0.014, 3),   # ~466.0 Hz
        (6648, 0.009, 2),   # ~554.0 Hz
    ]
    for cycles, amp, env_cyc in shimmer_specs:
        phi = float(rng.uniform(0.0, 2.0 * math.pi))
        env_phi = float(rng.uniform(0.0, 2.0 * math.pi))
        swell = (0.5 + 0.5 * np.sin((env_cyc * w0) * t + env_phi)) ** 1.8
        y += amp * swell * np.sin((cycles * w0) * t + phi)

    # 4. 整体缓慢引力呼吸包络（与视觉端多谐波呼吸呼应）
    master_env = (
        0.87
        + 0.07 * np.sin((2 * w0) * t)
        + 0.04 * np.sin((3 * w0) * t + 1.1)
        + 0.02 * np.sin((5 * w0) * t + 2.3)
    )
    y = y * master_env

    # 去直流偏移 + 温和磁带式软饱和 + 峰值归一化（-2.2 dBFS，保留饱满动态且不削波）
    y = y - float(np.mean(y))
    peak = float(np.max(np.abs(y)))
    if peak > 1e-9:
        y = y / peak
    y = np.tanh(y * 1.18)
    y = y / float(np.max(np.abs(y))) * 0.78
    return y


def _write_wav(path, samples):
    import numpy as np

    pcm = np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _encode_ogg(wav_path, ogg_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法编码 OGG Vorbis")
    ogg_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(wav_path),
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-c:a",
        "libvorbis",
        "-q:a",
        "5",
        str(ogg_path),
    ]
    subprocess.run(cmd, check=True)


def _check_ogg(ogg_path):
    if not ogg_path.is_file():
        print("MISSING: %s" % ogg_path)
        return 1
    data = ogg_path.read_bytes()
    if len(data) < 4096 or not data.startswith(b"OggS"):
        print("INVALID OGG: %s (%d bytes)" % (ogg_path, len(data)))
        return 1
    print("Singularity sound OK: %s (%d bytes)" % (ogg_path.relative_to(ROOT), len(data)))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="仅校验生成的 OGG 文件是否存在且有效")
    args = parser.parse_args()
    if args.check:
        return _check_ogg(OUT_OGG)

    samples = _synthesize_samples()
    # 验证理论首尾连续性
    seam_diff = abs(float(samples[-1]) - float(samples[0]))
    rms = math.sqrt(float((samples * samples).mean()))
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = Path(tmpdir) / "singularity_hum.wav"
        _write_wav(wav_path, samples)
        _encode_ogg(wav_path, OUT_OGG)

    size_kb = os.path.getsize(str(OUT_OGG)) / 1024.0
    print(
        "Generated %s (%.1f KB, %.1fs mono %dHz, RMS=%.3f, seam_diff=%.6f)"
        % (OUT_OGG.relative_to(ROOT), size_kb, DURATION_SEC, SAMPLE_RATE, rms, seam_diff)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
