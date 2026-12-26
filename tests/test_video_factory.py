"""Unit tests for video_factory scripts and scenes.json integrity."""

from __future__ import annotations

from pathlib import Path

import pytest

from video_factory import build_voiced_video, generate_tts


def test_scenes_json_has_five_required_scenes() -> None:
    cfg = generate_tts.load_scenes()
    scenes = cfg["scenes"]
    assert len(scenes) == 5
    assert [s["id"] for s in scenes] == [1, 2, 3, 4, 5]
    assert cfg["resolution"] == [1920, 1080]
    assert cfg["fps"] == 30
    assert cfg["output_video"] == "video_factory/output/gcp_agent_eval_harness_voiced.mp4"
    assert cfg["output_srt"] == "video_factory/output/gcp_agent_eval_harness_voiced.srt"
    for s in scenes:
        assert len(s["narration"].strip()) > 100
        assert len(s["cues"]) >= 4


def test_generate_tts_enforces_required_voice_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    assert generate_tts.resolve_voice_id() == "SDiUoJLtpYzqcRzraPV1"

    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "SDiUoJLtpYzqcRzraPV1")
    assert generate_tts.resolve_voice_id() == "SDiUoJLtpYzqcRzraPV1"

    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "wrong-voice-id")
    with pytest.raises(RuntimeError, match="ELEVENLABS_VOICE_ID mismatch"):
        generate_tts.resolve_voice_id()


def test_voice_settings_fallback_defaults() -> None:
    resolved = generate_tts.resolve_voice_settings({})
    assert resolved == {
        "stability": 0.38,
        "similarity_boost": 0.75,
        "style": 0.25,
        "use_speaker_boost": True,
    }


def test_srt_cue_allocation_and_formatting(tmp_path: Path) -> None:
    assert build_voiced_video.format_srt_ts(65.125) == "00:01:05,125"
    out_srt = tmp_path / "test.srt"
    scenes = [
        {"id": 1, "narration": "First scene.", "cues": ["Cue one.", "Cue two."]},
        {"id": 2, "narration": "Second scene.", "cues": ["Cue three."]},
    ]
    count = build_voiced_video.build_srt(scenes, [10.0, 5.0], out_srt)
    assert count == 3
    content = out_srt.read_text(encoding="utf-8")
    assert "00:00:00,000 -->" in content
    assert "Cue three." in content
