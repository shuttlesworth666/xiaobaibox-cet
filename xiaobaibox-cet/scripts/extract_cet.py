"""Extract CET source pages to a reusable cache, applying local OCR where needed."""
import argparse
import asyncio
import concurrent.futures
import json
from pathlib import Path
import re
import unicodedata

import pymupdf


def sources(root):
    for level in sorted(root.iterdir()):
        if level.name not in {"cet4", "cet6"}:
            continue
        for batch in sorted(level.iterdir()):
            date = re.match(r"(20\d{2})年(\d{2})月", batch.name)
            if not date:
                continue
            for path in sorted(batch.rglob("*")):
                number = re.search(r"第([123])套|([12])音频", path.name)
                if not number or path.suffix.lower() not in {".pdf", ".mp3"}:
                    continue
                kind = "audio" if path.suffix.lower() == ".mp3" else (
                    "key" if re.search("解析|详解", path.name) else "exam"
                )
                yield f"{level.name}-{date[1]}-{date[2]}-set{number[1] or number[2]}", kind, path


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return re.sub(r"[ \t]+", " ", text).strip()


def windows_page(page, engine, zoom):
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    writer = DataWriter()
    writer.write_bytes(pixmap.samples)
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.GRAY8,
                                                     pixmap.width, pixmap.height, BitmapAlphaMode.IGNORE)
    async def recognize():
        return await engine.recognize_async(bitmap)

    content = asyncio.run(recognize())
    lines = []
    for line in content.lines:
        if not line.words:
            continue
        group = []
        previous_edge = None
        for word in line.words:
            box = word.bounding_rect
            if group and box.x - previous_edge > 2.2 * box.height:
                lines.append(ocr_words(group, zoom))
                group = []
            group.append(word)
            previous_edge = box.x + box.width
        lines.append(ocr_words(group, zoom))
    return lines


def ocr_words(words, zoom):
    boxes = [word.bounding_rect for word in words]
    text = normalize(" ".join(word.text for word in words))
    return [min(b.x for b in boxes)/zoom, min(b.y for b in boxes)/zoom,
            max(b.x+b.width for b in boxes)/zoom, max(b.y+b.height for b in boxes)/zoom, text]


def extract(job):
    paper, kind, path, cache, backend = job
    target = cache / f"{paper}-{kind}.json"
    if target.exists() and target.stat().st_mtime >= path.stat().st_mtime:
        return
    import cv2
    cv2.setNumThreads(1)
    from rapidocr_onnxruntime import RapidOCR, utils
    from onnxruntime import SessionOptions

    def session_options():
        options = SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        return options

    utils.SessionOptions = session_options

    pages = []
    ocr = None
    with pymupdf.open(path) as doc:
        for page in doc:
            lines = []
            for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
                for line in block.get("lines", []):
                    text = normalize("".join(span["text"] for span in line["spans"]))
                    if text:
                        lines.append([*map(float, line["bbox"]), text])
            scanned = sum(len(line[4]) for line in lines) < 200
            if scanned and backend == "windows":
                if ocr is None:
                    from winrt.windows.media.ocr import OcrEngine
                    ocr = OcrEngine.try_create_from_user_profile_languages()
                    if ocr is None:
                        raise RuntimeError("Windows OCR language unavailable")
                lines = windows_page(page, ocr, 2.2)
            elif scanned:
                if ocr is None:
                    model_dir = utils.root_dir / "models"
                    if backend == "cuda":
                        from onnxruntime import get_available_providers
                        if "CUDAExecutionProvider" not in get_available_providers():
                            raise RuntimeError("CUDAExecutionProvider unavailable")
                        ocr = RapidOCR(use_angle_cls=False, det_use_cuda=True,
                            det_model_path=str(model_dir / "ch_PP-OCRv3_det_infer.onnx"))
                        ocr.text_recognizer.session = utils.OrtInferSession({
                            "model_path": str(model_dir / "ch_PP-OCRv3_rec_infer.onnx"), "use_cuda": True})
                        if "CUDAExecutionProvider" not in ocr.text_recognizer.session.session.get_providers():
                            raise RuntimeError("CUDA OCR could not initialize")
                    else:
                        ocr = RapidOCR(use_angle_cls=False)
                zoom = 1.85
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                recognized, _ = ocr(pixmap.tobytes("png"), use_cls=False)
                lines = [
                    [min(p[0] for p in box) / zoom, min(p[1] for p in box) / zoom,
                     max(p[0] for p in box) / zoom, max(p[1] for p in box) / zoom, normalize(text)]
                    for box, text, score in (recognized or []) if float(score) >= .48 and text.strip()
                ]
            pages.append({"width": page.rect.width, "height": page.rect.height,
                          "ocr": scanned, "lines": lines})
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)
    print(paper, kind, len(pages), "OCR pages:", sum(p["ocr"] for p in pages), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--kind", choices=["exam", "key"])
    parser.add_argument("--ocr", choices=["cpu", "cuda", "windows"], default="cpu")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    jobs = [(paper, kind, path, args.cache, args.ocr) for paper, kind, path in sources(args.source)
            if kind != "audio" and (not args.kind or kind == args.kind)]
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(extract, jobs))
