#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Conservative automatic line-break repair for single-line bilingual OCR cues.

Mono-lingual Chinese/English/Japanese/Korean files are detected and skipped
(auto mode); bilingual files retain the existing conservative rules. Files
containing Korean are also skipped until dedicated Korean split rules exist.

Scope:
  * Only cues that currently contain exactly one non-empty subtitle line.
  * English + Chinese: split English and Chinese, including English character
    names that OCR left at the start of the Chinese translation.
    A trailing name plus comma is moved to Chinese only when the same name
    already occurs in the English part (high-confidence boundary case).
  * Japanese + Chinese: only when the Japanese part ends with kana and the
    remaining text clearly starts as Chinese.
  * Chinese + Japanese (the common order in this project's bilingual
    subtitles): only when the Chinese prefix starts and ends as Chinese and
    the Japanese suffix starts with kana.  This is intentionally conservative;
    ambiguous / multi-language lines are left untouched.

The source SRT is never modified. A candidate SRT and a change log are written
only when at least one line is changed.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# The portable runtime does not automatically add this script directory
# to sys.path; make sibling SRT modules importable when run by path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from srt_bilingual_review import (
    CHINESE_FUNCTION_HINTS,
    CHINESE_PHRASES,
    KANA_RE,
    LANGUAGE_NAMES,
    LATIN_WORD_RE,
    SIMPLIFIED_HINTS,
    TRADITIONAL_HINTS,
    Cue,
    detect_language_mode,
    has_han,
    has_kana,
    has_latin_word,
    is_han,
    parse_srt,
)

# A single ASCII period is often part of an abbreviation, not a sentence end.
ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "vs", "etc",
    "no", "nos", "prof", "capt", "lt", "mt", "col", "gen",
}

# Trailing punctuation that belongs to the Chinese side of a merged line.
CJK_PUNCTUATION = "，。！？、；：“”‘’（）《》〈〉【】…—"

TERMINAL_RE = re.compile(r"(?:[.!?]+|…+)")
LATIN_TOKEN_RE = re.compile(r"[A-Za-z]+")
BOUNDARY_NAME_RE = re.compile(
    r"(?P<name>[A-Z][A-Za-z'’-]+)(?P<punct>[,，])\s*$"
)
HIRAGANA_RE = re.compile(r"[\u3040-\u309f]")
# Very short Chinese replies are common in this project and can be followed
# only by a Japanese sentence (e.g. 好 / おう).  Only allow these when the
# Japanese suffix is at least two kana long, which avoids splitting ordinary
# Japanese words such as 好む.
SHORT_CHINESE_REPLIES = set("好是嗯啊哦对")


def _count_han(text: str) -> int:
    return sum(1 for ch in text if is_han(ch))


def _move_trailing_cjk_punctuation(
    english: str, chinese: str
) -> tuple[str, str]:
    """Move CJK punctuation at the boundary from the English side to Chinese.

    Example:
      "The detective ... down. …等掉下的时候" ->
      English "The detective ... down.", Chinese "…等掉下的时候"
    """
    moved: list[str] = []
    while english and (english[-1] in CJK_PUNCTUATION or english[-1].isspace()):
        ch = english[-1]
        english = english[:-1]
        if ch in CJK_PUNCTUATION:
            moved.append(ch)
    if moved:
        chinese = "".join(reversed(moved)) + chinese
    return english.strip(), chinese.lstrip()


def _move_trailing_english_name(
    english: str, chinese: str
) -> tuple[str, str]:
    """Move an English name mistakenly left before the Chinese translation.

    OCR sometimes returns:
      "... Mr. Dinosaur up in the air... George最喜欢..."
    The correct split is:
      "... Mr. Dinosaur up in the air..."
      "George最喜欢..."

    Only a short, capitalized Latin tail after the last real sentence-ending
    punctuation is moved. Abbreviations such as "Mr." are ignored.
    """
    matches = list(TERMINAL_RE.finditer(english))
    for match in reversed(matches):
        punctuation = match.group()
        if punctuation == ".":
            before = english[:match.start()].rstrip()
            word_match = re.search(r"([A-Za-z]+)$", before)
            if word_match:
                word = word_match.group(1)
                if word.lower() in ABBREVIATIONS or len(word) == 1:
                    continue

        tail = english[match.end():].strip()
        if not tail:
            # The last real sentence terminator is at the end of the English
            # part. Do not keep looking farther left.
            break
        if not re.fullmatch(r"[A-Za-z][A-Za-z' .-]*", tail):
            break
        tail_words = LATIN_TOKEN_RE.findall(tail)
        if not (1 <= len(tail_words) <= 3 and tail[0].isupper()):
            break

        english = english[:match.end()].strip()
        chinese = tail + chinese
        return english, chinese

    return english, chinese


