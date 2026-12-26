#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge adjacent near-duplicate OCR subtitle cues in place.

This targets a specific failure mode: one spoken/shown subtitle is captured
twice as two adjacent cues with slightly different OCR text.  It does not
merge exact repeats, because intentionally repeated short dialogue such as
three consecutive "Well?" cues must remain separate.

Conservative conditions:
  * the cues are adjacent with no meaningful gap;
  * both have the same number of lines (at least two);
  * they share at least one complete normalized line;
  * the whole-text similarity is high but not identical;
  * the merged span is long enough to be one meaningful cue.

The merged cue keeps the later cue's text, its start is the first cue's start
and its end is the second cue's end.  No separate cleaned SRT is generated.
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

# The portable runtime does not automatically add this script directory
# to sys.path; make sibling SRT modules importable when run by path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from srt_bilingual_review import Cue, parse_srt
from srt_outlier_filter import render_srt

TIME_RE = re.compile(
    r"(\d\d):(\d\d):(\d\d),(\d{3}) --> (\d\d):(\d\d):(\d\d),(\d{3})"
)

MIN_MERGED_SPAN = 2.5
MAX_MERGED_SPAN = 8.0
MAX_GAP = 0.15
MIN_GAP = -0.05
MIN_SIMILARITY = 0.85


def parse_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def cue_times(cue: Cue) -> tuple[float, float]:
    match = TIME_RE.fullmatch(cue.timing.strip())
    if not match:
        raise ValueError(f"无法解析时间轴: {cue.timing}")
    return (
        parse_seconds(*match.group(1, 2, 3, 4)),
        parse_seconds(*match.group(5, 6, 7, 8)),
    )


def norm(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def merge_duplicates(cues: list[Cue]) -> tuple[list[Cue], list[dict], dict]:
    kept: list[Cue] = []
    merged: list[dict] = []
    i = 0
    while i < len(cues):
        if i + 1 >= len(cues):
            kept.append(cues[i])
            break

        first, second = cues[i], cues[i + 1]
        first_start, first_end = cue_times(first)
        second_start, second_end = cue_times(second)
        gap = second_start - first_end
        span = second_end - first_start
        first_lines = [norm(line) for line in first.lines if norm(line)]
        second_lines = [norm(line) for line in second.lines if norm(line)]
        common_lines = set(first_lines) & set(second_lines)
        first_text = "\n".join(first.lines)
        second_text = "\n".join(second.lines)
        similarity = SequenceMatcher(None, norm(first_text), norm(second_text)).ratio()

        eligible = (
            MIN_GAP <= gap <= MAX_GAP
            and MIN_MERGED_SPAN <= span <= MAX_MERGED_SPAN
            and 2 <= len(first.lines) == len(second.lines)
            and bool(common_lines)
            and MIN_SIMILARITY <= similarity < 1.0
        )
        if not eligible:
            kept.append(first)
            i += 1
            continue

        merged_cue = Cue(
            number=first.number,
            timing=second.timing,
            lines=list(second.lines),
        )
        merged_cue.timing = (
            f"{format_time(first_start)} --> {format_time(second_end)}"
        )
        merged.append({
            "first": first,
            "second": second,
            "similarity": similarity,
            "common_lines": sorted(common_lines),
            "span": span,
            "gap": gap,
            "kept_text": second_text,
        })
        kept.append(merged_cue)
        i += 2

    info = {"cues": len(cues), "merged": len(merged), "kept": len(kept)}
    return kept, merged, info


def format_time(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_log(path: Path, merged: list[dict], info: dict) -> None:
    lines = [
        "相邻近似重复字幕合并记录",
        "=" * 60,
        f"原字幕条数: {info['cues']}",
        f"合并组数: {info['merged']}",
        f"合并后条数: {info['kept']}",
        "",
        "[已合并]",
    ]
    if not merged:
        lines.append("  （无）")
    for item in merged:
        first, second = item["first"], item["second"]
        lines.append(
            f"  第{first.number}条 + 第{second.number}条 "
            f"[相似度 {item['similarity']:.3f}]"
        )
        lines.append(f"    前: {first.timing}")
        lines.append(f"        {' / '.join(first.lines)}")
        lines.append(f"    后: {second.timing}")
        lines.append(f"        {' / '.join(second.lines)}")
        lines.append(f"    合并后保持后一条文本，时间轴 {format_time(cue_times(first)[0])} --> "
                     f"{format_time(cue_times(second)[1])}")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", help="SRT 文件路径")
    parser.add_argument("--in-place", action="store_true", help="直接修改输入 SRT")
    parser.add_argument("--log", help="合并记录文本路径（可选）")
    args = parser.parse_args(argv)

    path = Path(args.srt).expanduser().resolve()
    if not path.is_file():
        print(f"[错误] 找不到 SRT: {path}", file=sys.stderr)
        return 1

    cues = parse_srt(path.read_text(encoding="utf-8-sig"))
    if not cues:
        print("[错误] 没有解析到字幕条目", file=sys.stderr)
        return 1

    kept, merged, info = merge_duplicates(cues)
    if args.log:
        write_log(Path(args.log).expanduser().resolve(), merged, info)

    print(
        f"[近似重复] 原 {info['cues']} 条，合并 {info['merged']} 组，"
        f"保留 {info['kept']} 条。"
    )
    if args.in_place and merged:
        path.write_text(render_srt(kept), encoding="utf-8", newline="\n")
        print(f"[近似重复] 已直接更新: {path}")
    elif args.in_place:
        print("[近似重复] 没有需要合并的条目，文件未改动。")
    else:
        print("[近似重复] 未指定 --in-place，仅生成记录，不修改 SRT。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
