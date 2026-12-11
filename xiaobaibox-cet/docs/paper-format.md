# 题库格式与批量导入

## 试卷索引

`data/papers/index.json` 是数组。每项包含 `id`（唯一标识）、`year`（日期分组显示文字）、`label`（可见试卷名称）、`level`（`cet4` 或 `cet6`）、`file`（试卷 JSON 路径）和 `audio`（录音路径）。文件路径以应用根目录为基准，例如 `data/papers/cet4-demo-set1.json` 或 `audio/cet4-example-set1.mp3`。无录音的原创文字示例使用 `"audio": ""`。

## 试卷字段

| 字段 | 内容 |
| --- | --- |
| `meta` | 试卷标识、级别、名称、音频时长、客观题总数、音频相对路径。`id` 和 `level` 与索引一致。 |
| `writing` | 作文题目、指引及参考范文。 |
| `listening.sections[].groups[]` | 分节及分组。每组包含 `start`、`end`、`transcript` 和 `questions`。听力选项在题面显示，题干用于核对。 |
| `readingA` | 选词填空正文、段落译文、A–O 十五个备选词和第 26–35 题。正文用 `{{26}}` 等标出空格。 |
| `readingB` | 段落匹配正文、段落译文和第 36–45 题。 |
| `readingC` | 两篇仔细阅读及段落译文，对应第 46–55 题。 |
| `translation` | 翻译原文与参考译文。 |

客观题题号用 `num`，作答依据以 `answer` 和 `explanation` 提供。选择题选项以 `A) ` 到 `D) ` 开头。听力共 25 题，按三个分节依次安排。四级分节题数为 7、8、10，六级为 8、7、10。

听力原文每行包含 `en`、`zh` 和 `t`。时间戳单位为秒，以整段录音的开始位置为零点。分组用 `start` 和 `end` 标记边界。纯文字示例在 `meta` 中设 `demo: true`、`audioUrl: ""` 和 `audioDuration: 0`，原文时间戳留空为 `null`。字段的完整示例见 [四级试卷](../data/papers/cet4-demo-set1.json) 和 [六级试卷](../data/papers/cet6-demo-set1.json)。

## 批量导入 PDF 和录音

将自己有权使用的材料放在项目以外的目录。提取器识别 `cet4`、`cet6` 两个一级目录，以及 `YYYY年MM月` 开头的批次目录。题卷、解析和录音的文件名包含 `第1套` 等套卷信息。解析文件名还需包含“解析”或“详解”。

```text
materials/
  cet4/
    2025年06月/
      第1套试卷.pdf
      第1套解析.pdf
      第1套录音.mp3
  cet6/
    2025年06月/
      第1套试卷.pdf
      第1套解析.pdf
      第1套录音.mp3
```

批量工具使用 Python 3.10 或更新版本。处理录音时，将 `ffmpeg` 和 `ffprobe` 加入 `PATH`。将下方的 `path/to/materials` 改成材料目录，首次运行听力对齐脚本时会下载模型。

```bash
python -m pip install PyMuPDF rapidocr-onnxruntime==1.2.3 faster-whisper
python scripts/extract_cet.py path/to/materials .cet-cache
python scripts/time_audio.py path/to/materials .cet-cache --model base.en
python scripts/build_cet.py path/to/materials .cet-cache private-release
python scripts/validate_cet.py private-release --report private-release/audit.md
```

先检查校验报告，再对照来源核对 OCR、答案、节次、共用听力和时间戳。验证器覆盖字段、题数和音频等结构检查。使用生成题库预览时，将根目录的 `index.html`、`assets/` 和 `data/dict.json` 按原相对路径复制到 `private-release/`，然后从该目录启动静态服务器。Git 默认忽略 `private-release/` 和 `.cet-cache/`。