def _move_boundary_english_name(
    english: str, chinese: str
) -> tuple[str, str]:
    """Move a high-confidence English name that precedes the Chinese text.

    OCR can merge an English line with a Chinese translation whose first word
    is an English name, leaving no sentence-ending punctuation between the two:

      "... you must wear your boots George,如果你跳泥坑的话，你必须穿上鞋子。"

    Only move the trailing name when:
      * it is a short capitalized Latin name followed by a comma;
      * the same name already occurs in the English part.
    That repetition makes it much more likely that the trailing token belongs
    to the Chinese line's vocative, while avoiding ordinary English endings
    such as "I love George" or "Hello, George,".
    """
    match = BOUNDARY_NAME_RE.search(english)
    if not match:
        return english, chinese
    name = match.group("name")
    punctuation = match.group("punct")
    if len(name) <= 1 or name.lower() in ABBREVIATIONS:
        return english, chinese
    if match.start() == 0 or not english[match.start() - 1].isspace():
        return english, chinese

    prefix = english[:match.start()].rstrip()
    if not prefix or not LATIN_TOKEN_RE.search(prefix):
        return english, chinese
    same_name = re.search(
        rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])",
        prefix,
        re.IGNORECASE,
    )
    if not same_name:
        return english, chinese

    return prefix, name + punctuation + chinese


def split_zh_en_line(line: str) -> tuple[str, str] | None:
    """Split one merged English+Chinese line, or return None."""
    if not (has_han(line) and has_latin_word(line) and not has_kana(line)):
        return None
    if "<" in line or "{\\" in line:
        # Do not split simple markup/tags blindly.
        return None

    first_han = next((i for i, ch in enumerate(line) if is_han(ch)), None)
    if first_han is None or first_han == 0:
        return None

    english = line[:first_han].strip()
    chinese = line[first_han:].strip()
    if not english or not chinese:
        return None

    # This must run before _move_trailing_cjk_punctuation: in an input such as
    # "boots George，如果...", the full-width comma would otherwise be moved
    # to Chinese before the trailing name is recognized.
    english, chinese = _move_boundary_english_name(english, chinese)
    english, chinese = _move_trailing_cjk_punctuation(english, chinese)
    english, chinese = _move_trailing_english_name(english, chinese)

    english_words = LATIN_TOKEN_RE.findall(english)
    if not english_words:
        return None
    if len(english_words) == 1:
        # "Dinosaur...恐龙..." is a real merge. However, a Chinese line that
        # starts with just an English name ("George，怎么了？") must not be
        # split. Require terminal punctuation for a one-word English part.
        if not english.rstrip().endswith((".", "!", "?", "…")):
            return None
    chinese_han = _count_han(chinese)
    if chinese_han == 0:
        return None
    if chinese_han == 1 and len(english_words) < 2:
        # A one-character Chinese line is valid ("to go去"), but for a
        # one-word English side require explicit terminal punctuation on both
        # sides.  This accepts "Pen! 笔！" while still avoiding splits such as
        # "George去" or "George! 去".
        english_terminal = english.rstrip().endswith((".", "!", "?", "…"))
        chinese_terminal = chinese.rstrip().endswith(("。", "！", "？", "…", ".", "!", "?"))
        if not (english_terminal and chinese_terminal):
            return None

    return english, chinese


def _starts_like_chinese(text: str) -> bool:
    if not text:
        return False
    if text[0] in SIMPLIFIED_HINTS or text[0] in TRADITIONAL_HINTS:
        return True
    if text[0] in CHINESE_FUNCTION_HINTS:
        return True
    if text[0] in "“‘":
        return True
    return any(text.startswith(phrase) for phrase in CHINESE_PHRASES)


def _has_chinese_marker(text: str) -> bool:
    if any(ch in SIMPLIFIED_HINTS or ch in TRADITIONAL_HINTS for ch in text):
        return True
    if any(ch in CHINESE_FUNCTION_HINTS for ch in text):
        return True
    if "，" in text:
        return True
    return any(phrase in text for phrase in CHINESE_PHRASES)


def split_zh_ja_line(line: str) -> tuple[str, str] | None:
    """Conservatively split one merged Japanese+Chinese line."""
    if not (has_kana(line) and has_han(line) and not has_latin_word(line)):
        return None
    if "<" in line or "{\\" in line:
        return None

    kana_positions = [match.start() for match in KANA_RE.finditer(line)]
    if not kana_positions:
        return None

    last_kana = kana_positions[-1]
    jp_end = last_kana + 1
    japanese = line[:jp_end]
    chinese = line[jp_end:].strip()

    # Include punctuation that clearly closes the Japanese sentence.
    while chinese and chinese[0] in "。、！？…":
        japanese += chinese[0]
        chinese = chinese[1:].strip()
    if not chinese:
        return None

    # The remaining part must be Chinese, not another Japanese clause.
    if KANA_RE.search(chinese):
        return None
    if _count_han(chinese) < 2:
        return None
    if not HIRAGANA_RE.search(japanese):
        return None
    if not _starts_like_chinese(chinese):
        return None
    if not _has_chinese_marker(chinese):
        return None

    return japanese.strip(), chinese.strip()


