#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Read-only line-break review for SRT files.

The tool never edits the SRT. It auto-detects whether the subtitle is
bilingual; mono-lingual Chinese/English/Japanese/Korean files skip the bilingual
checks and produce a short report. Bilingual files report:
  * high-confidence mixed-script lines (Chinese-Japanese / Chinese-English / Chinese-Korean)
  * low-confidence single-line cues that may need a manual line-break check

High-confidence is a heuristic, not an OCR correction. Review the report and
edit the SRT manually only when the report is right.
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# Characters that are strong signals of simplified Chinese and are not the
# normal Japanese shinjitai forms.  Several apparently simplified forms such as
# 恋, 宝, 声, 当, 径, 怜, 惨, 担, 尽 and 写 are also standard Japanese forms;
# leave them out so ordinary Japanese lines are not misclassified as merged
# Chinese+Japanese lines.
SIMPLIFIED_HINTS = set(
    "这们个为对说时过还爱见让给从么儿吗呢吧啊很谁哪怎您她它吃喝找"
    "乔边东车马鸟鱼龙贝页风飞习军农报场坏块坚实审导层岁币"
    "帅师带帮广庆庄张归录彻忆忧怀态总恶恼悬惊惧惭惯愿懒"
    "戏战户扑执扩扫扬扰抚抛抢护拟拢拣拥择挂挡挣挤挥损捡换据"
)

# Lines containing these markers are credits/metadata, not dialogue.  They
# should not be checked for a missing bilingual line break.
CREDIT_HINTS = (
    "字幕组", "字幕組", "译制", "譯製", "时间轴", "時間軸", "片源",
    "翻译：", "翻譯：", "翻译:", "翻譯:",
    "校对：", "校對：", "校对:", "校對:",
    "后期：", "後期：", "后期:", "後期:",
)

# Traditional Chinese-only forms that are not standard Japanese shinjitai.
TRADITIONAL_HINTS = set("這們對說讓從兒嗎麼")

# Common Chinese function characters / particles. Some also occur rarely in
# Japanese, so the detector normally requires at least two or a phrase match.
CHINESE_FUNCTION_HINTS = set(
    "你您咱这那们吗呢吧啊啦呀哦嗯很谁哪怎她它吃喝找"
)

CHINESE_PHRASES = (
    "我是", "你是", "他是", "她是", "这是", "那是", "这个", "那个",
    "我们", "你们", "他们", "她们", "什么", "怎么", "为什么",
    "因为", "所以", "但是", "可是", "然后", "已经", "正在",
    "谢谢", "对不起", "再见", "你好", "没有", "不是", "可以",
    "快看",
)

KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
LATIN_LETTER_RE = re.compile(r"[A-Za-z]")

# A video with no stable two-language line pairing is treated as mono-lingual.
# This keeps the bilingual review from flagging every single-line subtitle and
# from treating Chinese technical terms such as AI/ok/MCN as merged lines.
PAIR_CUE_MIN_RATIO = 0.10
MIXED_LINE_MIN_RATIO = 0.30

LANGUAGE_NAMES = {
    "zh": "中文",
    "en": "英文",
    "ja": "日文",
    "ko": "韩文",
    "other": "其他",
    "unknown": "未识别",
}


@dataclass
class Cue:
    number: str
    timing: str
    lines: list[str]


def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    blocks = re.split(r"\r?\n\r?\n+", text.strip())
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3:
            continue
        if not re.match(r"^\d+$", lines[0].strip()):
            continue
        timing = lines[1].strip()
        if "-->" not in timing:
            continue
        cues.append(Cue(lines[0].strip(), timing, lines[2:]))
    return cues


def is_han(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x20000 <= cp <= 0x2FA1F
    )


def has_han(text: str) -> bool:
    return any(is_han(ch) for ch in text)


def has_kana(text: str) -> bool:
    return bool(KANA_RE.search(text))


def has_hangul(text: str) -> bool:
    return bool(HANGUL_RE.search(text))


def has_latin_word(text: str) -> bool:
    return bool(LATIN_WORD_RE.search(unicodedata.normalize("NFKC", text)))


def strip_markup(text: str) -> str:
    # SRT files sometimes contain simple formatting tags. They are not needed
    # for language detection.
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\\[^}]+\}", "", text)
    return text


def classify_line_language(line: str) -> str | None:
    """Return ja/zh/en/ko/other for one subtitle line.

    A Chinese line containing technical English terms remains Chinese; a
    Japanese line containing kanji remains Japanese; a Korean line with
    occasional Hanja remains Korean.  This is intentional: embedded
    loanwords are not evidence of a bilingual line pair.
    """
    text = strip_markup(line).strip()
    if not text:
        return None
    if has_kana(text):
        return "ja"
    if has_hangul(text):
        return "ko"
    if has_han(text):
        return "zh"
    if LATIN_LETTER_RE.search(unicodedata.normalize("NFKC", text)):
        return "en"
    return "other"


