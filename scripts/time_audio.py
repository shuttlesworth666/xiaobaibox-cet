"""Create local word timestamps for alignment with the printed listening transcripts."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

from faster_whisper import BatchedInferencePipeline, WhisperModel

from extract_cet import sources


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    model = WhisperModel(args.model, device=args.device, compute_type="int8_float16" if args.device == "cuda" else "int8", cpu_threads=args.threads)
    for paper, kind, source in sources(args.source):
        if kind != "audio":
            continue
        out = args.cache / f"{paper}-words.json"
        if out.is_file() and out.stat().st_mtime >= source.stat().st_mtime:
            continue
        print("Aligning source MP3:", paper, flush=True)
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(source), "-f", "f32le",
                                       "-ac", "1", "-ar", "16000", "-"])
        audio = np.frombuffer(pcm, dtype="<f4")
        options = {"language": "en", "beam_size": 1, "word_timestamps": True, "vad_filter": True}
        recognizer = model
        if args.device == "cuda":
            recognizer = BatchedInferencePipeline(model)
            options["batch_size"] = 12
        segments, _ = recognizer.transcribe(audio, **options)
        words = [[round(w.start, 2), round(w.end, 2), w.word] for seg in segments for w in seg.words]
        temporary = out.with_suffix(".tmp")
        temporary.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
        temporary.replace(out)
        print(paper, len(words), "words", flush=True)
