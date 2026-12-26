#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Remove narrow, explicit opening/closing credit contamination.

Targets:
  * a leading credit header inside a bilingual cue, followed by name lines
    before the actual subtitle lines (e.g. Peppa Pig opening credits);
  * explicit production prefixes such as "Produced at TV6" / "RAI PRODUCTION"
    at line start, while keeping the following dialogue text;
  * an adjacent credit-overlay duplicate where the longer cue contains a
    standalone person-name line and a credit role word, and the shorter
    neighboring cue is the clean dialogue version.

The rules are intentionally narrow; no generic English-line deletion is done.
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

from srt_bilingual_review import Cue, has_han, has_kana, parse_srt
from srt_outlier_filter import render_srt


TIME_RE = re.compile(
    r"(\d\d):(\d\d):(\d\d),(\d{3}) --> (\d\d):(\d\d):(\d\d),(\d{3})"
)
CREDIT_HEADER_RE = re.compile(
    r"^\s*(?:created and directed by|created by|directed by|produced by|"
    r"written by|executive producer|line producer|producer|for rai|"
    r"rai production|rai centro produzione torino|produced at tv6)\s*:?\s*$",
    re.IGNORECASE,
)
PRODUCTION_PREFIX_RE = re.compile(
    r"^\s*(?:produced at\s+[A-Za-z0-9]+\s+|rai production\s+|"
    r"rai centro produzione torino\s+|for rai\s+|produced at\s+tv6\s+)",
    re.IGNORECASE,
)
NAME_LINE_RE = re.compile(r"^[A-Z][a-z]+(?: [A-Z][a-z]+){1,3}$")
CREDIT_NAME_LINE_RE = re.compile(
    r"^(?:[A-Z][A-Za-z.'-]*\s+)*[A-Z][A-Za-z.'-]*\s*&\s*"
    r"[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*)*$"
)
CREDIT_ROLE_RE = re.compile(
    r"\b(?:assistant|producer|director|produced|production|rai|tv6|cast|"
    r"written|created|executive|line producer)\b",
    re.IGNORECASE,
)
MAX_GAP = 0.15
MIN_GAP = -0.05
MIN_CREDIT_MERGE_SPAN = 2.0
MAX_CREDIT_MERGE_SPAN = 8.0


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


