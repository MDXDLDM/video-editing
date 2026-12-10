"""FFmpeg 适配层：读媒体信息、抽音轨。

外部命令的路径不写死：优先 FFmpeg 环境变量（如 FFMPEG_BIN），否则走 PATH。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MediaInfo:
    duration_ms: int
    has_video: bool
    has_audio: bool
    width: int | None = None
    height: int | None = None


def find_tool(name: str) -> str:
    override = os.environ.get(f"{name.upper()}_BIN")
    if override:
        return override
    found = shutil.which(name)
    if not found:
        raise RuntimeError(
            f"找不到 {name}。请装好 FFmpeg 并加入 PATH，或设置环境变量 {name.upper()}_BIN 指向可执行文件。"
        )
    return found


def probe(path: str | Path) -> MediaInfo:
    result = subprocess.run(
        [
            find_tool("ffprobe"),
            "-v", "error",
            "-show_format", "-show_streams",
            "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe 读取失败：{result.stderr.strip() or result.stdout.strip()}")

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_ms = int(round(_duration_seconds(data, video, audio) * 1000))
    return MediaInfo(
        duration_ms=duration_ms,
        has_video=video is not None,
        has_audio=audio is not None,
        width=int(video["width"]) if video and video.get("width") else None,
        height=int(video["height"]) if video and video.get("height") else None,
    )


def extract_audio(source: str | Path, target: str | Path, sample_rate: int = 16000) -> None:
    """抽单声道 16-bit PCM，检测只用这一条音轨。"""
    result = subprocess.run(
        [
            find_tool("ffmpeg"), "-y", "-v", "error",
            "-i", str(source),
            "-vn", "-ac", "1", "-ar", str(sample_rate), "-acodec", "pcm_s16le",
            str(target),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"抽音轨失败：{result.stderr.strip()}")


def _duration_seconds(data: dict, video: dict | None, audio: dict | None) -> float:
    candidates = [
        data.get("format", {}).get("duration"),
        (video or {}).get("duration"),
        (audio or {}).get("duration"),
    ]
    for candidate in candidates:
        try:
            return float(candidate)
        except (TypeError, ValueError):
            continue
    return 0.0
