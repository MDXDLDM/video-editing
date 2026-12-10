"""口播停顿精剪 CLI：规则自动 + 人工确认。

    python cut.py plan   input.mp4              # 只分析，产出 EDL 和可读报告
    python cut.py render input.mp4 out.edl.json # 按 EDL 渲染成片
    python cut.py run    input.mp4              # 分析 + 渲染一条命令跑完

确认方式：先 plan 看报告里的编号，不满意就 --reject 2,4 剔掉几条再重跑。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from core.detect import Detection, detect_silences, load_wav
from core.edl import EditList
from core.plan import (
    ACCEPTED,
    REJECTED,
    EditSuggestion,
    TightenParams,
    format_report,
    mark_state,
    propose_cuts,
    to_edit_list,
)
from core.probe import extract_audio, probe
from core.render import RenderOptions, render


def analyze(
    input_path: Path,
    *,
    intensity: float = 0.5,
    min_gap_s: float = 0.3,
    reject: str | None = None,
) -> tuple[EditList, Detection, list[EditSuggestion], int]:
    info = probe(input_path)
    if not info.has_audio:
        raise RuntimeError(f"素材没有音轨，无法检测停顿：{input_path}")

    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "audio.wav"
        extract_audio(input_path, wav_path)
        samples, sample_rate = load_wav(wav_path)

    detection = detect_silences(samples, sample_rate)
    params = TightenParams(intensity=intensity, min_gap_ms=int(round(min_gap_s * 1000)))
    suggestions = propose_cuts(detection.silences, info.duration_ms, params)

    reviewed = mark_state(suggestions, ACCEPTED)
    reviewed = mark_state(reviewed, REJECTED, ids=_reject_ids(suggestions, reject))
    return to_edit_list(reviewed), detection, reviewed, info.duration_ms


def _reject_ids(suggestions: list[EditSuggestion], spec: str | None) -> list[str]:
    if not spec:
        return []
    ids: list[str] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            index = int(token)
        except ValueError:
            raise ValueError(f"--reject 只接受编号，收到：{token}") from None
        if not 1 <= index <= len(suggestions):
            raise ValueError(f"--reject 编号 {index} 超出范围（共 {len(suggestions)} 条建议）")
        ids.append(suggestions[index - 1].id)
    return ids


def _default_output(input_path: Path) -> Path:
    return input_path.with_name(f"{input_path.stem}.cut{input_path.suffix}")


def cmd_plan(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    edits, detection, reviewed, source_ms = analyze(
        input_path, intensity=args.intensity, min_gap_s=args.min_gap, reject=args.reject
    )

    print(format_report(source_ms, reviewed, detection))
    output = Path(args.out) if args.out else input_path.with_suffix(".edl.json")
    output.write_text(
        json.dumps(edits.to_dict(source_ms), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nEDL 已写入 {output}")
    print(f'下一步：python cut.py render "{input_path}" "{output}"')
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    document = json.loads(Path(args.edl).read_text(encoding="utf-8"))
    edits = EditList.from_dict(document)
    source_ms = int(document.get("source_duration_ms") or probe(input_path).duration_ms)

    output = Path(args.out) if args.out else _default_output(input_path)
    render(
        input_path,
        edits,
        output,
        source_duration_ms=source_ms,
        options=RenderOptions(crf=args.crf, preset=args.preset, audio_fade_ms=args.fade_ms),
    )
    print(f"成片已写入 {output}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    edits, detection, reviewed, source_ms = analyze(
        input_path, intensity=args.intensity, min_gap_s=args.min_gap, reject=args.reject
    )
    print(format_report(source_ms, reviewed, detection))

    output = Path(args.out) if args.out else _default_output(input_path)
    render(
        input_path,
        edits,
        output,
        source_duration_ms=source_ms,
        options=RenderOptions(crf=args.crf, preset=args.preset, audio_fade_ms=args.fade_ms),
    )
    print(f"成片已写入 {output}")
    return 0


def _add_plan_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--intensity", type=float, default=0.5, help="紧凑度 0（松）…1（紧），默认 0.5")
    parser.add_argument("--min-gap", type=float, default=0.3, help="只剪不短于此秒数的停顿，默认 0.3")
    parser.add_argument("--reject", help="按报告编号剔除建议，如 2,4")


def _add_render_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--crf", type=int, default=18, help="x264 质量，越小越清晰，默认 18")
    parser.add_argument("--preset", default="medium", help="x264 速度档，默认 medium")
    parser.add_argument("--fade-ms", type=int, default=30, help="切点音频淡入淡出毫秒数，默认 30")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cut.py", description="口播停顿自动精剪（规则自动 + 人工确认）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="只分析，产出 EDL 和报告")
    plan.add_argument("input")
    plan.add_argument("-o", "--out", help="EDL 输出路径，默认 <输入名>.edl.json")
    _add_plan_options(plan)
    plan.set_defaults(func=cmd_plan)

    render_cmd = sub.add_parser("render", help="按 EDL 渲染成片")
    render_cmd.add_argument("input")
    render_cmd.add_argument("edl")
    render_cmd.add_argument("-o", "--out", help="成片输出路径，默认 <输入名>.cut.<后缀>")
    _add_render_options(render_cmd)
    render_cmd.set_defaults(func=cmd_render)

    run = sub.add_parser("run", help="分析 + 渲染一条命令跑完")
    run.add_argument("input")
    run.add_argument("-o", "--out")
    _add_plan_options(run)
    _add_render_options(run)
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not Path(args.input).exists():
        print(f"错误：找不到输入文件 {args.input}", file=sys.stderr)
        return 1
    try:
        return args.func(args)
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