def format_time(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def norm(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def has_language_line(lines: list[str]) -> bool:
    return any(has_han(line) or has_kana(line) for line in lines)


def is_credit_name_line(line: str) -> bool:
    stripped = line.strip()
    if CREDIT_NAME_LINE_RE.fullmatch(stripped):
        return True
    return len(stripped.split()) >= 3 and bool(NAME_LINE_RE.fullmatch(stripped))


def remove_leading_credit_blocks(cues: list[Cue]) -> tuple[list[Cue], list[dict]]:
    log: list[dict] = []
    for cue in cues:
        lines = list(cue.lines)
        removed: list[str] = []
        while lines and CREDIT_HEADER_RE.fullmatch(lines[0].strip()):
            idx = 1
            while idx < len(lines) and is_credit_name_line(lines[idx]):
                idx += 1
            if idx >= len(lines) or not has_language_line(lines[idx:]):
                break
            removed.extend(lines[:idx])
            lines = lines[idx:]
        if removed:
            cue.lines = lines
            log.append({"cue": cue, "removed": removed})
    return cues, log


def strip_production_prefixes(cues: list[Cue]) -> list[dict]:
    log: list[dict] = []
    for cue in cues:
        new_lines: list[str] = []
        removed_prefixes: list[str] = []
        for line in cue.lines:
            match = PRODUCTION_PREFIX_RE.match(line)
            if match:
                remainder = line[match.end():].strip()
                if remainder:
                    removed_prefixes.append(match.group(0).strip())
                    line = remainder
            new_lines.append(line)
        if removed_prefixes:
            cue.lines = new_lines
            log.append({"cue": cue, "prefixes": removed_prefixes})
    return log


def merge_credit_overlay_duplicates(cues: list[Cue]) -> tuple[list[Cue], list[dict]]:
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
        first_text = "\n".join(first.lines)
        second_text = "\n".join(second.lines)
        similarity = SequenceMatcher(None, norm(first_text), norm(second_text)).ratio()
        pairs = [(first, second, first_text, second_text), (second, first, second_text, first_text)]
        matched = None
        for long_cue, short_cue, long_text, short_text in pairs:
            if len(long_cue.lines) <= len(short_cue.lines):
                continue
            if not (
                MIN_GAP <= gap <= MAX_GAP
                and MIN_CREDIT_MERGE_SPAN <= span <= MAX_CREDIT_MERGE_SPAN
                and 0.55 <= similarity < 0.9
            ):
                continue
            name_lines = [line for line in long_cue.lines if NAME_LINE_RE.fullmatch(line.strip())]
            has_role = any(CREDIT_ROLE_RE.search(line) for line in long_cue.lines)
            if name_lines and has_role and not NAME_LINE_RE.fullmatch(short_cue.lines[0].strip()):
                matched = (long_cue, short_cue, long_text, short_text, name_lines)
                break
        if not matched:
            kept.append(first)
            i += 1
            continue
        long_cue, short_cue, long_text, short_text, name_lines = matched
        merged_cue = Cue(
            number=long_cue.number,
            timing=f"{format_time(min(first_start, second_start))} --> "
                   f"{format_time(max(first_end, second_end))}",
            lines=list(short_cue.lines),
        )
        merged.append({
            "first": first,
            "second": second,
            "long": long_cue,
            "short": short_cue,
            "similarity": similarity,
            "name_lines": name_lines,
            "long_text": long_text,
            "short_text": short_text,
        })
        kept.append(merged_cue)
        i += 2
    return kept, merged


def remove_credit_name_lines_in_jpzh(cues: list[Cue]) -> tuple[list[Cue], list[dict]]:
    """Remove an isolated English credit-name line from a JP+ZH pair cue.

    Example: a cue containing a Japanese title, a standalone
    "Mark Baker & Neville Astley" line, and the Chinese title.  Only lines
    with an explicit '&' between title-case names are considered.
    """
    log: list[dict] = []
    for cue in cues:
        if not (has_kana("\n".join(cue.lines)) and has_han("\n".join(cue.lines))):
            continue
        name_lines = [
            line for line in cue.lines
            if CREDIT_NAME_LINE_RE.fullmatch(line.strip())
            and not has_han(line)
            and not has_kana(line)
        ]
        if not name_lines:
            continue
        remaining = [line for line in cue.lines if line not in name_lines]
        if sum(has_han(line) or has_kana(line) for line in remaining) < 2:
            continue
        cue.lines = remaining
        log.append({"cue": cue, "removed": name_lines})
    return cues, log


def write_log(path: Path, leading: list[dict], prefixes: list[dict], merged: list[dict],
              names: list[dict]) -> None:
    lines = [
        "片头/片尾制作信息清理记录",
        "=" * 60,
        f"删除片头制作行: {len(leading)} 条字幕",
        f"清理制作前缀: {len(prefixes)} 条字幕",
        f"合并片尾职员表重复: {len(merged)} 组",
        f"删除中日标题内的孤立英文姓名行: {len(names)} 条字幕",
        "",
        "[片头制作行]",
    ]
    if not leading:
        lines.append("  （无）")
    for item in leading:
        lines.append(f"  第{item['cue'].number}条 {item['cue'].timing}")
        for line in item["removed"]:
            lines.append(f"    - {line}")
    lines.extend(["", "[制作前缀]"])
    if not prefixes:
        lines.append("  （无）")
    for item in prefixes:
        lines.append(f"  第{item['cue'].number}条: {' / '.join(item['prefixes'])}")
    lines.extend(["", "[片尾职员表重复]"])
    if not merged:
        lines.append("  （无）")
    for item in merged:
        lines.append(
            f"  第{item['first'].number}条 + 第{item['second'].number}条 "
            f"[相似度 {item['similarity']:.3f}]"
        )
        lines.append("    保留干净文本: " + " / ".join(item["short"].lines))
        lines.append("    丢弃职员表文本: " + " / ".join(item["long"].lines))
    lines.extend(["", "[中日标题内的孤立英文姓名行]"])
    if not names:
        lines.append("  （无）")
    for item in names:
        lines.append(f"  第{item['cue'].number}条: {' / '.join(item['removed'])}")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", help="SRT 文件路径")
    parser.add_argument("--in-place", action="store_true", help="直接修改输入 SRT")
    parser.add_argument("--log", help="清理记录文本路径（可选）")
    args = parser.parse_args(argv)

    path = Path(args.srt).expanduser().resolve()
    if not path.is_file():
        print(f"[错误] 找不到 SRT: {path}", file=sys.stderr)
        return 1

    cues = parse_srt(path.read_text(encoding="utf-8-sig"))
    if not cues:
        print("[错误] 没有解析到字幕条目", file=sys.stderr)
        return 1

    cues, leading = remove_leading_credit_blocks(cues)
    prefixes = strip_production_prefixes(cues)
    cues, merged = merge_credit_overlay_duplicates(cues)
    cues, names = remove_credit_name_lines_in_jpzh(cues)

    if args.log:
        write_log(Path(args.log).expanduser().resolve(), leading, prefixes, merged, names)

    changed = bool(leading or prefixes or merged or names)
    print(
        f"[制作信息] 清理片头 {len(leading)} 条，前缀 {len(prefixes)} 条，"
        f"片尾重复 {len(merged)} 组，孤立姓名行 {len(names)} 条。"
    )
    if args.in_place and changed:
        path.write_text(render_srt(cues), encoding="utf-8", newline="\n")
        print(f"[制作信息] 已直接更新: {path}")
    elif args.in_place:
        print("[制作信息] 没有需要清理的制作信息，文件未改动。")
    else:
        print("[制作信息] 未指定 --in-place，仅生成记录，不修改 SRT。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
