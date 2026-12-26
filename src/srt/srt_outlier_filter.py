#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Remove obvious non-dialogue cues from a bilingual SRT in place.

The decision is document-level: if a strong majority of cues contain both
English and Chinese text, that language pair is treated as the document's
subtitle pattern.  Cues missing one side of the pair are only deleted when
they also match a conservative "obviously not a subtitle" rule (labels,
numbers, image descriptions, credits, etc.).  Ambiguous one-language cues are
kept.

English+Chinese, Chinese+Japanese and Chinese+Korean are auto-inferred.
For Chinese+Japanese, a cue counts as bilingual when it has a Chinese line plus
a Japanese line, or when its merged text has kana plus strong Chinese-specific
evidence.  For Chinese+Korean, the same two-line rule applies; a merged single
line must additionally look Chinese, so Korean-only text containing Hanja is not
automatically treated as a bilingual pair.  A Japanese-only or Korean-only cue
is not auto-deleted merely for lacking Chinese; it must also match one of the
conservative outlier rules below.  Other language pairs are left alone.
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
    SIMPLIFIED_HINTS,
    TRADITIONAL_HINTS,
    Cue,
    has_han,
    has_hangul,
    has_kana,
    parse_srt,
)


LATIN_RE = re.compile(r"[A-Za-z]")
HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z]+")
TERMINAL_PUNCT_RE = re.compile(r"[.!?…。！？]$")
DOMINANT_PAIR_MIN_RATIO = 0.75
DOMINANT_PAIR_MIN_CUES = 20
PAIR_EN_ZH = "en-zh"
PAIR_ZH_JA = "zh-ja"
PAIR_ZH_KO = "zh-ko"
MAX_SHORT_CUE = 4
MAX_LABEL_CUE = 40
LONG_ARTIFACT_CHARS = 100

CREDIT_HINTS = (
    "字幕组", "字幕組", "译制", "譯製", "时间轴", "時間軸", "片源",
    "翻译：", "翻譯：", "翻译:", "翻譯:",
    "校对：", "校對：", "校对:", "校對:",
    "后期：", "後期：", "后期:", "後期:",
    "翻訳", "翻譯", "校正", "校對", "制作", "製作", "協力",
    "ナレーション", "字幕",
)

COPYRIGHT_RE = re.compile(
    r"(?:©|copyright|all rights reserved|"
    r"著作権|無断転載|無断複製|版权所有|版權所有|版權聲明)",
    re.IGNORECASE,
)

CREDIT_EN_RE = re.compile(
    r"\b(?:written|directed|produced|created and directed)\s+by\b|"
    r"\b(?:executive|line)\s+producer\b|"
    r"\bpost[ -]production director\b|"
    r"\bproduction assistants?\b",
    re.IGNORECASE,
)

SCREEN_EMOTICON_RE = re.compile(
    r"(?:\{[;:=~-]{1,2}[-0-9A-Za-z\)\(]*\}|"
    r"[{}<>][:;=~-]{1,2}[\)\(\[\]{}oO])"
)

IMAGE_DESCRIPTION_RE = re.compile(
    r"^\s*(?:"
    r"(?:the|this|that) (?:image|photo|picture|video|frame) "
    r"(?:shows|depicts|features|contains|is)\b|"
    r"an? (?:person|woman|man|child|hand|close-up|image)\b|"
    r"(?:she|he) is (?:wearing|standing|holding|sitting|looking)\b|"
    r"the (?:box|background|scene|room|countertop|door|wall) "
    r"(?:features|shows|has|is)\b|"
    r"i'll just use\b.*?\bimage\b|"
    r"in the (?:image|photo|picture)\b|"
    r"(?:この|その|あの)?(?:画像|写真|画面|映像)(?:には|は|で|が|の)"
    r")",
    re.IGNORECASE,
)


def has_en_zh_pair(text: str) -> bool:
    """English+Chinese pair for auto-cleanup; Japanese/Korean lines are excluded."""
    return bool(
        LATIN_RE.search(text)
        and HAN_RE.search(text)
        and not KANA_RE.search(text)
        and not has_hangul(text)
    )


def has_zh_ja_pair(text: str) -> bool:
    """Chinese+Japanese pair.

    A two-line Chinese/Japanese cue is the strong case.  For a merged single
    line, require kana plus Chinese-specific evidence, so an ordinary
    Japanese-only sentence is not classified as bilingual merely because it
    contains kanji.
    """
    if not has_kana(text) or has_hangul(text):
        return False
    stripped = text.strip()
    if (
        len(stripped) <= MAX_SHORT_CUE
        and has_han(stripped)
        and has_kana(stripped)
    ):
        # A very short Han+kana subtitle such as 好おう is still bilingual;
        # do not let the "short fragment" cleanup rule delete it.
        return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(has_kana(line) for line in lines) and any(
        has_han(line) and not has_kana(line) for line in lines
    ):
        return True

    if any(
        ch in SIMPLIFIED_HINTS or ch in TRADITIONAL_HINTS
        for ch in text
    ):
        return True
    if any(phrase in text for phrase in CHINESE_PHRASES):
        return True
    function_hits = {ch for ch in text if ch in CHINESE_FUNCTION_HINTS}
    return len(function_hits) >= 2 or bool(function_hits and "，" in text)


