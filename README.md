# video_cutting · 口播停顿精剪

按「停顿」自动剪掉口播视频里的空白，规则自动 + 人工确认。
核心思路是**先出建议、后出片**：把每条剪切点编号打印成报告，确认无误再渲染，避免一把梭剪废素材。

## 特点

- **自适应静音检测**：不用 FFmpeg 固定阈值的 `silencedetect`，而是取全片能量分布的 P10 当噪声底，阈值 = 噪声底 + 8dB。底噪大的素材也能剪，安静素材不会误伤；动态范围拉不开时整片不剪（宁可少剪）。
- **瞬态尖峰拆分**：碰麦、咀嚼声会把静音段切成干净子段，而不是整段丢掉。
- **听感优先的切点**：每个切口都保留最小停顿和词边界 padding，绝不在元音中间下刀；开场保住第一个字，收尾留住最后一口气。
- **人工确认**：`plan` 只分析，输出可读报告和 EDL；不满意用 `--reject 2,4` 剔掉建议再跑。
- **可复现**：剪辑状态存成 EDL（JSON），渲染只消费 EDL，源文件永远只读。

## 环境要求

- Python 3.10+
- FFmpeg（需要 `ffmpeg` 与 `ffprobe` 在 PATH 中；也可以用环境变量 `FFMPEG_BIN` / `FFPROBE_BIN` 指定路径）
- Python 依赖：

```bash
pip install numpy
```

测试还需要 `pytest`：

```bash
pip install pytest
```

## 使用

```bash
# 1. 只分析：生成报告 + <输入名>.edl.json
python cut.py plan input.mp4

# 2. 看报告里的编号，剔掉不想要的建议再跑
python cut.py plan input.mp4 --reject 2,4

# 3. 按 EDL 渲染成片，默认输出 <输入名>.cut.<后缀>
python cut.py render input.mp4 input.edl.json

# 4. 分析 + 渲染一条命令跑完
python cut.py run input.mp4
```

不带 FFmpeg 也可以先跑纯逻辑演示：

```bash
python demo.py
```

### 常用参数

`plan` / `run`：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--intensity` | `0.5` | 紧凑度，0（松）… 1（紧），只影响保留多少停顿 |
| `--min-gap` | `0.3` | 只剪不短于此秒数的停顿 |
| `--reject` | 空 | 按报告编号剔除建议，如 `2,4` |

`render` / `run`：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--crf` | `18` | x264 质量，越小越清晰 |
| `--preset` | `medium` | x264 速度档 |
| `--fade-ms` | `30` | 切点音频淡入淡出毫秒数，用于消除爆音 |

`-o/--out` 可指定输出路径。

## 工作流程

```
素材 → ffprobe 读信息 → ffmpeg 抽 16kHz 单声道 WAV
     → 能量 VAD 找静音区间 → 停顿分析生成建议
     → 人工确认（接受/剔除）→ EditList（EDL）
     → ffmpeg filter_complex 一次重编码出片
```

- `core/detect.py`：能量 VAD，自适应噪声底 + 动态范围守卫 + 尖峰拆分
- `core/plan.py`：静音区间 → 可审阅的切口建议（纯函数）
- `core/edl.py`：剪辑状态模型，时间统一用整数毫秒，`cuts` 是唯一真相源
- `core/probe.py`：FFmpeg 适配层，读媒体信息、抽音轨
- `core/render.py`：按 EDL 生成 filtergraph，视频跳切 + 音频淡入淡出

## 测试

```bash
pytest
```

## EDL 格式

```json
{
  "version": 1,
  "source_duration_ms": 120000,
  "cuts": [
    { "start_ms": 3200, "end_ms": 4100 }
  ]
}
```

`cuts` 是源时间轴上的半开区间 `[start_ms, end_ms)`，即要删掉的部分。
