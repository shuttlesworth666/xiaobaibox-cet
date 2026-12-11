"""Build static CET papers from local question, explanation and original audio files."""
import argparse
from collections import defaultdict
from copy import deepcopy
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import shutil
import subprocess
from statistics import median

from extract_cet import sources

HAN = r"\u3400-\u9fff"
SECTION = re.compile(r"^Section\s*([ABC])\b", re.I)
QUESTION = re.compile(r"^\s*(\d{1,2})\s*[.、．:,)]\s*(.*)")
OPTION = re.compile(r"(?<![A-Za-z])([A-D])\s*[)）]\s*")
RANGE = re.compile(r"^Questions?\s*([0-9Il]{1,2})\s*(?:to|and|[-–—~])\s*([0-9Il]{1,2})(?=\s|are|is|$)", re.I)
CHOICES = "ABCD"
LISTENING = {
    "cet4": [("新闻报道", "News Report"), ("长对话", "Conversation"), ("听力篇章", "Passage")],
    "cet6": [("长对话", "Conversation"), ("听力篇章", "Passage"), ("讲座/讲话", "Recording")],
}
NUMERAL = ["One", "Two", "Three"]
EMPTY_KEY = {"answer": "", "explanation": ""}
LOOKALIKES = str.maketrans({"А":"A", "В":"B", "С":"C", "О":"O", "І":"I", "Ο":"O", "Α":"A", "Β":"B"})


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def joined(lines):
    value = " ".join((line[4] if isinstance(line, list) else line).strip() for line in lines)
    value = re.sub(r"\s+([.,?!;:])", r"\1", value)
    value = re.sub(fr"(?<=[{HAN}]) +(?=[{HAN}。，、；：！？（）0-9])|(?<=[0-9]) +(?=[{HAN}])", "", value)
    return re.sub(r"\s+", " ", value).strip()


def column_order(items, width):
    output, left, right = [], [], []
    def flush():
        for column in (left, right):
            output.extend(sorted(column, key=lambda row: (row[1],row[0])))
            column.clear()

    for line in sorted(items, key=lambda l: (l[1] + l[3]) / 2):
        x0, _, x1, _, text, _ = line
        if (x0 < width*.46 and x1 > width*.56
            or re.match(r"^(?:Part|Section|Questions|Passage\s*(?:One|Two)|答[案荅]详解|参考译文|全文翻译)", text, re.I)):
            flush()
            output.append(line)
        elif x0 >= width * .49:
            right.append(line)
        else:
            left.append(line)
    flush()
    return output


def page_lines(pages, kind, layout=True):
    lines = []
    for p, page in enumerate(pages):
        items = [l + [p] for l in page["lines"] if
                 0.029 * page["height"] < (l[1] + l[3]) / 2 < 0.979 * page["height"]]
        items = [l for l in items if not re.search(r"^[•■●·]?\s*20\d{2}\s*年\s*\d+\s*月.*真题|^\d{1,2}$|大学英语[四六]级考试.*真题.*套", l[4])
                 or kind == "exam" and re.fullmatch(r"2[6-9]|3[0-5]", l[4])]
        normalized = []
        for line in items:
            text = line[4].translate(LOOKALIKES)
            text = re.sub(r"^([1-5Il])\s*([0-9OolI])(?=\s*[.、:),])",
                          lambda m: (m[1]+m[2]).translate(str.maketrans("OolI","0011")), text)
            if kind == "key":
                text = re.sub(r"^(\d{1,2})(?=【定位】|【考点】)", r"\1. ", joined([text]))
            normalized.append(line[:4]+[text,line[5]])
        items = normalized
        if kind == "key" and not layout and page["ocr"]:
            items = column_order(items, page["width"])
        if layout:
            items.sort(key=lambda l: (l[1] + l[3]) / 2)
            rows = []
            for line in items:
                mid = (line[1] + line[3]) / 2
                if not rows or mid - rows[-1][0] > max(3, (line[3] - line[1]) * .47):
                    rows.append((mid, []))
                rows[-1][1].append(line)
            if kind == "exam":
                items = []
                for _, row in rows:
                    row.sort(key=lambda l: l[0])
                    # Text layers sometimes encode a blank number as its own span.
                    if any(re.fullmatch(r"2[6-9]|3[0-5]", l[4]) for l in row) and len(row) > 1:
                        items.append(row[0][:2] + row[-1][2:4] + [joined(row), p])
                    else:
                        items.extend(row)
            else:
                items = [l for _, row in rows for l in sorted(row, key=lambda l: l[0])]
        lines.extend(items)
    return lines


def boundary(lines, regex, start=0, default=None):
    return next((i for i in range(start, len(lines)) if re.search(regex, lines[i][4], re.I)), default)