def has_zh_ko_pair(text: str) -> bool:
    """Chinese+Korean pair.

    A two-line Chinese/Korean cue is the strong case.  For a merged single line
    require strong Chinese-specific evidence, so ordinary Korean text that
    contains Hanja is not classified as a bilingual Chinese/Korean pair.
    """
    if not has_hangul(text):
        return False
    stripped = text.strip()
    if (
        len(stripped) <= MAX_SHORT_CUE
        and has_han(stripped)
        and has_hangul(stripped)
    ):
        return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(has_hangul(line) for line in lines) and any(
        has_han(line) and not has_hangul(line) for line in lines
    ):
        return True
    if any(
        ch in SIMPLIFIED_HINTS or ch in TRADITIONAL_HINTS
        for ch in text
    ):
        return True
    if any(phrase in text for phrase in CHINESE_PHRASES):
        return True
    function_hits = {ch for ch in text if ch in CHINESE_FUNCTION_HINTS}
    return len(function_hits) >= 2 or bool(function_hits and "，" in text)


def _latin_only(text: str) -> bool:
    return bool(
        LATIN_RE.search(text)
        and not HAN_RE.search(text)
        and not KANA_RE.search(text)
        and not has_hangul(text)
    )


def _all_caps_latin(text: str) -> bool:
    if not _latin_only(text):
        return False
    letters = LATIN_WORD_RE.findall(text)
    return bool(letters) and all(word.isupper() for word in letters)


def _title_case_label(text: str) -> bool:
    if not _latin_only(text):
        return False
    if len(text) > MAX_LABEL_CUE or TERMINAL_PUNCT_RE.search(text):
        return False
    words = LATIN_WORD_RE.findall(text)
    if not words:
        return False
    return all(
        word.isupper() or (word[0].isupper() and word[1:].islower())
        for word in words
    )


def _background_alnum_fragment(text: str) -> bool:
    """Detect picture-background sequences such as "2 A 3 e 4 A B d 2 E".

    These are usually isolated letters/digits printed on toys, signs or wall
    borders.  Require at least three isolated alphanumeric tokens and no
    Chinese/Japanese characters to avoid matching normal short replies.
    """
    if has_han(text) or has_kana(text) or has_hangul(text):
        return False
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    return len(tokens) >= 3 and all(len(token) == 1 for token in tokens)


def outlier_reasons(text: str) -> list[str]:
    """Return reasons this non-pair cue is an obvious non-subtitle artifact."""
    stripped = " ".join(text.split()).strip()
    if not stripped:
        return []
    reasons: list[str] = []

    if not (
        LATIN_RE.search(stripped)
        or HAN_RE.search(stripped)
        or KANA_RE.search(stripped)
        or has_hangul(stripped)
    ):
        reasons.append("只有数字或符号")
    if (
        len(stripped) <= MAX_SHORT_CUE
        and not has_han(stripped)
        and not has_kana(stripped)
        and not has_hangul(stripped)
    ):
        # Preserve short CJK replies/labels such as 面试中 / 図; deleting them
        # as "fragments" can remove genuine on-screen subtitles.
        reasons.append("极短碎片")
    if stripped.startswith("#"):
        reasons.append("# 开头的画面标记")
    if COPYRIGHT_RE.search(stripped):
        reasons.append("版权信息")
    if any(hint in stripped for hint in CREDIT_HINTS) or CREDIT_EN_RE.search(stripped):
        reasons.append("制作人员信息")
    if IMAGE_DESCRIPTION_RE.search(stripped):
        reasons.append("图像描述")
    if len(stripped) >= LONG_ARTIFACT_CHARS:
        reasons.append("超长非对话文本")
    if _all_caps_latin(stripped):
        reasons.append("全大写英文标签")
    if _title_case_label(stripped):
        reasons.append("标题式英文标签")
    if _background_alnum_fragment(stripped):
        reasons.append("背景字母数字碎片")
    screen_lines = [line.strip() for line in text.splitlines() if line.strip()]
    if screen_lines and all(SCREEN_EMOTICON_RE.search(line) for line in screen_lines):
        # Only delete when every line is graphic/symbol-contaminated.  A cue
        # may include a real subtitle line such as "Rock Thrust?" below two
        # OCR-garbled screen-message lines; that content must be preserved.
        reasons.append("屏幕图文符号碎片")
    return reasons


def render_srt(cues: list[Cue]) -> str:
    blocks = []
    for number, cue in enumerate(cues, 1):
        cue.number = str(number)
        blocks.append("\n".join([cue.number, cue.timing, *cue.lines]))
    return "\n\n".join(blocks) + "\n"


