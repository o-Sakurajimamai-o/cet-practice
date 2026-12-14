"""离线生成四六级听力逐句（按发言轮次）时间戳索引。

利用 faster-whisper 词级时间戳 + 已有篇目起点（cet4/cet6ListeningCues.json）
+ 原文单调序列对齐，生成极小的逐段 [start, end] JSON 供前端单段播放。

用法示例:
    python scripts/align_listening_lines.py --exam cet6 --limit 2 --model base.en
    python scripts/align_listening_lines.py --exam all --model base.en
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import difflib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "cet6.db"
AUDIO_ROOT = ROOT / "resources"
FRONTEND_SRC = ROOT / "frontend" / "src"

WORD_RE = re.compile(r"[a-z0-9']+")


def _add_nvidia_dll_dirs() -> None:
    """Ensure pip-installed nvidia-cublas / nvidia-cudnn DLLs are discoverable on Windows."""
    if os.name != "nt":
        return
    import site

    paths: list[Path] = []
    for sp in site.getsitepackages():
        nvidia = Path(sp) / "nvidia"
        if nvidia.is_dir():
            for bin_dir in nvidia.glob("*/bin"):
                if bin_dir.is_dir():
                    paths.append(bin_dir)
    if paths:
        os.environ["PATH"] = os.pathsep.join(str(p) for p in paths) + os.pathsep + os.environ.get("PATH", "")
        for p in paths:
            try:
                os.add_dll_directory(str(p))
            except OSError:
                pass


def norm_words(text: str) -> list[str]:
    text = text.replace("\u2019", "'").replace("\u2018", "'").lower()
    raw = WORD_RE.findall(text)
    out: list[str] = []
    for w in raw:
        w = w.strip("'")
        if w:
            out.append(w)
    return out


def load_whisper_model(model_name: str, device: str, compute_type: str, cpu_threads: int = 4):
    _add_nvidia_dll_dirs()
    from faster_whisper import WhisperModel

    try:
        return WhisperModel(model_name, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
    except Exception as exc:
        if device == "cuda":
            print(f"[warn] CUDA init failed ({exc}), falling back to CPU int8", file=sys.stderr)
            return WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads)
        raise


_WORKER_MODEL = None


def _init_worker(model_name: str, device: str, compute_type: str, cpu_threads: int) -> None:
    global _WORKER_MODEL
    _WORKER_MODEL = load_whisper_model(model_name, device, compute_type, cpu_threads=cpu_threads)


def _worker_transcribe_one(args_tuple: tuple[str, str, str]) -> tuple[str, float, int, float]:
    paper_key, audio_str, cache_str = args_tuple
    t0 = time.time()
    dur, words = transcribe_words(_WORKER_MODEL, Path(audio_str), Path(cache_str))
    return paper_key, dur, len(words), time.time() - t0


def _decode_audio_ffmpeg(audio_path: Path, sr: int = 16000):
    import subprocess
    import numpy as np

    proc = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-threads", "1", "-i", str(audio_path),
            "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", str(sr), "-",
        ],
        capture_output=True,
        check=True,
    )
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def transcribe_words(model, audio_path: Path, cache_path: Path | None) -> tuple[float, list[tuple[str, float, float]]]:
    if cache_path and cache_path.is_file():
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return float(data["duration"]), [(w[0], float(w[1]), float(w[2])) for w in data["words"]]

    audio_np = _decode_audio_ffmpeg(audio_path)
    segments, info = model.transcribe(
        audio_np,
        language="en",
        word_timestamps=True,
        vad_filter=False,
        beam_size=1,
        condition_on_previous_text=False,
    )
    words: list[tuple[str, float, float]] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            for tok in norm_words(w.word):
                words.append((tok, round(float(w.start), 3), round(float(w.end), 3)))
    duration = float(info.duration)
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"duration": round(duration, 3), "words": words}, ensure_ascii=False),
            encoding="utf-8",
        )
    return duration, words


def align_group_lines(
    lines: list[dict],
    asr_words: list[tuple[str, float, float]],
    win_start: float,
    win_end: float,
) -> tuple[list[list[float] | None], int]:
    """Align a single group's transcript lines to ASR words within [win_start, win_end].

    Returns (spans, matched_line_count).
    """
    n_lines = len(lines)
    if n_lines == 0:
        return [], 0

    # Filter ASR words to the group window
    sub_words = [w for w in asr_words if w[1] >= win_start - 2.5 and w[2] <= win_end + 2.5]
    if not sub_words:
        return [None] * n_lines, 0

    # Flatten transcript tokens with (line_idx, pos_in_line, line_len)
    t_tokens: list[str] = []
    t_meta: list[tuple[int, int, int]] = []
    line_token_counts: list[int] = []
    for li, line in enumerate(lines):
        en = str(line.get("en") or "")
        toks = norm_words(en)
        line_token_counts.append(len(toks))
        for ti, tok in enumerate(toks):
            t_tokens.append(tok)
            t_meta.append((li, ti, len(toks)))

    if not t_tokens:
        return [None] * n_lines, 0

    w_tokens = [w[0] for w in sub_words]

    sm = difflib.SequenceMatcher(None, t_tokens, w_tokens, autojunk=False)
    # Record matched ASR indices per line: list of (pos_in_line, asr_idx)
    line_matches: list[list[tuple[int, int]]] = [[] for _ in range(n_lines)]
    for block in sm.get_matching_blocks():
        if block.size == 0:
            continue
        for offset in range(block.size):
            ti_global = block.a + offset
            wi = block.b + offset
            li, pos_in_line, _ = t_meta[ti_global]
            line_matches[li].append((pos_in_line, wi))

    # Estimate speaking rate (sec per token) from matched spans for edge extrapolation
    sec_per_tok = 0.34
    matched_rates: list[float] = []
    for li, mlist in enumerate(line_matches):
        if len(mlist) >= 4:
            p0, w0 = mlist[0]
            p1, w1 = mlist[-1]
            dt = sub_words[w1][2] - sub_words[w0][1]
            dp = p1 - p0
            if dp >= 3 and 0.12 <= dt / dp <= 0.8:
                matched_rates.append(dt / dp)
    if matched_rates:
        matched_rates.sort()
        sec_per_tok = matched_rates[len(matched_rates) // 2]

    raw_spans: list[list[float] | None] = [None] * n_lines
    matched_count = 0

    for li in range(n_lines):
        mlist = line_matches[li]
        total_toks = line_token_counts[li]
        if not mlist or total_toks == 0:
            continue
        # Reject isolated 1-word accidental match on a long line (>8 words)
        if len(mlist) == 1 and total_toks > 8:
            continue

        # Trim outlier matches far from median if >= 3 matches
        if len(mlist) >= 3:
            # Keep matches consistent with monotonic progression
            first_pos, first_w = mlist[0]
            last_pos, last_w = mlist[-1]
            # Check if first or last match jumps wildly (> 25s away from neighbor match)
            if len(mlist) >= 3 and sub_words[mlist[1][1]][1] - sub_words[first_w][2] > 18.0:
                first_pos, first_w = mlist[1]
            if len(mlist) >= 3 and sub_words[last_w][1] - sub_words[mlist[-2][1]][2] > 18.0:
                last_pos, last_w = mlist[-2]
        else:
            first_pos, first_w = mlist[0]
            last_pos, last_w = mlist[-1]

        # Extrapolate start/end for any unmatched leading/trailing words in this line
        lead_missing = first_pos
        tail_missing = max(0, total_toks - 1 - last_pos)

        # If leading words exist in sub_words immediately before first_w, snap to them
        if lead_missing > 0 and first_w >= lead_missing:
            cand_w = first_w - lead_missing
            if sub_words[first_w][1] - sub_words[cand_w][1] <= max(1.5, lead_missing * sec_per_tok * 2.2):
                start_t = sub_words[cand_w][1]
            else:
                start_t = max(win_start - 1.0, sub_words[first_w][1] - lead_missing * sec_per_tok)
        else:
            start_t = max(win_start - 1.0, sub_words[first_w][1] - lead_missing * sec_per_tok)

        if tail_missing > 0 and last_w + tail_missing < len(sub_words):
            cand_w = last_w + tail_missing
            if sub_words[cand_w][2] - sub_words[last_w][2] <= max(1.5, tail_missing * sec_per_tok * 2.2):
                end_t = sub_words[cand_w][2]
            else:
                end_t = min(win_end + 1.0, sub_words[last_w][2] + tail_missing * sec_per_tok)
        else:
            end_t = min(win_end + 1.0, sub_words[last_w][2] + tail_missing * sec_per_tok)

        if end_t > start_t + 0.15:
            raw_spans[li] = [start_t, end_t]
            matched_count += 1

    # Fill isolated missing short lines using gap between neighbors
    for li in range(n_lines):
        if raw_spans[li] is not None:
            continue
        prev_end = raw_spans[li - 1][1] if li > 0 and raw_spans[li - 1] is not None else None
        next_start = raw_spans[li + 1][0] if li + 1 < n_lines and raw_spans[li + 1] is not None else None
        if prev_end is not None and next_start is not None and next_start > prev_end + 0.25:
            gap_words = [w for w in sub_words if w[1] >= prev_end - 0.05 and w[2] <= next_start + 0.05]
            if gap_words:
                raw_spans[li] = [gap_words[0][1], gap_words[-1][2]]
            else:
                raw_spans[li] = [prev_end + 0.05, next_start - 0.05]
            matched_count += 1

    # Add gentle playback padding and prevent overlaps with neighbors
    final_spans: list[list[float] | None] = [None] * n_lines
    for li, sp in enumerate(raw_spans):
        if sp is None:
            continue
        s, e = sp[0] - 0.12, sp[1] + 0.22
        if li > 0 and raw_spans[li - 1] is not None:
            mid = (raw_spans[li - 1][1] + sp[0]) / 2.0
            s = max(s, min(sp[0], mid))
        if li + 1 < n_lines and raw_spans[li + 1] is not None:
            mid = (sp[1] + raw_spans[li + 1][0]) / 2.0
            e = min(e, max(sp[1], mid))
        s = max(0.0, s)
        e = min(win_end + 2.0, e)
        if e > s + 0.2:
            final_spans[li] = [round(s, 1), round(e, 1)]

    return final_spans, matched_count


def process_exam(
    exam: str,
    model_name: str,
    device: str,
    compute_type: str,
    cpu_threads: int,
    workers: int,
    cache_dir: Path,
    limit: int | None = None,
    paper_filter: str | None = None,
) -> dict:
    cues_path = FRONTEND_SRC / f"{exam}ListeningCues.json"
    chapter_cues = json.loads(cues_path.read_text(encoding="utf-8")) if cues_path.is_file() else {}

    conn = sqlite3.connect(str(DB_PATH))
    rows = conn.execute(
        """
        SELECT p.paper_key, p.audio_path, sm.content_json
        FROM papers p
        JOIN section_materials sm ON sm.paper_id = p.id
        WHERE sm.section = 'listening'
        ORDER BY p.paper_key
        """
    ).fetchall()
    conn.close()

    filtered = []
    for paper_key, audio_rel, content_json in rows:
        is_cet4 = paper_key.startswith("cet4-")
        if exam == "cet4" and not is_cet4:
            continue
        if exam == "cet6" and is_cet4:
            continue
        if paper_filter and paper_key != paper_filter:
            continue
        if not audio_rel:
            continue
        audio_path = (AUDIO_ROOT / audio_rel).resolve()
        if not audio_path.is_file():
            continue
        filtered.append((paper_key, audio_path, json.loads(content_json)))

    if limit is not None:
        filtered = filtered[:limit]

    out_path = FRONTEND_SRC / f"{exam}ListeningLineCues.json"
    result: dict = {}
    if out_path.is_file() and (limit is not None or paper_filter is not None):
        result = json.loads(out_path.read_text(encoding="utf-8"))

    t0 = time.time()

    # Step 1: Ensure all papers have cached ASR word timestamps (parallelized across workers).
    missing = [
        (pk, str(ap), str(cache_dir / f"{pk}.json"))
        for pk, ap, _ in filtered
        if not (cache_dir / f"{pk}.json").is_file()
    ]
    if missing:
        # Pre-download model once in main process so workers never race on HF cache.
        _m = load_whisper_model(model_name, device, compute_type, cpu_threads=cpu_threads)
        if workers <= 1 or len(missing) == 1:
            for idx, (pk, ap_s, cp_s) in enumerate(missing, 1):
                t_p = time.time()
                dur, words = transcribe_words(_m, Path(ap_s), Path(cp_s))
                print(f"[asr {exam} {idx}/{len(missing)}] {pk}: {len(words)} words ({dur:.0f}s audio) in {time.time() - t_p:.1f}s", flush=True)
        else:
            del _m
            done_n = 0
            with ProcessPoolExecutor(
                max_workers=workers,
                initializer=_init_worker,
                initargs=(model_name, device, compute_type, cpu_threads),
            ) as ex:
                futs = [ex.submit(_worker_transcribe_one, item) for item in missing]
                for fut in as_completed(futs):
                    pk, dur, n_words, dt = fut.result()
                    done_n += 1
                    print(f"[asr {exam} {done_n}/{len(missing)}] {pk}: {n_words} words ({dur:.0f}s audio) in {dt:.1f}s", flush=True)

    # Step 2: Fast text-to-ASR alignment using cached word timestamps.
    total_lines_all = 0
    matched_lines_all = 0

    for idx, (paper_key, _audio_path, content) in enumerate(filtered, 1):
        cache_path = cache_dir / f"{paper_key}.json"
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        duration = float(cached["duration"])
        asr_words = [(w[0], float(w[1]), float(w[2])) for w in cached["words"]]

        groups = content.get("groups") or []
        cue_entry = chapter_cues.get(paper_key)
        cues = cue_entry.get("cues", []) if isinstance(cue_entry, dict) else []

        # Map each group to its [win_start, win_end] using chapter cues if aligned
        group_windows: list[tuple[float, float]] = []
        if len(cues) == len(groups) and len(cues) > 0:
            for gi in range(len(groups)):
                ws = float(cues[gi]["start"])
                we = float(cues[gi + 1]["start"]) if gi + 1 < len(cues) else duration
                group_windows.append((ws, we))
        else:
            cue_by_range = {(c.get("from"), c.get("to")): i for i, c in enumerate(cues)}
            for gi, g in enumerate(groups):
                ci = cue_by_range.get((g.get("from"), g.get("to")))
                if ci is not None:
                    ws = float(cues[ci]["start"])
                    we = float(cues[ci + 1]["start"]) if ci + 1 < len(cues) else duration
                    group_windows.append((ws, we))
                else:
                    group_windows.append((0.0, duration))

        paper_groups: list[list[list[float] | None]] = []
        paper_total = 0
        paper_matched = 0
        for gi, g in enumerate(groups):
            lines = g.get("lines") or g.get("transcript") or []
            ws, we = group_windows[gi]
            spans, matched = align_group_lines(lines, asr_words, ws, we)
            paper_groups.append(spans)
            paper_total += len(lines)
            paper_matched += matched

        total_lines_all += paper_total
        matched_lines_all += paper_matched

        result[paper_key] = {
            "duration": round(duration, 2),
            "groups": paper_groups,
        }
        pct = (100.0 * paper_matched / paper_total) if paper_total else 0.0
        if idx <= 3 or pct < 90.0 or idx == len(filtered):
            print(
                f"[align {exam} {idx}/{len(filtered)}] {paper_key}: "
                f"{paper_matched}/{paper_total} ({pct:.1f}%)",
                flush=True,
            )

    out_path.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    elapsed = time.time() - t0
    overall = (100.0 * matched_lines_all / total_lines_all) if total_lines_all else 0.0
    print(
        f"Done {exam}: {len(filtered)} papers, {matched_lines_all}/{total_lines_all} lines ({overall:.1f}%), "
        f"{out_path.stat().st_size / 1024:.1f} KB, elapsed {elapsed:.1f}s",
        flush=True,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exam", choices=["cet4", "cet6", "all"], default="all")
    parser.add_argument("--model", default="base.en")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--cpu-threads", type=int, default=4)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--paper", default=None)
    parser.add_argument("--cache-dir", default=str(ROOT / ".cache" / "whisper_words"))
    args = parser.parse_args()

    cache_dir = Path(args.cache_dir)
    exams = ["cet4", "cet6"] if args.exam == "all" else [args.exam]
    for exam in exams:
        process_exam(
            exam,
            model_name=args.model,
            device=args.device,
            compute_type=args.compute_type,
            cpu_threads=args.cpu_threads,
            workers=args.workers,
            cache_dir=cache_dir,
            limit=args.limit,
            paper_filter=args.paper,
        )


if __name__ == "__main__":
    main()