def after_directions(lines, end):
    index = boundary(lines, r"^Directions\s*[:：]?", default=0)
    return re.sub(r"^Directions\s*[:：]?\s*", "", joined(lines[index:end]), flags=re.I)


def sections(lines):
    parts = [boundary(lines, fr"^Section\s*{letter}\b") for letter in "ABC"] + [len(lines)]
    if any(i is None for i in parts) or parts != sorted(parts):
        return [[], [], []]
    return [lines[start + 1:end] for start, end in zip(parts, parts[1:])]


def paragraphs(lines):
    if not lines:
        return []
    left = median(sorted(l[0] for l in lines)[:max(1, len(lines) // 2)])
    typical = median(l[3] - l[1] for l in lines)
    groups = [[]]
    for prev, line in zip([None] + lines, lines):
        if prev and line[5] == prev[5] and (line[0] > left + typical * 1.05
            and prev[0] <= left + typical * .6 or line[1] - prev[3] > typical * .75):
            groups.append([])
        groups[-1].append(line)
    return [joined(group) for group in groups if group]


def options_block(lines, low, high):
    starts = [(i, int(m[1]), m[2]) for i, line in enumerate(lines)
              if (m := QUESTION.match(line[4])) and low <= int(m[1]) <= high]
    result = {}
    for (pos, number, stem), end in zip(starts, [s[0] for s in starts[1:]] + [len(lines)]):
        records = [lines[pos][:4] + [stem, lines[pos][5]]] + lines[pos + 1:end]
        stem_parts = []
        cells = defaultdict(list)
        columns = {}
        latest = None
        for line in records:
            text = line[4]
            if SECTION.match(text) or RANGE.match(text) or re.match(r"^(?:Part\s+(?:[IV]+|ID|HL)\b|Translation\b|[•·]?\s*(?:[四六]级\s*)?20\d{2}[^.]*真题)", text, re.I):
                break
            markers = list(OPTION.finditer(text))
            if markers:
                text_before = text[:markers[0].start()].strip()
                if text_before and not cells:
                    stem_parts.append(text_before)
                for idx, marker in enumerate(markers):
                    letter = marker[1]
                    cells[letter].append(text[marker.end():markers[idx+1].start() if idx+1 < len(markers) else None].strip())
                    columns[letter] = line[0]
                    latest = letter
            elif text:
                if latest:
                    letter = min(columns, key=lambda option: abs(line[0] - columns[option]))
                    # Same-column continuations go to the most recently seen option.
                    if abs(columns[latest] - line[0]) < 28:
                        letter = latest
                    cells[letter].append(text)
                else:
                    stem_parts.append(text)
        result[number] = {"num": number, "stem": joined(stem_parts), "options": [
            f"{letter}) {joined(cells[letter])}".rstrip() for letter in CHOICES]}
    return result


def mark_blanks(paragraph_texts):
    passage = "\n".join(paragraph_texts)
    marked = set()
    numbers = r"2[6-9]|3[0-5lI]"
    marked_pattern = re.compile(fr"(?<!\d)[_–—-]+\s*({numbers})\s*[_–—-]*|(?<!\d)({numbers})\s*_+")
    def replace_marked(match):
        number = int((match[1] or match[2]).translate(str.maketrans("lI","11")))
        if number in marked:
            return match[0]
        marked.add(number)
        return " {{" + str(number) + "}} "
    passage = marked_pattern.sub(replace_marked, passage)
    for number in range(26,36):
        if number in marked:
            continue
        prior_markers = [p.end() for p in re.finditer(r"\{\{(\d+)\}\}",passage) if int(p[1]) < number]
        later_markers = [p.start() for p in re.finditer(r"\{\{(\d+)\}\}",passage) if int(p[1]) > number]
        start = max(prior_markers, default=0)
        end = min(later_markers, default=len(passage))
        match = re.search(fr"(?<![\d{{]){number}(?![\d}}])", passage[start:end])
        if match:
            first, last = start+match.start(), start+match.end()
            passage = passage[:first] + " {{" + str(number) + "}} " + passage[last:]
    return [p.strip() for p in passage.splitlines() if p.strip()]


def parse_exam(pages, level):
    lines = page_lines(pages, "exam")
    listening = boundary(lines, r"Listening\s+Comprehension|^Part\s*II\b", default=0)
    reading = boundary(lines, r"Reading\s+Comprehension|^Part\s*III\b", listening+1, len(lines))
    trans = boundary(lines, r"^Translation\b|^Part\s*(?:IV|Ⅳ)\b", reading+1, len(lines))
    writing_lines = lines[:listening]
    if writing_lines and re.match(r"^Part", writing_lines[-1][4], re.I):
        writing_lines = writing_lines[:-1]
    writing_text = after_directions(writing_lines, len(writing_lines))
    starter = re.search(r'[““"]([^”"]+)[”"]', writing_text)
    writing = {"directions": writing_text, "starter": starter[1] if starter else "",
               "analysis": "", "modelEssay": [], "modelTranslation": [], "vocab": []}

    listening_sections = []
    for index, lines_sec in enumerate(sections(lines[listening:reading])):
        labels = LISTENING[level]
        groups = []
        groups_start = [(i, int(m[1].replace("I","1").replace("l","1")), int(m[2].replace("I","1").replace("l","1"))) for i, ln in enumerate(lines_sec)
                        if (m := RANGE.match(ln[4]))]
        for (offset, low, high), end in zip(groups_start, [x[0] for x in groups_start[1:]] + [len(lines_sec)]):
            questions = list(options_block(lines_sec[offset+1:end], low, high).values())
            groups.append({"id": f"list{index + 1}-{len(groups) + 1}",
                           "label": f"{labels[index][1]} {NUMERAL[len(groups)]}",
                           "qRange": f"Questions {low} to {high}", "start": None, "end": None,
                           "transcript": [], "questions": questions})
        step = "list" + "ABC"[index]
        expected = ([1, 8, 16, 26] if level == "cet4" else [1, 9, 16, 26])
        listening_sections.append({"id": step, "stepKey": step, "title": f"Section {'ABC'[index]} · {labels[index][0]}",
                                   "subtitle": f"Questions {expected[index]} to {expected[index+1]-1}",
                                   "directions": after_directions(lines_sec, groups_start[0][0]) if groups_start else "",
                                   "groups": groups})

    a, b, c = sections(lines[reading:trans])
    end_dirs = boundary(a, r"(?:more than once|only once)\.?$", default=-1) + 1
    bank_start = boundary(a, r"^[A-O0]\s*[)）.]\s*[A-Za-z]", end_dirs, len(a))
    bank = {}
    for ln in a[bank_start:]:
        for letter, word in re.findall(r"(?<![A-Za-z])([A-O0])\s*[)）.]\s*([A-Za-z][A-Za-z'’-]*)", ln[4]):
            bank[letter.replace("0", "O")] = word
    read_a_par = mark_blanks(paragraphs(a[end_dirs:bank_start]))
    read_a = {"directions": after_directions(a, end_dirs), "paragraphs": read_a_par, "translation": [],
              "wordBank": [{"letter": letter, "word": word, "pos": "", "meaning": ""} for letter, word in sorted(bank.items())],
              "questions": [{"num": n, "word": "", **EMPTY_KEY} for n in range(26, 36)]}

    first_b = boundary(b, r"^A\s*[)）.]\s*\S", default=len(b))
    statements_b = boundary(b, r"^3[6-9]\s*[.、,)]", first_b, len(b))
    title_b = b[first_b-1][4] if first_b and first_b < len(b) else ""
    read_b_par = []
    for line in b[first_b:statements_b]:
        marker = re.match(r"^([A-Z])\s*[)）.]\s*(.*)", line[4])
        if marker and (not read_b_par or marker[1] > read_b_par[-1]["letter"]):
            read_b_par.append({"letter": marker[1], "en": marker[2], "zh": ""})
        elif read_b_par:
            read_b_par[-1]["en"] = joined([read_b_par[-1]["en"], line[4]])
    read_b_q = []
    for line in b[statements_b:]:
        marker = QUESTION.match(line[4])
        if marker and 36 <= int(marker[1]) <= 45:
            read_b_q.append({"num": int(marker[1]), "statement": marker[2], **EMPTY_KEY})
        elif read_b_q:
            read_b_q[-1]["statement"] = joined([read_b_q[-1]["statement"], line[4]])
    read_b = {"directions": after_directions(b, max(0, first_b - 1)), "title": title_b,
              "paragraphs": read_b_par, "questions": read_b_q}

    passage_starts = [boundary(c, fr"^Passage\s+{word}\b|^Questions?\s*{low}\s*(?:to|[-–])\s*{low+4}", default=len(c))
                      for word, low in [("One", 46), ("Two", 51)]]
    read_c = []
    for idx, (first, last) in enumerate(zip(passage_starts, passage_starts[1:] + [len(c)])):
        lo = 46 + idx * 5
        passage = c[first:last]
        first_q = boundary(passage, fr"^{lo}\s*[.、)]", default=len(passage))
        text_start = 1 if passage else 0
        if len(passage) > 1 and RANGE.match(passage[1][4]):
            text_start += 1
        read_c.append({"id": f"rc{idx+1}", "stepKey": f"rc{idx+1}", "title": f"Section C · Passage {NUMERAL[idx]}",
                       "qRange": f"Questions {lo} to {lo+4}", "directions": after_directions(c, passage_starts[0]),
                       "paragraphs": [{"en": value, "zh": ""} for value in paragraphs(passage[text_start:first_q])],
                       "questions": list(options_block(passage[first_q:], lo, lo+4).values())})

    trans_lines = lines[trans:]
    first_cn = boundary(trans_lines, fr"^[“‘(\"\d]*[{HAN}]", default=len(trans_lines))
    translation = {"directions": after_directions(trans_lines, first_cn),
                   "source": joined(trans_lines[first_cn:]), "highModel": "", "basicModel": "", "notes": []}
    return {"writing": writing, "listening": {"sections": listening_sections}, "readingA": read_a,
            "readingB": read_b, "readingC": read_c, "translation": translation}
ANSWER = re.compile(r"(?:[答荅]案\s*[为是:：]?|正确选项\s*[为是:：]?)[】\]\s]*([A-O01])(?:\s*[)）.。:：]|\s|$)", re.I)
GROUP_NAME = re.compile(r"^(?:News Report|Conversation|Passage|Recording|Talk|Lecture)\s+(?:One|Two|Three|[123])\b", re.I)
CJK = re.compile(f"[{HAN}]")


def question_markers(lines, low, high):
    marks = {}
    previous = low - 1
    for i, line in enumerate(lines):
        match = QUESTION.match(line[4])
        if not match:
            continue
        number = int(match[1])
        if low <= number <= high and number > previous:
            marks[number] = i
            previous = number
    return marks


def translated_reading(lines):
    a, b, c = sections(lines)
    heading = r"全文[翻橎]译|参考译文|全文译文"
    end = r"答案详解|题干译文|^Section|词性分析|^Part|^Passage"
    def paragraphs_after_heading(body):
        start = boundary(body, heading, default=len(body))
        stop = boundary(body, end, start+1, len(body))
        translated = []
        for row in body[start+1:stop]:
            text = row[4]
            if re.search(r"^\d{2}\s*[.、:)]|^[/·•*]|文章结构|重难点单词", text):
                if "重难点单词" in text and CJK.search(text):
                    text = text.split("重难点单词")[0]
                else:
                    continue
            if len(CJK.findall(text)) >= 3:
                row = row[:4] + [re.sub(r"\[\s*\d+\s*\]|\(\d{2}\)", "", text).strip(), row[5]]
                translated.append(row)
        return translated

    translated_a = paragraphs(paragraphs_after_heading(a))
    translated_b = {}
    collected = []
    letter = None
    for row in paragraphs_after_heading(b):
        label = re.match(fr"^([A-Z])\s*[)）.、]\s*([{HAN}“].*)", row[4])
        if label:
            if letter and collected:
                translated_b[letter] = joined(collected)
            letter = label[1]
            collected = [label[2]]
        elif letter:
            collected.append(row[4])
    if letter and collected:
        translated_b[letter] = joined(collected)

    two = boundary(c, r"^Passage\s*(?:Two|2)\b", default=len(c))
    translated_c = [paragraphs(paragraphs_after_heading(c[:two])),
                    paragraphs(paragraphs_after_heading(c[two:]))]
    return translated_a, translated_b, translated_c


def parse_key(pages, third, reviewed):
    lines = page_lines(pages, "key", layout=False)
    listening_start = boundary(lines, r"Listening\s*Comprehension|^Section\s*A|^News Report One", default=len(lines))
    reading_start = boundary(lines, r"Reading\s*Comprehension", default=len(lines))
    listening_start = min(listening_start, reading_start)
    trans_start = boundary(lines, r"^Part\s*(?:IV|[1I]V)\b|^Translation\b|题目分析|翻译原文", reading_start+1, len(lines))
    writing = lines[:listening_start]
    wa = boundary(writing, r"审题思路|写作思路|审题点拨|思路点拨|写作指导|^.{0,5}审题[·•. ]*$", default=-1)
    we = boundary(writing, r"参考范文|高分范文|^范文[:：]?$|范文&译文|参考作文", default=len(writing))
    if we < len(writing) and "译文" in writing[we][4]:
        we = boundary(writing, r"^参考范文|^高分范文|^范文[:：]?$", we+1, we)
    wz = boundary(writing, r"参考译文|参考翻译|范文译文", we+1, len(writing))
    wend = boundary(writing, r"话题词汇|写作模板|亮点词汇|佳句|词汇积累|素材积累|范文点评|拓展|词汇储备", wz+1, len(writing))
    writing_data = {
        "analysis": joined([l for l in writing[wa+1:we] if CJK.search(l[4]) and (l[4].count("/") < 4)]) if 0 <= wa < we else "",
        "modelEssay": paragraphs([l for l in writing[we+1:wz] if len(re.findall(r"[A-Za-z]",l[4])) > 12]),
        "modelTranslation": paragraphs([l for l in writing[wz+1:wend] if CJK.search(l[4]) and l[4].count("/") < 4]),
    }

    answers = {}
    transcript = []
    reading_body = lines[reading_start:trans_start]
    cloze_marks = [(i, int(m[1])) for i, ln in enumerate(reading_body)
                   if (m := re.match(r"^(2[6-9]|3[0-5])[^\w]{0,8}[答荅]案", ln[4]))]
    section_b = boundary(reading_body, r"^Section\s*B|^36\s*[.、)]", default=0)
    cloze_tail = cloze_marks[-1][0] + 1 if cloze_marks else 0
    first_matching_q = boundary(reading_body, r"^36\s*[.、,)]", section_b, len(reading_body))
    last_cloze = min(first_matching_q, max(section_b, cloze_tail))
    if cloze_marks and cloze_tail < first_matching_q:
        last_cloze = min(first_matching_q, max(last_cloze, cloze_tail+16))
    first_passage = boundary(reading_body, r"^Passage\s*(?:One|1)|^46\s*[.、]", last_cloze, len(reading_body))
    segments = [lines[listening_start:reading_start], reading_body[:last_cloze],
                reading_body[last_cloze:first_passage], reading_body[first_passage:]]
    for body, low, high in zip(segments, [1, 26, 36, 46], [25, 35, 45, 55]):
        if low == 1 and third:
            continue
        marks = question_markers(body, low, high)
        if low == 26 and cloze_marks:
            marks = {**marks, **{number: i for i, number in cloze_marks}}
        candidates = []
        explicit = re.compile(r"^([A-O01])\s*[)）.]?\s*[【\[〖]?\s*(?:精析|解析|语法判断|定位|详解|细节|推断|考点|题目分析)", re.I)
        for i, row in enumerate(body):
            marker = explicit.search(row[4])
            match = marker or ANSWER.search(row[4])
            if match and (marker or len(row[4][:match.start()]) < 22 or QUESTION.match(row[4])):
                letter = match[1].upper().translate(str.maketrans({"0": "O", "1": "I"}))
                if low not in {1, 46} or letter in CHOICES:
                    candidates.append((i, letter, match.end() if not marker else 2))
        sorted_marks = sorted(marks.items())
        candidates_by_number = {}
        if len(candidates) == high - low + 1:
            candidates_by_number = dict(zip(range(low, high + 1), candidates))
        else:
            used = set()
            for rank, (number, i) in enumerate(sorted_marks):
                next_mark = sorted_marks[rank+1][1] if rank+1 < len(sorted_marks) else min(len(body), i+45)
                direct = next((c for c in candidates if i <= c[0] < next_mark and c[0]-i < 33), None)
                if direct:
                    candidates_by_number[number] = direct
                    used.add(direct[0])
            for rank, (previous_num, previous_pos) in enumerate([(low-1, -1)] + sorted_marks):
                if rank < len(sorted_marks):
                    next_num, next_pos = sorted_marks[rank]
                else:
                    next_num, next_pos = high+1, len(body)
                start = candidates_by_number.get(previous_num, (previous_pos,))[0]
                available = [candidate for candidate in candidates if start < candidate[0] < next_pos and candidate[0] not in used]
                missing = range(previous_num+1, next_num)
                if len(available) == len(missing):
                    candidates_by_number.update(zip(missing, available))
        if low == 26:
            anchored = [candidate for candidate in candidates if re.search(r"答案\s*为",body[candidate[0]][4])]
            if len(anchored) == 10:
                candidates_by_number = dict(zip(range(26,36),anchored))
        # Editions use different labels for the same answer and explanation fields.
        for rank, (number, start) in enumerate(sorted_marks):
            if number in candidates_by_number:
                candidate_row = body[candidates_by_number[number][0]][4]
                if explicit.search(candidate_row) or re.search(r"答案\s*[为是]", candidate_row):
                    continue
            stop = sorted_marks[rank+1][1] if rank+1 < len(sorted_marks) else min(len(body), start+65)
            excerpt = body[start:stop]
            if not excerpt:
                continue
            question_body = joined(excerpt)
            direct = re.match(r"^\d{1,2}\s*[.、,:)]?\s*([A-O01])\s*[)）.]", question_body, re.I) if low == 26 else None
            cues = [
                r"答案\s*解析\s*([A-O01])\s*[)）.。:：]",
                r"答案\s*(?:为|是|选)\s*([A-O01])\s*(?:[)）.。项,]|$)",
                r"(?:故|因此|可知|所以)?\s*(?:选项|该选项)?\s*([A-O01])\s*(?:选项|项)?\s*(?:(?:为|是)正确(?:答案|选项)|正确(?:[。,.，]|$))",
                r"(?:选项|选题|项)\s*([A-O01])(?=[^。;；]{0,90}?(?:故(?:选项[A-O]为|为)?正确(?:答案|选项)?|故为正确选项|可知该选项为正确答案))",
                r"(?<![A-Za-z])([A-O01])\s*(?:项|\))[^。;；]{0,65}?(?:是[^。;；]{0,20}?(?:同义转述|总结概括)[^。;；]{0,8}?故正确|为正确(?:答案|选项))",
                r"故(?:本题|正确选项)?选\s*([A-O01])\s*[)）.。项,]",
                r"([A-O01])\s*(?:项(?:与(?:对话|录音|原文|短文|讲座|讲话|文章|题干|材料)内容)?(?:相符|符合题意|符合文意|正确|为正确答案)|\)项正确)",
            ]
            plausible = set("ABCDEFGHIJKLMNO" if low in {26,36} else CHOICES)
            for cue in ([direct] if direct else []) + [re.search(expression, question_body, re.I) for expression in cues]:
                if not cue:
                    continue
                answer = cue[1].upper().translate(str.maketrans({"0":"O","1":"I"}))
                if answer not in plausible:
                    continue
                start_expl = boundary(excerpt, r"^\s*(?:解(?:析)?|定(?:位)?|答案\s*解析)(?=[\s:：]*[\u3400-\u9fffA-O])", 1, 0)
                candidates_by_number[number] = (start+start_expl, answer, 0)
                break
        ordered = sorted(candidates_by_number.items(), key=lambda v: v[1][0])
        for rank, (number, (i, answer, end)) in enumerate(ordered):
            next_question = min([j for j in marks.values() if j > i] + [len(body), i+15])
            next_answer = ordered[rank+1][1][0] if rank+1 < len(ordered) else len(body)
            stop = min(next_question, next_answer)
            explanation = joined([body[i][4][end:]] + [
                l for l in body[i+1:stop] if not SECTION.match(l[4]) and not GROUP_NAME.match(l[4])
            ]).strip("。:： ")
            answers[number] = {"answer": answer, "explanation": explanation}
        for number, answer in reviewed.items():
            if not low <= number <= high:
                continue
            entry = answers.setdefault(number, dict(EMPTY_KEY))
            entry["answer"] = answer
            if not entry["explanation"] and number in marks:
                start = marks[number]
                stop = min([position for q, position in sorted_marks if q > number] + [len(body), start+35])
                excerpt = body[start:stop]
                explanation_start = boundary(excerpt, r"^.{0,12}(?:答案解析|答案解|答案为|精析|^解|^定)", default=None)
                if explanation_start is not None:
                    excerpt = excerpt[explanation_start:]
                entry["explanation"] = joined(excerpt).strip()
        for number in range(low, high+1):
            entry = answers.get(number)
            if not entry or len(entry["explanation"]) > 5:
                continue
            start = boundary(body, fr"^{number}\s*[.、:)]\s*(?:【定位】|题干译文|[A-Za-z])", default=None)
            if start is None:
                continue
            stop = next((i for i in range(start+1, min(len(body), start+28))
                         if QUESTION.match(body[i][4]) or GROUP_NAME.match(body[i][4])), min(len(body), start+12))
            excerpt = body[start:stop]
            explanation_start = boundary(excerpt, r"^.{0,12}(?:[答客]案解析|答案解|答案为|精析|^解)", default=None)
            if explanation_start is not None:
                entry["explanation"] = joined(excerpt[explanation_start:])
        if low == 1:
            for number, start in sorted_marks:
                first = body[start][4]
                match = QUESTION.match(first)
                stem = match[2] if match else first
                stem = re.sub(r"^(?:明1hat|明'hat|明That|Wbat)\b", "What", stem)
                zh = CJK.search(stem)
                stem_en = stem[:zh.start()].strip() if zh else stem.strip()
                stem_zh = stem[zh.start():] if zh else ""
                if stem_en and not stem_en.endswith("?"):
                    tail = []
                    for ln in body[start+1:start+5]:
                        text = ln[4]
                        if CJK.search(text) or OPTION.search(text) or QUESTION.match(text) or not text:
                            break
                        tail.append(text)
                        if text.endswith("?"):
                            break
                    stem_en = joined([stem_en, *tail])
                if not stem_zh and start+1 < len(body) and CJK.search(body[start+1][4]) and not OPTION.match(body[start+1][4]):
                    stem_zh = body[start+1][4]
                answers.setdefault(number, dict(EMPTY_KEY)).update(stem=stem_en, stemZh=stem_zh)
            group_anchors = [(i, row[4]) for i, row in enumerate(body) if GROUP_NAME.match(row[4]) or RANGE.match(row[4])]
            for (i, label), stop in zip(group_anchors, [p[0] for p in group_anchors[1:]] + [len(body)]):
                qline = min([j for j in marks.values() if i < j < stop] + [stop])
                qline = min(qline, boundary(body[:stop], r"^答案详解|^Questions?\s*\d+[.、]", i+1, stop))
                english = []
                chinese = []
                for ln in body[i+1:qline]:
                    value = re.sub(r"\[\s*[\dIlJ川 ]{1,7}\s*[\]J]", "", ln[4])
                    if len(re.findall(r"[a-zA-Z]", value)) > 10 and not CJK.search(value):
                        english.append(value)
                    elif len(CJK.findall(value)) >= 6:
                        chinese.append(value)
                text = joined(english)
                clauses = [t.strip() for t in re.split(r"(?<=[?!\.])\s+(?=[A-Z“\"(])|(?=[MW][ :：]+(?:[\[A-Z]))", text) if t.strip()]
                segments_en = []
                for clause in clauses:
                    speaker = re.match(r"^([MW])\s*[:：]\s*", clause)
                    segments_en.append({"t": None, "speaker": speaker[1] if speaker else "",
                                        "en": clause[speaker.end():] if speaker else clause, "zh": ""})
                if segments_en and chinese:
                    segments_en[0]["zh"] = joined(chinese)
                transcript.append((label, segments_en))
    translation_lines = lines[trans_start:]
    first_model = boundary(translation_lines, r"高配版|参考译文|参考翻译|参考答案|参考范文", default=len(translation_lines))
    second_model = boundary(translation_lines, r"低配版|基础版|参考译文[二2]", first_model+1, len(translation_lines))
    def english(body):
        return joined([l for l in body if len(re.findall(r"[A-Za-z]", l[4])) > 17 and len(CJK.findall(l[4])) < 4])
    notes_start = boundary(translation_lines, r"译点精析|译文解析|翻译解析|译文点拨", first_model+1, len(translation_lines))
    high = english(translation_lines[first_model:min(second_model, notes_start)])
    basic = english(translation_lines[second_model:notes_start])
    if not high and basic:
        high, basic = basic, ""
    notes = []
    for i, line in enumerate(translation_lines[:first_model]):
        match = QUESTION.match(line[4])
        if match and CJK.search(match[2]):
            notes.append((i, match[2]))
    translation_data = {
        "highModel": high, "basicModel": basic,
        "notes": [[text, joined(translation_lines[i+1:end])] for (i, text), end in
                  zip(notes, [j for j,_ in notes[1:]] + [first_model])],
    }
    return writing_data, answers, transcript, translation_data, translated_reading(reading_body)


def probe_audio(path):
    result = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name:format=duration", "-of", "json", str(path)], text=True)
    metadata = json.loads(result)
    return metadata["streams"][0]["codec_name"], round(float(metadata["format"]["duration"]), 2)


def tokens(text):
    return re.findall(r"[a-z]+(?:'[a-z]+)?|\d+", text.lower().replace("’", "'"))


def align(groups, words):
    if not words:
        return
    source = []
    dates = []
    for start, end, word in words:
        for token in tokens(word):
            source.append(token)
            dates.append((start, end))
    expected = []
    offsets = []
    for group in groups:
        for line in group["transcript"]:
            start = len(expected)
            expected.extend(tokens(line["en"]))
            offsets.append((line, start, len(expected)))
    found = {}
    for match in SequenceMatcher(None, expected, source, autojunk=False).get_matching_blocks():
        for i in range(match.size):
            found[match.a+i] = match.b+i
    ends = {}
    cursor = -1
    for line, first, last in offsets:
        matching = [found[i] for i in range(first, last) if i in found]
        if matching and len(matching) >= max(1, (last-first)*.54) and matching[0] > cursor:
            line["t"] = dates[matching[0]][0]
            ends[id(line)] = dates[matching[-1]][1]
            cursor = matching[-1]
    for group in groups:
        timed = [l for l in group["transcript"] if l["t"] is not None]
        if timed:
            group["start"] = timed[0]["t"]
            group["end"] = ends[id(timed[-1])]


def fill_paper(paper, key):
    writing, answers, transcripts, translation, translated = key
    paper["writing"].update(writing)
    paper["translation"].update(translation)
    translated_a, translated_b, translated_c = translated
    if len(translated_a) == len(paper["readingA"]["paragraphs"]):
        paper["readingA"]["translation"] = translated_a
    for paragraph in paper["readingB"]["paragraphs"]:
        paragraph["zh"] = translated_b.get(paragraph["letter"], "")
    for passage, translated_passage in zip(paper["readingC"], translated_c):
        if len(translated_passage) == len(passage["paragraphs"]):
            for paragraph, text in zip(passage["paragraphs"], translated_passage):
                paragraph["zh"] = text
    groups = [g for sec in paper["listening"]["sections"] for g in sec["groups"]]
    flat = [q for g in groups for q in g["questions"]]
    for group, (_, lines) in zip(groups, transcripts):
        group["transcript"] = lines
    for q in flat:
        q.update({"stem": "", "stemZh": "", **EMPTY_KEY, **answers.get(q["num"], {})})
    for section in [paper["readingA"], paper["readingB"], *paper["readingC"]]:
        for q in section["questions"]:
            q.update(EMPTY_KEY)
            q.update({k: v for k, v in answers.get(q["num"], {}).items()
                      if k in {"answer", "explanation"}})
    for q in paper["readingA"]["questions"]:
        q["word"] = next((w["word"] for w in paper["readingA"]["wordBank"] if w["letter"] == q["answer"]), "")
    return groups


def build(source, cache, output, fallback=None):
    reviewed = read_json(Path(__file__).with_name("reviewed_answers.json"), {})
    inventory = defaultdict(dict)
    for paper, kind, path in sources(source):
        if kind in inventory[paper]:
            raise ValueError(f"Duplicate {kind}: {paper}")
        inventory[paper][kind] = path

    audio = {}
    papers = {}
    paper_dir = output / "data" / "papers"
    paper_dir.mkdir(parents=True, exist_ok=True)
    audio_dir = output / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    for paper_id, assets in sorted(inventory.items()):
        if "audio" not in assets:
            continue
        path = assets["audio"]
        relative = f"audio/{paper_id}.mp3"
        target = output / relative
        codec, _ = probe_audio(path)
        recopy = not target.exists() or path.stat().st_mtime > target.stat().st_mtime
        if not recopy:
            recopy = probe_audio(target)[0] != "mp3" or (codec == "mp3" and target.stat().st_size != path.stat().st_size)
        if recopy:
            temporary = target.with_suffix(".tmp")
            if codec == "mp3":
                shutil.copy2(path, temporary)
            else:
                subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(path), "-map", "0:a:0",
                    "-c:a", "libmp3lame", "-q:a", "2", "-f", "mp3", str(temporary)], check=True)
                shutil.copystat(path, temporary)
            temporary.replace(target)
        audio[paper_id] = (relative, probe_audio(target)[1], codec)


    for paper_id in sorted(inventory):
        level, year, month, version = paper_id.split("-")
        def extraction(kind):
            name = f"{paper_id}-{kind}.json"
            primary = cache / name
            if primary.is_file() or fallback is None:
                return read_json(primary)
            return read_json(fallback / name)

        exam = extraction("exam")
        key = extraction("key")
        if exam is None:
            print("Missing exam extraction:", paper_id)
            continue
        if key is None:
            print("Missing answer extraction:", paper_id)
        data = parse_exam(exam, level)
        original_notes = joined(page_lines(exam[:1], "exam"))
        if version == "set3":
            # The third booklet omits the entire listening block. Reuse one complete source,
            # keeping the source recording, question order, answer key and timestamps together.
            explicit = re.search(r"与第([一二12])套", original_notes)
            number = 2 if explicit and explicit[1] in {"二","2"} else 1
            source_audio = paper_id[:-1] + str(number)
        else:
            source_audio = paper_id
        relative, duration, codec = audio.get(source_audio, ("", 0, ""))
        if codec and codec != "mp3":
            print(f"{paper_id}: source audio codec {codec}, converted to MP3")
        label = f"{year}年{int(month)}月 · 第{version[-1]}套"
        data["meta"] = {"id": paper_id, "level": level, "title": f"大学英语{'四' if level == 'cet4' else '六'}级真题 · {label}",
                        "shortTitle": label, "audioDuration": duration, "totalQuestions": 55, "audioUrl": relative}
        if codec and codec != "mp3":
            data["meta"]["sourceAudioCodec"] = codec
        reviewed_paper = {int(n): a for n, a in reviewed.get(paper_id, {}).items()}
        parsed_key = parse_key(key, version == "set3", reviewed_paper) if key else ({}, {}, [], {}, ([], {}, []))
        groups = fill_paper(data, parsed_key)
        if version == "set3":
            source_paper = papers.get(source_audio)
            if source_paper:
                data["listening"] = deepcopy(source_paper["listening"])
                data["meta"]["listeningSource"] = source_paper["meta"]["id"]
                data["meta"]["listeningSourceConfirmed"] = bool(explicit)
        else:
            align(groups, read_json(cache / f"{source_audio}-words.json", []))
        papers[paper_id] = data

    index = []
    for paper_id, paper in sorted(papers.items(), key=lambda item: (
        item[0][:4], -int(item[0][5:9]), -int(item[0][10:12]), item[0][-1]
    )):
        meta = paper["meta"]
        file = f"data/papers/{meta['id']}.json"
        index.append({"id": meta["id"], "year": meta["shortTitle"].split(" · ")[0],
                      "label": meta["shortTitle"], "file": file, "audio": meta["audioUrl"], "level": meta["level"]})
        write_json(output / file, paper)
    if index:
        write_json(paper_dir / "index.json", index)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fallback-cache", type=Path)
    args = parser.parse_args()
    build(args.source, args.cache, args.output, args.fallback_cache)