def detect_language_mode(cues: list[Cue]) -> dict:
    """Detect whether the file has a stable bilingual line structure.

    The decision is deliberately based on line pairing, not on individual
    technical words.  A Chinese line such as "看到我们的AI科研大脑..." is
    still one Chinese line.  A mono-lingual file with occasional embedded
    English must not be treated as a bilingual file.
    """
    counts: Counter[str] = Counter()
    pair_cues = 0
    mixed_zh_en_cues = 0
    known_cues = 0

    for cue in cues:
        line_languages: set[str] = set()
        cue_has_mixed_zh_en = False
        for line in cue.lines:
            lang = classify_line_language(line)
            if lang is None:
                continue
            counts[lang] += 1
            if lang in ("zh", "ja", "en", "ko"):
                line_languages.add(lang)
            if lang == "zh" and has_han(line) and latin_present(line):
                cue_has_mixed_zh_en = True
        if line_languages:
            known_cues += 1
            if len(line_languages) >= 2:
                pair_cues += 1
            if cue_has_mixed_zh_en:
                mixed_zh_en_cues += 1

    pair_ratio = pair_cues / known_cues if known_cues else 0.0
    mixed_ratio = mixed_zh_en_cues / known_cues if known_cues else 0.0
    bilingual = (
        known_cues > 0
        and (
            pair_ratio >= PAIR_CUE_MIN_RATIO
            or mixed_ratio >= MIXED_LINE_MIN_RATIO
        )
    )

    if counts:
        dominant = counts.most_common(1)[0][0]
    else:
        dominant = "unknown"
    mode = "bilingual" if bilingual else f"single-{dominant}"
    return {
        "mode": mode,
        "single": not bilingual,
        "dominant": dominant,
        "pair_cues": pair_cues,
        "mixed_zh_en_cues": mixed_zh_en_cues,
        "known_cues": known_cues,
        "pair_ratio": pair_ratio,
        "mixed_ratio": mixed_ratio,
        "language_counts": dict(counts),
    }


def latin_present(text: str) -> bool:
    return bool(LATIN_LETTER_RE.search(unicodedata.normalize("NFKC", text)))


def classify_line(
    line: str,
    mode: str,
    other_lines: list[str] | None = None,
) -> list[tuple[str, str]]:
    """Return (kind, reason) findings for one subtitle line."""
    text = strip_markup(line).strip()
    if not text:
        return []
    other_lines = other_lines or []

    findings: list[tuple[str, str]] = []
    han = has_han(text)
    kana = has_kana(text)
    hangul = has_hangul(text)
    latin = has_latin_word(text)

    if mode in ("both", "zh-ko") and hangul and han:
        findings.append(
            ("zh-ko", "同一行同时含韩文和中文；请确认是否需要拆成韩文/中文两行")
        )

    if mode in ("both", "zh-ja") and kana and han and not hangul:
        simplified_hits = sorted({ch for ch in text if ch in SIMPLIFIED_HINTS})
        traditional_hits = sorted({ch for ch in text if ch in TRADITIONAL_HINTS})
        function_hits = sorted({ch for ch in text if ch in CHINESE_FUNCTION_HINTS})
        phrase_hits = [p for p in CHINESE_PHRASES if p in text]
        has_chinese_comma = "，" in text
        chinese_quote = any(q in text for q in ("“", "”", "‘", "’"))

        strong = bool(simplified_hits or traditional_hits or phrase_hits)
        enough_function = len(function_hits) >= 2
        function_plus_punct = bool(function_hits) and (
            has_chinese_comma or chinese_quote
        )
        if strong or enough_function or function_plus_punct:
            details = []
            if simplified_hits:
                details.append("简体中文用字: " + "".join(simplified_hits))
            if traditional_hits:
                details.append("繁体中文用字: " + "".join(traditional_hits))
            if phrase_hits:
                details.append("中文短语: " + "、".join(phrase_hits[:5]))
            if enough_function or function_plus_punct:
                details.append("中文虚词: " + "".join(function_hits))
            if has_chinese_comma:
                details.append("中文逗号")
            findings.append(("zh-ja", "同一行同时含日文假名和中文特征；" + "；".join(details)))

    if mode in ("both", "zh-en") and han and latin and not kana and not hangul:
        words = LATIN_WORD_RE.findall(unicodedata.normalize("NFKC", text))
        first_han = next((i for i, ch in enumerate(text) if is_han(ch)), None)
        english_prefix = text[:first_han] if first_han is not None else ""
        prefix_words = LATIN_WORD_RE.findall(
            unicodedata.normalize("NFKC", english_prefix)
        )
        han_suffix_count = sum(
            1 for ch in (text[first_han:] if first_han is not None else "")
            if is_han(ch)
        )
        # In a multi-line bilingual cue, a Chinese line that starts with one
        # or two English names ("George最喜欢...") is normal. Do not treat it
        # as a merged English+Chinese OCR line.
        name_like_chinese_line = (
            bool(other_lines)
            and len(prefix_words) <= 2
            and han_suffix_count >= 1
        )
        if not name_like_chinese_line:
            findings.append(
                ("zh-en", "同一行同时含汉字和英文单词: " + ", ".join(words[:5]))
            )

    return findings


