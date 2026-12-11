"""Check all source papers, questions, explanations, translations and original audio."""
import argparse
import json
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default


def validate(root, expected=None):
    index = read_json(root / "data/papers/index.json", [])
    findings = []
    audio_count = set()
    audio_results = {}

    def flag(scope, condition, detail, severity="待核对"):
        if not condition:
            findings.append((scope, severity, detail))

    flag("目录", bool(index), "题库索引为空", "错误")
    if expected is not None:
        flag("目录", len(index) == expected, f"索引包含 {len(index)} 套，预期为 {expected} 套", "错误")
    ids = Counter(row.get("id") for row in index)
    flag("目录", all(n == 1 for n in ids.values()), "试卷编号重复", "错误")
    totals = Counter()
    for row in index:
        scope = f"{row.get('level', '?')} {row.get('label', row['id'])}"
        paper_path = root / row["file"]
        paper = read_json(paper_path)
        flag(scope, bool(paper), f"试卷文件不存在 {row['file']}", "错误")
        if not paper:
            continue
        sections = paper["listening"]["sections"]
        meta = paper["meta"]
        flag(scope, meta["id"] == row["id"] and meta["level"] == row["level"], "索引与试卷标识不一致", "错误")
        if meta.get("sourceAudioCodec"):
            totals["transcoded"] += int(row["audio"] not in audio_count)
        if meta.get("listeningSource"):
            flag(scope, meta.get("listeningSourceConfirmed"), "原卷说明只确认与前两套共用听力，需核对选用套卷")
            source_row = next((other for other in index if other["id"] == meta["listeningSource"]), None)
            source_paper = read_json(root / source_row["file"]) if source_row else None
            flag(scope, source_paper and source_paper["listening"] == paper["listening"]
                 and source_paper["meta"]["audioUrl"] == meta["audioUrl"], "共用听力与来源套卷不一致", "错误")
        expected_counts = [7, 8, 10] if row["level"] == "cet4" else [8, 7, 10]
        lengths = [sum(len(g["questions"]) for g in section["groups"]) for section in sections]
        flag(scope, lengths == expected_counts, f"听力 A/B/C 题数 {lengths}，应为 {expected_counts}", "错误")
        audio = meta["audioUrl"]
        text_demo = meta.get("demo") is True and not audio
        if text_demo:
            flag(scope, row["audio"] == "" and meta["audioDuration"] == 0,
                 "纯文字示例的音频索引或时长有误", "错误")
        else:
            flag(scope, audio == row["audio"] and audio.startswith("audio/"), "音频路径与索引不一致或为空", "错误")
            if audio:
                audio_count.add(audio)
            if audio not in audio_results:
                path = root / audio
                verified = False
                if path.is_file() and path.stat().st_size > 0:
                    try:
                        duration = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "format=duration:stream=codec_name", "-of", "csv=p=0", str(path)],
                            text=True, stderr=subprocess.DEVNULL).split()
                        verified = (len(duration) == 2 and duration[0] == "mp3"
                                    and abs(float(duration[1]) - meta["audioDuration"]) < .1)
                    except (OSError, ValueError, subprocess.CalledProcessError):
                        pass
                audio_results[audio] = verified
            flag(scope, audio_results[audio], f"音频缺失、解码失败或时长不符 {audio}", "错误")
        listening = []
        for section in sections:
            flag(scope, bool(section["directions"]), f"{section['id']} 缺少听力指引")
            for group in section["groups"]:
                listening.extend(group["questions"])
                transcript = group["transcript"]
                label = f"{section['id']} / {group['label']}"
                flag(scope, bool(transcript) and all(line["en"] for line in transcript), f"{label} 缺听力原文")
                if transcript:
                    times = [line["t"] for line in transcript if line["t"] is not None]
                    totals["timed"] += len(times)
                    totals["transcript"] += len(transcript)
                    if not text_demo:
                        flag(scope, len(times) == len(transcript), f"{label} 原文时间戳 {len(times)}/{len(transcript)}")
                    if times:
                        start, end = group["start"], group["end"]
                        flag(scope, times == sorted(times) and 0 <= start <= times[0] <= times[-1] < end <= meta["audioDuration"],
                             f"{label} 时间戳顺序或范围错误", "错误")
                    flag(scope, any(line["zh"] for line in transcript), f"{label} 缺听力译文")
        ra, rb, rc = paper["readingA"], paper["readingB"], paper["readingC"]
        expected_blanks = list(range(26, 36))
        blanks = sorted(map(int, re.findall(r"\{\{(\d+)\}\}", " ".join(ra["paragraphs"]))))
        flag(scope, blanks == expected_blanks, f"选词填空题号 {blanks}，应为 26–35", "错误")
        bank = {w["letter"] for w in ra["wordBank"] if w["word"]}
        flag(scope, bank == set("ABCDEFGHIJKLMNO"), f"选词填空词库 {len(bank)}/15", "错误")
        flag(scope, len(ra["translation"]) == len(ra["paragraphs"]) and bool(ra["translation"]), "选词填空段落译文缺失或段数不一致")
        letters = [p["letter"] for p in rb["paragraphs"] if p["en"]]
        flag(scope, len(letters) >= 10 and letters == [chr(65+i) for i in range(len(letters))],
             f"段落匹配段落编号不连续 {''.join(letters)}", "错误")
        flag(scope, all(p["zh"] for p in rb["paragraphs"]), "段落匹配段落译文不完整")
        flag(scope, len(rb["questions"]) == 10, f"段落匹配 {len(rb['questions'])}/10 题", "错误")
        flag(scope, len(rc) == 2 and all(len(p["questions"]) == 5 and p["paragraphs"] for p in rc),
             f"仔细阅读应有 2 篇各 5 题，实际题数 {[len(p['questions']) for p in rc]}", "错误")
        flag(scope, all(p["zh"] for passage in rc for p in passage["paragraphs"]), "仔细阅读段落译文不完整")

        numbered = listening + ra["questions"] + rb["questions"] + [q for passage in rc for q in passage["questions"]]
        totals["questions"] += len(numbered)
        totals["answers"] += sum(bool(q["answer"]) for q in numbered)
        totals["explanations"] += sum(len(q["explanation"]) > 5 for q in numbered)
        counts = Counter(q["num"] for q in numbered)
        flag(scope, counts == Counter(range(1, 56)), f"缺题 {[i for i in range(1, 56) if not counts[i]]}，重复或超范围 {[i for i, n in counts.items() if n != 1 or not 1 <= i <= 55]}", "错误")

        def report_questions(label, chosen, predicate, severity):
            missing = [q["num"] for q in chosen if not predicate(q)]
            flag(scope, not missing, f"{label} {', '.join(map(str,missing))}", severity)

        report_questions("听力题干缺失", listening, lambda q: bool(q["stem"]), "待核对")
        report_questions("段落匹配陈述缺失", rb["questions"], lambda q: bool(q["statement"]), "错误")
        reading_choices = [q for passage in rc for q in passage["questions"]]
        report_questions("仔细阅读题干缺失", reading_choices, lambda q: bool(q["stem"]), "错误")
        report_questions("选择题选项缺失", listening + reading_choices,
            lambda q: len(q["options"]) == 4 and all(re.match(fr"{label}\)\s+\S", text) for label, text in zip("ABCD", q["options"])), "错误")
        report_questions("答案缺失或不合法", numbered,
            lambda q: q["answer"] in (bank if 26 <= q["num"] <= 35 else letters if 36 <= q["num"] <= 45 else {"A", "B", "C", "D"}), "错误")
        report_questions("解析缺失", numbered, lambda q: len(q["explanation"]) > 5, "待核对")
        flag(scope, bool(paper["writing"]["directions"]), "缺写作题目", "错误")
        flag(scope, bool(paper["writing"]["modelEssay"]), "缺参考范文")
        flag(scope, bool(paper["writing"]["analysis"]), "缺写作解析")
        flag(scope, bool(paper["translation"]["source"]), "缺翻译题目", "错误")
        flag(scope, bool(paper["translation"]["highModel"]), "缺翻译参考答案")
    return index, audio_count, findings, totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--expected", type=int)
    args = parser.parse_args()
    index, audio, findings, totals = validate(args.output, args.expected)
    levels = Counter(row["level"] for row in index)
    levels_text = f"四级 {levels['cet4']} 套，六级 {levels['cet6']} 套"
    reuse = []
    for row in index:
        paper = read_json(args.output / row["file"])
        if paper and paper["meta"].get("listeningSource"):
            reuse.append(f"- {row['id']} → {paper['meta']['listeningSource']}")
    errors = sum(severity == "错误" for _, severity, _ in findings)
    report = ["# 四六级题库校验", "", f"索引 **{len(index)} 套**（{levels_text}），引用 **{len(audio)} 个 MP3**。",
              f"客观题 **{totals['questions']} 道**，填入答案 **{totals['answers']} 道**、解析 **{totals['explanations']} 道**。"
              f" 原文对齐 **{totals['timed']}/{totals['transcript']} 句**（含共用套卷）。",
              f"部署音频中 **{totals['transcoded']} 个**源文件实际编码为 AAC，已转为 MP3，原件保留。",
              f"记录 **{errors} 项错误**和 **{len(findings) - errors} 项待核对**。自动校验覆盖结构、必填字段及音频，PDF 抽取文字仍需逐页核对。",
              "", "## 共用听力", "", *(reuse or ["无"]), "", "## 异常明细", ""]
    last_scope = None
    for scope, severity, detail in findings:
        if last_scope != scope:
            report.extend(["", f"### {scope}", ""])
            last_scope = scope
        report.append(f"- **{severity}** · {detail}")
    result = "\n".join(report) + "\n"
    if args.report:
        args.report.write_text(result, encoding="utf-8")
    else:
        print(result)
    print(f"{len(index)} papers, {len(audio)} audio files, {errors} errors, {len(findings)-errors} review items")
    sys.exit(1 if findings else 0)