def filter_document(cues: list[Cue]) -> tuple[list[Cue], list[dict], list[dict], dict]:
    texts = ["\n".join(cue.lines) for cue in cues]
    total = len(cues)
    pair_counts = {
        PAIR_EN_ZH: sum(1 for text in texts if has_en_zh_pair(text)),
        PAIR_ZH_JA: sum(1 for text in texts if has_zh_ja_pair(text)),
        PAIR_ZH_KO: sum(1 for text in texts if has_zh_ko_pair(text)),
    }
    pair = max(
        pair_counts,
        key=lambda name: (
            pair_counts[name] / total if total else 0.0,
            pair_counts[name],
        ),
    )
    pair_count = pair_counts[pair]
    pair_ratio = pair_count / total if total else 0.0
    info = {
        "cues": total,
        "pair": pair,
        "pair_cues": pair_count,
        "pair_ratio": round(pair_ratio, 4),
        "applied": (
            total >= DOMINANT_PAIR_MIN_CUES
            and pair_ratio >= DOMINANT_PAIR_MIN_RATIO
        ),
    }

    if not info["applied"]:
        return cues, [], [], info

    pair_check = (
        has_en_zh_pair
        if pair == PAIR_EN_ZH
        else has_zh_ja_pair
        if pair == PAIR_ZH_JA
        else has_zh_ko_pair
    )
    kept: list[Cue] = []
    removed: list[dict] = []
    kept_non_pair: list[dict] = []
    for cue in cues:
        text = "\n".join(cue.lines)
        if pair_check(text):
            kept.append(cue)
            continue
        reasons = outlier_reasons(text)
        if reasons:
            removed.append({
                "number": cue.number,
                "timing": cue.timing,
                "text": text,
                "reasons": reasons,
            })
            continue
        kept.append(cue)
        kept_non_pair.append({
            "number": cue.number,
            "timing": cue.timing,
            "text": text,
        })
    return kept, removed, kept_non_pair, info


def pair_label(pair: str) -> str:
    if pair == PAIR_EN_ZH:
        return "英中"
    if pair == PAIR_ZH_JA:
        return "中日"
    if pair == PAIR_ZH_KO:
        return "韩中"
    return ""


def write_log(path: Path, removed: list[dict], kept_non_pair: list[dict], info: dict) -> None:
    label = pair_label(info.get("pair", "")) or "未识别"
    lines = [
        "字幕明显异常条目清理记录",
        "=" * 60,
        f"原字幕条数: {info['cues']}",
        f"{label}双语条数: {info.get('pair_cues', 0)} ({info.get('pair_ratio', 0.0):.1%})",
        f"是否执行清理: {'是' if info['applied'] else '否（双语占比不足）'}",
        f"删除条数: {len(removed)}",
        f"保留的非双语条数: {len(kept_non_pair)}",
        "",
        "[已删除]",
    ]
    if not removed:
        lines.append("  （无）")
    for item in removed:
        lines.append(
            f"  第{item['number']}条 {item['timing']} [{' / '.join(item['reasons'])}]"
        )
        lines.append(f"    {item['text'].replace(chr(10), ' / ')}")
    lines.extend(["", "[保留的非双语条目，供人工确认]"])
    if not kept_non_pair:
        lines.append("  （无）")
    for item in kept_non_pair:
        lines.append(f"  第{item['number']}条 {item['timing']}")
        lines.append(f"    {item['text'].replace(chr(10), ' / ')}")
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

    text = path.read_text(encoding="utf-8-sig")
    cues = parse_srt(text)
    if not cues:
        print("[错误] 没有解析到字幕条目", file=sys.stderr)
        return 1

    kept, removed, kept_non_pair, info = filter_document(cues)
    if args.log:
        write_log(Path(args.log).expanduser().resolve(), removed, kept_non_pair, info)

    if not info["applied"]:
        label = pair_label(info.get("pair", "")) or "双语"
        print(
            f"[清理] {label}占比 {info.get('pair_ratio', 0.0):.1%}，"
            f"不足 {DOMINANT_PAIR_MIN_RATIO:.0%}，跳过异常清理。"
        )
        return 0

    print(
        f"[清理] {pair_label(info.get('pair', '')) or '双语'}模式："
        f"原 {info['cues']} 条，删除 {len(removed)} 条，"
        f"保留 {len(kept)} 条（非双语保留 {len(kept_non_pair)} 条）。"
    )
    if args.in_place and removed:
        path.write_text(render_srt(kept), encoding="utf-8", newline="\n")
        print(f"[清理] 已直接更新: {path}")
    elif args.in_place:
        print("[清理] 没有需要删除的条目，文件未改动。")
    else:
        print("[清理] 未指定 --in-place，仅生成记录，不修改 SRT。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