def cue_single_line_kind(cue: Cue) -> bool:
    return sum(1 for line in cue.lines if line.strip()) == 1


def is_credit_cue(cue: Cue) -> bool:
    """True for credits/metadata lines that should not be split as dialogue."""
    return any(
        hint in line
        for line in cue.lines
        for hint in CREDIT_HINTS
    )


def format_report(
    source: Path,
    cues: list[Cue],
    mode: str,
    high: list[tuple[Cue, str, str]],
    low: list[Cue],
) -> str:
    if mode.startswith("single-"):
        language = mode.split("-", 1)[1]
        language_name = LANGUAGE_NAMES.get(language, language)
        out: list[str] = []
        out.append("字幕换行检查报告（单语模式，只读检查，不修改 SRT）")
        out.append("=" * 60)
        out.append(f"输入: {source}")
        out.append(f"模式: {mode}")
        out.append(f"检测语言: {language_name}")
        out.append("检测结论: 未发现稳定的双语行结构，跳过双语换行检查。")
        out.append("高置信度疑似合并: 0")
        out.append("低置信度单行待确认: 0")
        out.append("")
        out.append(
            "说明: 单语视频中的单行字幕不再逐一列为低置信度；"
            "中文句内的 AI/ok/MCN 等技术词也不视为双语合并。"
        )
        return "\n".join(out).rstrip() + "\n"

    out = []
    out.append("双语字幕换行检查报告（只读检查，不修改 SRT）")
    out.append("=" * 60)
    out.append(f"输入: {source}")
    out.append(f"模式: {mode}")
    out.append(f"高置信度疑似合并: {len(high)}")
    out.append(f"低置信度单行待确认: {len(low)}")
    out.append("")
    out.append("说明: 这是启发式检查，不是 OCR 结果。请只把确认有问题的条目手动拆行。")
    out.append("高置信度：同一行里同时出现两种语言的特征。")
    out.append("低置信度：整条只有一行，可能是正常单行字幕，也可能是 OCR 漏换行。")
    out.append("")

    out.append("[高置信度疑似合并]")
    if not high:
        out.append("  （无）")
    else:
        for cue, kind, reason in high:
            out.append(f"  第{cue.number}条  {cue.timing}  [{kind}]")
            for line_no, line in enumerate(cue.lines, 1):
                out.append(f"    行{line_no}: {line}")
            out.append(f"    原因: {reason}")
            out.append("")

    out.append("[低置信度单行待确认]")
    if not low:
        out.append("  （无）")
    else:
        for cue in low:
            out.append(f"  第{cue.number}条  {cue.timing}")
            for line_no, line in enumerate(cue.lines, 1):
                out.append(f"    行{line_no}: {line}")
            out.append("")

    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", help="Input SRT file")
    parser.add_argument("-o", "--output", help="Report text file (default: <srt>.review.txt)")
    parser.add_argument(
        "--mode",
        choices=("auto", "both", "zh-ja", "zh-en", "zh-ko", "single"),
        default="auto",
        help="Language mode: auto (default), both, zh-ja, zh-en, zh-ko, single",
    )
    parser.add_argument(
        "--no-single-line",
        action="store_true",
        help="Do not include the low-confidence single-line cue section",
    )
    args = parser.parse_args(argv)

    source = Path(args.srt).expanduser().resolve()
    if not source.is_file():
        print(f"[错误] 找不到 SRT: {source}")
        return 1

    try:
        text = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = source.read_text(encoding="utf-8", errors="replace")

    cues = parse_srt(text)
    if not cues:
        print("[错误] 没有解析到字幕条目")
        return 1

    detected = detect_language_mode(cues)
    effective_mode = args.mode
    if args.mode == "auto":
        effective_mode = "single" if detected["single"] else "both"
    elif args.mode == "single":
        effective_mode = "single"
    report_mode = (
        detected["mode"] if effective_mode == "single" else effective_mode
    )

    high: list[tuple[Cue, str, str]] = []
    low: list[Cue] = []
    if effective_mode != "single":
        for cue in cues:
            if is_credit_cue(cue):
                continue
            found_high = False
            for line_index, line in enumerate(cue.lines):
                other_lines = [
                    other
                    for index, other in enumerate(cue.lines)
                    if index != line_index and other.strip()
                ]
                findings = classify_line(line, effective_mode, other_lines=other_lines)
                for kind, reason in findings:
                    high.append((cue, kind, reason))
                    found_high = True
            if (
                not args.no_single_line
                and cue_single_line_kind(cue)
                and not found_high
                and any(has_han(line) or has_kana(line) or has_hangul(line) for line in cue.lines)
            ):
                low.append(cue)

    output = (
        Path(args.output).expanduser().resolve()
        if args.output
        else source.with_name(source.stem + ".review.txt")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        format_report(source, cues, report_mode, high, low),
        encoding="utf-8",
    )

    print(f"[检查完成] 共 {len(cues)} 条字幕")
    print(f"[检查模式] {report_mode}")
    print(f"[高置信度] {len(high)} 条")
    print(f"[低置信度] {len(low)} 条")
    print(f"[报告] {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
