"""按 EDL 渲染成片：一次 filter_complex 重编码，不做关键帧对齐的省转码优化。

切点处理：视频跳切（口播的成熟语言），音频每段头尾各做 30ms 淡入淡出，
消除硬拼的爆音和相位跳变。真要重叠式 crossfade 留到听感验收之后。
"""

from __future__ import annotations

import subprocess
import tempfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .edl import EditList
from .probe import find_tool, probe

_PROGRESS_KEYS = {
    "frame", "fps", "bitrate", "total_size", "out_time_us", "out_time_ms",
    "out_time", "dup_frames", "drop_frames", "speed", "progress",
}


@dataclass(frozen=True)
class RenderOptions:
    crf: int = 18
    preset: str = "medium"
    audio_fade_ms: int = 30


def build_filter_graph(
    segments, has_video: bool, has_audio: bool, audio_fade_ms: int
) -> tuple[str, str | None, str | None]:
    lines: list[str] = []
    for index, segment in enumerate(segments):
        start, end = _sec(segment.start_ms), _sec(segment.end_ms)
        if has_video:
            lines.append(
                f"[0:v:0]trim=start={start}:end={end},setpts=PTS-STARTPTS[v{index}]"
            )
        if has_audio:
            fade = min(audio_fade_ms, segment.duration_ms // 4)
            chain = f"[0:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS"
            if fade > 0:
                chain += (
                    f",afade=t=in:st=0:d={_sec(fade)}"
                    f",afade=t=out:st={_sec(segment.duration_ms - fade)}:d={_sec(fade)}"
                )
            lines.append(f"{chain}[a{index}]")

    count = len(segments)
    if has_video and has_audio:
        joined = "".join(f"[v{i}][a{i}]" for i in range(count))
        lines.append(f"{joined}concat=n={count}:v=1:a=1[v][a]")
        return _join(lines), "v", "a"
    if has_video:
        joined = "".join(f"[v{i}]" for i in range(count))
        lines.append(f"{joined}concat=n={count}:v=1:a=0[v]")
        return _join(lines), "v", None
    joined = "".join(f"[a{i}]" for i in range(count))
    lines.append(f"{joined}concat=n={count}:v=0:a=1[a]")
    return _join(lines), None, "a"


def render(
    source: str | Path,
    edits: EditList,
    output: str | Path,
    *,
    source_duration_ms: int,
    options: RenderOptions | None = None,
) -> Path:
    options = options or RenderOptions()
    output = Path(output)
    segments = edits.keep_segments(source_duration_ms)
    if not segments:
        raise ValueError("EDL 把整段素材都删掉了，没有可渲染的内容")

    info = probe(source)
    if not info.has_video and not info.has_audio:
        raise RuntimeError(f"素材里既没有视频也没有音频：{source}")

    graph, video_label, audio_label = build_filter_graph(
        segments, info.has_video, info.has_audio, options.audio_fade_ms
    )
    expected_ms = edits.output_duration_ms(source_duration_ms)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "filter.txt"
        script.write_text(graph, encoding="utf-8")
        command = _build_command(source, output, script, video_label, audio_label, options)
        _run_with_progress(command, expected_ms)

    if not output.exists():
        raise RuntimeError(f"渲染结束但没有产物：{output}")
    return output


def _build_command(
    source: str | Path,
    output: Path,
    script: Path,
    video_label: str | None,
    audio_label: str | None,
    options: RenderOptions,
) -> list[str]:
    command = [
        find_tool("ffmpeg"), "-y", "-v", "warning",
        "-i", str(source),
        "-filter_complex_script", str(script),
    ]
    if video_label:
        command += ["-map", f"[{video_label}]"]
        command += [
            "-c:v", "libx264",
            "-crf", str(options.crf),
            "-preset", options.preset,
            "-pix_fmt", "yuv420p",
        ]
    if audio_label:
        command += ["-map", f"[{audio_label}]"]
        if video_label is None and output.suffix.lower() == ".wav":
            command += ["-c:a", "pcm_s16le"]
        else:
            command += ["-c:a", "aac", "-b:a", "192k"]
    if output.suffix.lower() in {".mp4", ".mov", ".m4v"}:
        command += ["-movflags", "+faststart"]
    command += ["-progress", "pipe:1", "-nostats", str(output)]
    return command


def _run_with_progress(command: list[str], expected_ms: int) -> None:
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    tail: deque[str] = deque(maxlen=20)
    shown = -1
    assert process.stdout is not None
    for raw in process.stdout:
        line = raw.strip()
        key, equals, value = line.partition("=")
        if equals and key in _PROGRESS_KEYS:
            if key == "out_time_us" and value.isdigit() and expected_ms > 0:
                percent = min(100, int(int(value) / 1000 / expected_ms * 100))
                if percent != shown:
                    print(f"\r渲染 {percent:3d}%", end="", flush=True)
                    shown = percent
            continue
        if line:
            tail.append(line)

    if process.wait() != 0:
        print()
        detail = "\n".join(tail) or "（无输出）"
        raise RuntimeError(f"FFmpeg 渲染失败：\n{detail}")
    if shown >= 0:
        print()
    else:
        print("渲染 100%")


def _sec(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def _join(lines: list[str]) -> str:
    """filtergraph 用 `;` 分隔 filterchain，换行只是空白。"""
    return ";\n".join(lines)
