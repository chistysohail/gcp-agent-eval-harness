#!/usr/bin/env python3
"""Generate ElevenLabs TTS voiceovers for each scene in video_factory/scenes.json.

Enforces ELEVENLABS_VOICE_ID=SDiUoJLtpYzqcRzraPV1 and reuses the tuned ElevenLabs
voice_settings fallback (stability=0.38, similarity_boost=0.75, style=0.25,
use_speaker_boost=True). Expects ELEVENLABS_API_KEY in the environment
(e.g. via `set -a; source /home/db/.config/elevenlabs.env; set +a`).
Never prints secret values. Skips existing non-empty scene*.mp3 files.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENES_PATH = REPO_ROOT / "video_factory" / "scenes.json"
DEFAULT_MODEL_ID = "eleven_multilingual_v2"
API_BASE = "https://api.elevenlabs.io/v1/text-to-speech"
REQUIRED_VOICE_ID = "SDiUoJLtpYzqcRzraPV1"
DEFAULT_VOICE_SETTINGS: dict[str, Any] = {
    "stability": 0.38,
    "similarity_boost": 0.75,
    "style": 0.25,
    "use_speaker_boost": True,
}


def ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def load_scenes(scenes_path: Path = SCENES_PATH) -> dict[str, Any]:
    return json.loads(scenes_path.read_text(encoding="utf-8"))


def should_skip_audio(audio_path: Path) -> bool:
    return audio_path.exists() and audio_path.stat().st_size > 0


def resolve_voice_id() -> str:
    """Enforce ELEVENLABS_VOICE_ID=SDiUoJLtpYzqcRzraPV1."""
    env_voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if env_voice_id and env_voice_id != REQUIRED_VOICE_ID:
        raise RuntimeError(
            "ELEVENLABS_VOICE_ID mismatch: this pipeline requires the configured tutorial voice ID."
        )
    os.environ["ELEVENLABS_VOICE_ID"] = REQUIRED_VOICE_ID
    return REQUIRED_VOICE_ID


def resolve_voice_settings(scene: dict[str, Any]) -> dict[str, Any]:
    """Return merged ElevenLabs voice_settings for a scene with fallback defaults."""
    settings = dict(DEFAULT_VOICE_SETTINGS)
    override = scene.get("voice_settings")
    if isinstance(override, dict):
        for key, value in override.items():
            if value is not None:
                settings[key] = value
    return settings


def synthesize_scene(
    text: str,
    out_path: Path,
    api_key: str,
    voice_id: str = REQUIRED_VOICE_ID,
    model_id: str = DEFAULT_MODEL_ID,
    voice_settings: dict[str, Any] | None = None,
    timeout: float = 120.0,
) -> int:
    """Call ElevenLabs TTS API and atomically write MP3 bytes to out_path."""
    if voice_id != REQUIRED_VOICE_ID:
        raise ValueError("Refusing synthesis with non-enforced ELEVENLABS_VOICE_ID.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"{API_BASE}/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    merged_settings = dict(DEFAULT_VOICE_SETTINGS)
    if voice_settings:
        for key, value in voice_settings.items():
            if value is not None:
                merged_settings[key] = value
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": merged_settings,
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code != 200:
            # Never log headers, URL (contains voice_id), or API keys
            raise RuntimeError(
                f"ElevenLabs TTS request failed with HTTP {resp.status_code}: {resp.text[:300]}"
            )
        audio_bytes = resp.content
        if not audio_bytes:
            raise RuntimeError("ElevenLabs TTS returned empty audio payload")

    tmp_path = out_path.with_suffix(".mp3.tmp")
    tmp_path.write_bytes(audio_bytes)
    tmp_path.replace(out_path)
    return len(audio_bytes)


def generate_all(
    scenes_path: Path = SCENES_PATH,
    repo_root: Path = REPO_ROOT,
    out_dir: Path | None = None,
) -> list[dict[str, Any]]:
    config = load_scenes(scenes_path)
    scenes = config["scenes"]

    voice_id = resolve_voice_id()
    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    model_id = os.environ.get("ELEVENLABS_MODEL_ID", DEFAULT_MODEL_ID).strip() or DEFAULT_MODEL_ID

    results: list[dict[str, Any]] = []
    for scene in scenes:
        scene_id = scene["id"]
        if out_dir is not None:
            audio_path = Path(out_dir) / Path(scene["audio_file"]).name
        else:
            audio_path = repo_root / scene["audio_file"]
        if should_skip_audio(audio_path):
            size = audio_path.stat().st_size
            dur = ffprobe_duration(audio_path)
            print(f"[SKIP] scene{scene_id}: {audio_path.name} exists ({size:,} bytes, {dur:.3f}s)")
            results.append(
                {"id": scene_id, "path": str(audio_path), "skipped": True, "size": size, "duration": dur}
            )
            continue

        if not api_key:
            raise RuntimeError(
                "Missing ELEVENLABS_API_KEY in environment. "
                "Source /home/db/.config/elevenlabs.env before running."
            )

        narration = scene["narration"].strip()
        voice_settings = resolve_voice_settings(scene)
        print(
            f"[TTS ] scene{scene_id}: generating ({len(narration)} chars, model={model_id}, "
            f"stability={voice_settings['stability']}, style={voice_settings['style']})..."
        )
        size = synthesize_scene(
            text=narration,
            out_path=audio_path,
            api_key=api_key,
            voice_id=voice_id,
            model_id=model_id,
            voice_settings=voice_settings,
        )
        dur = ffprobe_duration(audio_path)
        print(f"[OK  ] scene{scene_id}: wrote {audio_path.name} ({size:,} bytes, {dur:.3f}s)")
        results.append(
            {"id": scene_id, "path": str(audio_path), "skipped": False, "size": size, "duration": dur}
        )

    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate ElevenLabs TTS voiceovers for video_factory/scenes.json."
    )
    parser.add_argument(
        "--scenes",
        type=Path,
        default=SCENES_PATH,
        help="Path to scenes.json (default: video_factory/scenes.json).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional output directory for generated scene*.mp3 files.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    results = generate_all(scenes_path=args.scenes, out_dir=args.out_dir)
    total_dur = sum(r["duration"] for r in results)
    print(f"\n[DONE] Generated/verified {len(results)} audio clips (total {total_dur:.3f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