def split_zh_ja_cn_first_line(line: str) -> tuple[str, str] | None:
    """Split a Chinese-prefix / Japanese-suffix merged line.

    This is the order used by the project's bilingual videos.  The boundary is
    the first kana; this is accepted only when the prefix is clearly Chinese
    and the Japanese suffix starts with kana.  The returned tuple preserves the
    source order: (Chinese, Japanese).
    """
    if not (has_kana(line) and has_han(line) and not has_latin_word(line)):
        return None
    if "<" in line or "{\\" in line:
        return None

    first_kana = KANA_RE.search(line)
    if first_kana is None:
        return None
    chinese = line[:first_kana.start()].strip()
    japanese = line[first_kana.start():].strip()
    if not chinese or not japanese:
        return None
    if not HIRAGANA_RE.search(japanese):
        return None

    if _count_han(chinese) >= 2:
        if not _starts_like_chinese(chinese):
            return None
        if not _has_chinese_marker(chinese):
            return None
    else:
        if chinese not in SHORT_CHINESE_REPLIES:
            return None
        if len(japanese) < 2:
            return None

    return chinese, japanese


def render_srt(cues: list[Cue]) -> str:
    blocks = []
    for cue in cues:
        blocks.append(
            "\n".join([cue.number, cue.timing, *cue.lines])
        )
    return "\n\n".join(blocks) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a conservative auto-line-break candidate SRT."
    )
    parser.add_argument("source", help="Input SRT")
    parser.add_argument("-o", "--output", help="Candidate SRT path")
    parser.add_argument("--changes", help="Change log path")
    parser.add_argument(
        "--mode",
        choices=("auto", "zh-en", "zh-ja"),
        default="auto",
        help="Which single-line merges to repair (default: auto).",
    )
    args = parser.parse_args()

    source = Path(args.source).expanduser().resolve()
    if not source.is_file():
        print(f"[错误] 找不到输入 SRT: {source}", file=sys.stderr)
        return 1

    output = (
        Path(args.output).expanduser().resolve()
        if args.output
        else source.with_name(source.stem + "_autosplit.srt")
    )
    changes_path = (
        Path(args.changes).expanduser().resolve()
        if args.changes
        else source.with_name(source.stem + "_autosplit_changes.txt")
    )
    if output == source:
        print("[错误] 输出文件不能覆盖原始 SRT。", file=sys.stderr)
        return 1

    text = source.read_text(encoding="utf-8-sig")
    cues = parse_srt(text)

    if args.mode == "auto":
        detected = detect_language_mode(cues)
        if detected["single"]:
            language = LANGUAGE_NAMES.get(detected["dominant"], detected["dominant"])
            print(
                f"[自动换行] 检测到单语字幕（{language}），跳过自动拆行。",
                flush=True,
            )
            return 0
        if detected["language_counts"].get("ko", 0):
            print(
                "[自动换行] 检测到韩语字幕，暂不执行自动拆行。",
                flush=True,
            )
            return 0

    changes: list[tuple[Cue, str, str, str]] = []
    for cue in cues:
        non_empty = [line for line in cue.lines if line.strip()]
        if len(non_empty) != 1:
            # Conservative scope: merged cues that already have two or more
            # lines are left to the review report.
            continue
        line = non_empty[0]

        if args.mode in ("auto", "zh-en"):
            split = split_zh_en_line(line)
            if split is not None:
                english, chinese = split
                cue.lines = [english, chinese]
                changes.append((cue, "zh-en", line, english + "\n" + chinese))
                continue

        if args.mode in ("auto", "zh-ja"):
            split = split_zh_ja_line(line)
            if split is not None:
                japanese, chinese = split
                cue.lines = [japanese, chinese]
                changes.append((cue, "zh-ja", line, japanese + "\n" + chinese))
                continue

            split = split_zh_ja_cn_first_line(line)
            if split is not None:
                chinese, japanese = split
                cue.lines = [chinese, japanese]
                changes.append((cue, "zh-ja", line, chinese + "\n" + japanese))

    if not changes:
        print("[自动换行] 未发现可安全自动拆行的单行合并字幕。")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    changes_path.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_srt(cues), encoding="utf-8", newline="\n")
    log_lines = [
        "自动换行候选修改记录（原始 SRT 未被修改）",
        "仅处理单行中英 / 中日合并字幕；多行和多语言未自动处理。",
        f"输入: {source}",
        f"输出: {output}",
        f"修改条数: {len(changes)}",
        "",
    ]
    for index, (cue, kind, before, after) in enumerate(changes):
        if index:
            log_lines.append("")
        log_lines.append(
            f"第{cue.number}条 {cue.timing} [{kind}]\n"
            f"  原行: {before}\n"
            f"  新行: {after.replace(chr(10), ' / ')}"
        )
    changes_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    print(f"[自动换行] 已生成候选: {len(changes)} 条单行合并字幕被拆行")
    print(f"[自动换行] 候选 SRT: {output}")
    print(f"[自动换行] 修改记录: {changes_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
