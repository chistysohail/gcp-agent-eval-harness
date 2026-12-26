#!/usr/bin/env python3
"""Mux scene1..5 audio+video into gcp_agent_eval_harness_voiced.mp4
(30fps H.264 yuv420p, loudnorm AAC 48kHz) and generate gcp_agent_eval_harness_voiced.srt.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENES_PATH = REPO_ROOT / "video_factory" / "scenes.json"
OUT_DIR = REPO_ROOT / "video_factory" / "output"
FPS = 30


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def ffprobe_info(path: Path) -> dict[str, Any]:
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size,bit_rate:stream=codec_type,codec_name,pix_fmt,width,height,r_frame_rate,sample_rate,channels",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    return json.loads(raw)


def ffprobe_duration(path: Path) -> float:
    return float(ffprobe_info(path)["format"]["duration"])


def normalize_audio(src_mp3: Path, dst_m4a: Path) -> float:
    """Clean low rumble and normalize loudness to EBU R128 (-16 LUFS, -1.5 dBTP) AAC 48kHz stereo."""
    run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src_mp3),
            "-af",
            "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(dst_m4a),
        ]
    )
    return ffprobe_duration(dst_m4a)


def fit_video_to_duration(src_mp4: Path, dst_mp4: Path, target_dur: float) -> float:
    """Ensure exact 1920x1080 @ 30fps H.264 yuv420p clip matched/padded to target_dur."""
    src_dur = ffprobe_duration(src_mp4)
    pad_sec = max(0.0, target_dur - src_dur + 0.25)
    vf = (
        f"scale=1920:1080:force_original_aspect_ratio=decrease,"
        f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=#080d1a,"
        f"fps={FPS},setsar=1"
    )
    if pad_sec > 0.01:
        vf += f",tpad=stop_mode=clone:stop_duration={pad_sec:.3f}"

    run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(src_mp4),
            "-vf",
            vf,
            "-t",
            f"{target_dur:.6f}",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "stillimage",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            "-video_track_timescale",
            "30000",
            str(dst_mp4),
        ]
    )
    return ffprobe_duration(dst_mp4)


def mux_scene(video_mp4: Path, audio_m4a: Path, out_mp4: Path, target_dur: float) -> float:
    run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video_mp4),
            "-i",
            str(audio_m4a),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "192k",
            "-t",
            f"{target_dur:.6f}",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    )
    return ffprobe_duration(out_mp4)


def format_srt_ts(sec: float) -> str:
    ms_total = int(round(max(0.0, sec) * 1000))
    hours = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    mins = rem // 60_000
    rem %= 60_000
    secs = rem // 1000
    ms = rem % 1000
    return f"{hours:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def allocate_cue_timings(cues: list[str], duration: float) -> list[tuple[float, float, str]]:
    """Distribute cue timings proportionally by character weight across a scene duration."""
    if not cues:
        return []
    weights = [max(1, len(c.strip())) for c in cues]
    total_weight = sum(weights)
    usable_dur = max(0.2, duration - 0.10)
    result: list[tuple[float, float, str]] = []
    cursor = 0.0
    for i, (cue, w) in enumerate(zip(cues, weights)):
        seg = usable_dur * (w / total_weight)
        start = cursor
        end = usable_dur if i == len(cues) - 1 else cursor + seg
        result.append((start, max(start + 0.1, end - 0.04), cue.strip()))
        cursor = end
    return result


def build_srt(scenes: list[dict[str, Any]], scene_durations: list[float], out_srt: Path) -> int:
    """Generate synchronized SRT subtitles across all scenes."""
    entries: list[str] = []
    idx = 1
    offset = 0.0
    for scene, scene_dur in zip(scenes, scene_durations):
        cues = scene.get("cues") or [scene["narration"]]
        for start, end, text in allocate_cue_timings(cues, scene_dur):
            s_abs = offset + start
            e_abs = offset + min(end, scene_dur - 0.04)
            entries.append(f"{idx}\n{format_srt_ts(s_abs)} --> {format_srt_ts(e_abs)}\n{text}\n")
            idx += 1
        offset += scene_dur

    out_srt.write_text("\n".join(entries), encoding="utf-8")
    print(f"[OK] Wrote {out_srt} ({idx - 1} subtitle cues, spanning {offset:.3f}s)")
    return idx - 1


def main() -> int:
    config = json.loads(SCENES_PATH.read_text(encoding="utf-8"))
    scenes = config["scenes"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Loudnorm + resample each scene audio clip to 48kHz AAC
    norm_audios: list[Path] = []
    audio_durs: list[float] = []
    for scene in scenes:
        sid = scene["id"]
        src_mp3 = REPO_ROOT / scene["audio_file"]
        dst_m4a = OUT_DIR / f"scene{sid}_clean.m4a"
        dur = normalize_audio(src_mp3, dst_m4a)
        norm_audios.append(dst_m4a)
        audio_durs.append(dur)
        print(f"[OK] Normalized {src_mp3.name} -> {dst_m4a.name} ({dur:.3f}s)")

    # 2. Match/pad each scene video to exact normalized audio duration and mux
    voiced_scenes: list[Path] = []
    voiced_durs: list[float] = []
    for scene, norm_a, target_d in zip(scenes, norm_audios, audio_durs):
        sid = scene["id"]
        raw_v = REPO_ROOT / scene["video_file"]
        fitted_v = OUT_DIR / f"scene{sid}_fit.mp4"
        fit_video_to_duration(raw_v, fitted_v, target_d)
        voiced_mp4 = OUT_DIR / f"scene{sid}_voiced.mp4"
        actual_d = mux_scene(fitted_v, norm_a, voiced_mp4, target_d)
        voiced_scenes.append(voiced_mp4)
        voiced_durs.append(actual_d)
        print(f"[OK] Muxed {voiced_mp4.name}: {actual_d:.3f}s (target {target_d:.3f}s)")

    # 3. Concat all voiced scenes with full re-encode for zero A/V drift
    final_mp4 = REPO_ROOT / config.get(
        "output_video", "video_factory/output/gcp_agent_eval_harness_voiced.mp4"
    )
    n = len(voiced_scenes)
    filter_parts = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(n))
    filter_complex = f"{filter_parts}concat=n={n}:v=1:a=1[v][a]"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for vp in voiced_scenes:
        cmd.extend(["-i", str(vp)])
    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "stillimage",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(final_mp4),
        ]
    )
    run(cmd)

    # 4. Generate synchronized SRT
    final_srt = REPO_ROOT / config.get(
        "output_srt", "video_factory/output/gcp_agent_eval_harness_voiced.srt"
    )
    build_srt(scenes, voiced_durs, final_srt)

    # 5. Probe final deliverable and extract 5 visual QA frames
    info = ffprobe_info(final_mp4)
    vstream = next(s for s in info["streams"] if s["codec_type"] == "video")
    astream = next(s for s in info["streams"] if s["codec_type"] == "audio")
    final_dur = float(info["format"]["duration"])
    print("\n=== FINAL VIDEO VERIFICATION ===")
    print(f"File:       {final_mp4}")
    print(
        f"Resolution: {vstream['width']}x{vstream['height']} @ {vstream['r_frame_rate']} fps "
        f"({vstream['codec_name']}, {vstream.get('pix_fmt')})"
    )
    print(f"Audio:      {astream['codec_name']} {astream['sample_rate']}Hz {astream['channels']}ch")
    print(f"Duration:   {final_dur:.3f}s (scene sum={sum(voiced_durs):.3f}s)")
    print(f"Size:       {int(info['format']['size']):,} bytes")

    acc = 0.0
    for i, sdur in enumerate(voiced_durs, start=1):
        sample_ts = acc + min(sdur * 0.45, max(0.5, sdur - 1.0))
        run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-ss",
                f"{sample_ts:.2f}",
                "-i",
                str(final_mp4),
                "-frames:v",
                "1",
                str(OUT_DIR / f"qa_scene{i}.png"),
            ]
        )
        acc += sdur
    print(f"[OK] Extracted {len(voiced_durs)} visual QA frames.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
