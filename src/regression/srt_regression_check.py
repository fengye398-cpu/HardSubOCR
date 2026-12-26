#!/usr/bin/env python3
"""SRT regression gate.

This tool never changes the subtitle pipeline.  It compares generated SRTs with
human SRT references, checks timing and text metrics against a reviewed JSON
baseline, and optionally checks key regression tokens plus review/autosplit
artifacts.

Only SRT references are supported.  ASS is a special-case reference and is not
parsed here.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean, median
from typing import Any

DEFAULT_CONFIG = Path(__file__).resolve().with_name("regression_srt_cases.json")
ALIGN_WINDOW_SECONDS = 12.0
GAP_COST = 2.0
TEXT_WEIGHT = 2.0

TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
MEANINGFUL_RE = re.compile(r"[A-Za-z0-9\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
REVIEW_HIGH_RE = re.compile(r"高置信度疑似合并:\s*(\d+)")
REVIEW_LOW_RE = re.compile(r"低置信度单行待确认:\s*(\d+)")
AUTOSPLIT_COUNT_RE = re.compile(r"修改条数:\s*(\d+)")

DEFAULT_TOLERANCES = {
    "char_accuracy_drop": 0.05,
    "exact_rate_drop": 0.20,
    "timing_mae_increase": 0.005,
    "timing_hit_rate_drop": 0.50,
}


@dataclass
class Cue:
    number: str
    start: float
    end: float
    lines: list[str]
    raw: str
    normalized: str
    meaningful: str


def configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_srt(path: Path) -> list[Cue]:
    text = path.read_text(encoding="utf-8-sig")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n+", text.replace("\r\n", "\n").replace("\r", "\n").strip()):
        lines = block.splitlines()
        time_index = None
        match = None
        for idx, line in enumerate(lines):
            m = TIME_RE.match(line.strip())
            if m:
                time_index = idx
                match = m
                break
        if match is None or time_index is None:
            continue
        text_lines = [line.strip() for line in lines[time_index + 1 :] if line.strip()]
        if not text_lines:
            continue
        raw = "\n".join(text_lines)
        normalized = normalize_text(raw)
        meaningful = "".join(MEANINGFUL_RE.findall(normalize_text(raw, keep_spaces=False)))
        cues.append(
            Cue(
                number=lines[0].strip() if time_index > 0 else str(len(cues) + 1),
                start=seconds(*match.group(1, 2, 3, 4)),
                end=seconds(*match.group(5, 6, 7, 8)),
                lines=text_lines,
                raw=raw,
                normalized=normalized,
                meaningful=meaningful,
            )
        )
    return cues


def normalize_text(text: str, keep_spaces: bool = False) -> str:
    value = unicodedata.normalize("NFKC", text)
    if keep_spaces:
        return re.sub(r"[ \t\r\n]+", " ", value).strip()
    return re.sub(r"\s+", "", value)


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (ca != cb),
                )
            )
        previous = current
    return previous[-1]


def text_similarity(ref: Cue, gen: Cue) -> float:
    return SequenceMatcher(None, ref.normalized, gen.normalized).ratio()


def first_time_delta(a: Cue, b: Cue) -> float:
    return abs(a.start - b.start) + abs(a.end - b.end)


def intervals_near(a: Cue, b: Cue) -> bool:
    if min(a.end, b.end) >= max(a.start, b.start):
        return True
    return abs(a.start - b.start) <= ALIGN_WINDOW_SECONDS and abs(a.end - b.end) <= ALIGN_WINDOW_SECONDS


def align_cues(ref: list[Cue], gen: list[Cue]) -> tuple[list[tuple[Cue, Cue]], list[Cue], list[Cue]]:
    n, m = len(ref), len(gen)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    back: list[list[str]] = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = dp[i - 1][0] + GAP_COST
        back[i][0] = "missing"
    for j in range(1, m + 1):
        dp[0][j] = dp[0][j - 1] + GAP_COST
        back[0][j] = "extra"
    for i in range(1, n + 1):
        r = ref[i - 1]
        for j in range(1, m + 1):
            g = gen[j - 1]
            time_cost = first_time_delta(r, g)
            if intervals_near(r, g):
                match_cost = time_cost + TEXT_WEIGHT * (1.0 - text_similarity(r, g))
            else:
                match_cost = 1e9
            diagonal = dp[i - 1][j - 1] + match_cost
            missing = dp[i - 1][j] + GAP_COST
            extra = dp[i][j - 1] + GAP_COST
            if diagonal <= missing and diagonal <= extra:
                dp[i][j] = diagonal
                back[i][j] = "match"
            elif missing <= extra:
                dp[i][j] = missing
                back[i][j] = "missing"
            else:
                dp[i][j] = extra
                back[i][j] = "extra"

    matches: list[tuple[Cue, Cue]] = []
    missing_list: list[Cue] = []
    extra_list: list[Cue] = []
    i, j = n, m
    while i > 0 or j > 0:
        direction = back[i][j]
        if direction == "match":
            matches.append((ref[i - 1], gen[j - 1]))
            i -= 1
            j -= 1
        elif direction == "missing":
            missing_list.append(ref[i - 1])
            i -= 1
        else:
            extra_list.append(gen[j - 1])
            j -= 1
    matches.reverse()
    missing_list.reverse()
    extra_list.reverse()
    return matches, missing_list, extra_list


def language_parts(cue: Cue) -> dict[str, str]:
    parts = {"ja": [], "zh": [], "en": []}
    for line in cue.lines:
        normalized = normalize_text(line)
        if not normalized:
            continue
        has_kana = bool(KANA_RE.search(normalized))
        has_han = bool(HAN_RE.search(normalized))
        has_latin = bool(LATIN_RE.search(normalized))
        if has_kana:
            key = "ja"
        elif has_han and has_latin:
            # Mixed lines (often OP/ED or malformed subtitles) are not
            # assigned to one language for per-language reporting.
            continue
        elif has_han:
            key = "zh"
        elif has_latin:
            key = "en"
        else:
            continue
        parts[key].append(normalized)
    return {key: "".join(values) for key, values in parts.items()}


def find_language_accuracy(
    matches: list[tuple[Cue, Cue]]
) -> dict[str, float | None]:
    stats = {
        key: {"distance": 0, "total": 0}
        for key in ("ja", "zh", "en")
    }
    for ref, gen in matches:
        ref_parts = language_parts(ref)
        gen_parts = language_parts(gen)
        for key in ("ja", "zh", "en"):
            reference = "".join(MEANINGFUL_RE.findall(ref_parts[key]))
            generated = "".join(MEANINGFUL_RE.findall(gen_parts[key]))
            if not reference:
                continue
            stats[key]["distance"] += edit_distance(reference, generated)
            stats[key]["total"] += len(reference)
    result: dict[str, float | None] = {}
    for key, item in stats.items():
        result[key] = round(100.0 * (1.0 - item["distance"] / item["total"]), 2) if item["total"] else None
    return result


def parse_review_counts(path: Path) -> tuple[int | None, int | None]:
    text = path.read_text(encoding="utf-8-sig")
    high = REVIEW_HIGH_RE.search(text)
    low = REVIEW_LOW_RE.search(text)
    return (int(high.group(1)) if high else None, int(low.group(1)) if low else None)


def parse_autosplit_count(path: Path) -> int | None:
    text = path.read_text(encoding="utf-8-sig")
    match = AUTOSPLIT_COUNT_RE.search(text)
    return int(match.group(1)) if match else None


def resolve_path(value: str | None, config_dir: Path) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = config_dir / path
    return path


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_cases(config_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = load_json(config_path)
    cases = config.get("cases")
    if not isinstance(cases, list) or not cases:
        raise SystemExit(f"配置没有 cases: {config_path}")
    return config, cases


def selected_cases(cases: list[dict[str, Any]], selected: list[str] | None) -> list[dict[str, Any]]:
    if not selected:
        return cases
    wanted = {item.strip() for item in selected if item.strip()}
    result = [case for case in cases if case.get("id") in wanted]
    missing = wanted - {case.get("id") for case in result}
    if missing:
        raise SystemExit("找不到用例: " + ", ".join(sorted(missing)))
    return result


def check_required_tokens(
    case: dict[str, Any],
    generated_text: str | None,
    autosplit_text: str | None,
) -> list[str]:
    failures: list[str] = []
    for token in case.get("must_contain", []):
        if generated_text is None or token not in generated_text:
            failures.append(f"主 SRT 缺少必须保留内容: {token!r}")
    for token in case.get("must_contain_autosplit", []):
        if autosplit_text is None or token not in autosplit_text:
            failures.append(f"自动拆行 SRT 缺少必须保留内容: {token!r}")
    return failures


def evaluate_case(case: dict[str, Any], config_dir: Path) -> dict[str, Any]:
    case_id = case["id"]
    generated_path = resolve_path(case.get("generated"), config_dir)
    if generated_path is None or not generated_path.is_file():
        raise SystemExit(f"{case_id}: 找不到生成 SRT: {generated_path}")
    generated = parse_srt(generated_path)
    generated_text = "\n".join(cue.raw for cue in generated)

    autosplit_path = resolve_path(case.get("autosplit"), config_dir)
    autosplit_text = None
    autosplit_cues = None
    if autosplit_path and autosplit_path.is_file():
        autosplit_text = autosplit_path.read_text(encoding="utf-8-sig")
        autosplit_cues = parse_srt(autosplit_path)

    review_path = resolve_path(case.get("review"), config_dir)
    review_high = review_low = None
    if review_path and review_path.is_file():
        review_high, review_low = parse_review_counts(review_path)

    changes_path = resolve_path(case.get("autosplit_changes"), config_dir)
    autosplit_changes = None
    if changes_path and changes_path.is_file():
        autosplit_changes = parse_autosplit_count(changes_path)

    result: dict[str, Any] = {
        "id": case_id,
        "name": case.get("name", case_id),
        "generated_count": len(generated),
        "reference_count": None,
        "matched": None,
        "missing": None,
        "extra": None,
        "char_accuracy": None,
        "char_accuracy_all": None,
        "exact_rate": None,
        "language_accuracy": {},
        "start_mae": None,
        "end_mae": None,
        "start_median": None,
        "end_median": None,
        "start_max": None,
        "end_max": None,
        "start_within_0_2": None,
        "end_within_0_2": None,
        "both_within_0_2": None,
        "review_high": review_high,
        "review_low": review_low,
        "autosplit_changes": autosplit_changes,
        "_check_failures": [],
    }

    reference_path = resolve_path(case.get("reference"), config_dir)
    if reference_path:
        if not reference_path.is_file():
            raise SystemExit(f"{case_id}: 找不到参考 SRT: {reference_path}")
        reference = parse_srt(reference_path)
        matches, missing_list, extra_list = align_cues(reference, generated)

        char_distance = 0
        char_total = 0
        all_distance = 0
        all_total = 0
        exact = 0
        start_deltas: list[float] = []
        end_deltas: list[float] = []
        for ref, gen in matches:
            ref_chars = ref.meaningful
            gen_chars = gen.meaningful
            char_distance += edit_distance(ref_chars, gen_chars)
            char_total += len(ref_chars)
            all_distance += edit_distance(ref.normalized, gen.normalized)
            all_total += len(ref.normalized)
            if ref.normalized == gen.normalized:
                exact += 1
            start_deltas.append(abs(ref.start - gen.start))
            end_deltas.append(abs(ref.end - gen.end))

        matched = len(matches)
        language_generated = generated
        if case.get("language_source") == "autosplit":
            if autosplit_cues is None:
                result["_check_failures"].append("language_source=autosplit 但自动拆行文件不存在")
            else:
                language_generated = autosplit_cues
        if language_generated is generated:
            language_matches = matches
        else:
            language_matches, _, _ = align_cues(reference, language_generated)
        result.update(
            {
                "reference_count": len(reference),
                "matched": matched,
                "missing": len(missing_list),
                "extra": len(extra_list),
                "char_accuracy": round(100.0 * (1 - char_distance / char_total), 2) if char_total else 100.0,
                "char_accuracy_all": round(100.0 * (1 - all_distance / all_total), 2) if all_total else 100.0,
                "exact_rate": round(100.0 * exact / matched, 2) if matched else 100.0,
                "language_accuracy": find_language_accuracy(language_matches),
                "start_mae": round(mean(start_deltas), 4) if start_deltas else None,
                "end_mae": round(mean(end_deltas), 4) if end_deltas else None,
                "start_median": round(median(start_deltas), 4) if start_deltas else None,
                "end_median": round(median(end_deltas), 4) if end_deltas else None,
                "start_max": round(max(start_deltas), 4) if start_deltas else None,
                "end_max": round(max(end_deltas), 4) if end_deltas else None,
                "start_within_0_2": round(100.0 * sum(v <= 0.2 for v in start_deltas) / matched, 2)
                if matched
                else None,
                "end_within_0_2": round(100.0 * sum(v <= 0.2 for v in end_deltas) / matched, 2)
                if matched
                else None,
                "both_within_0_2": round(
                    100.0
                    * sum(a <= 0.2 and b <= 0.2 for a, b in zip(start_deltas, end_deltas))
                    / matched,
                    2,
                )
                if matched
                else None,
            }
        )

    result["_check_failures"].extend(check_required_tokens(case, generated_text, autosplit_text))
    return result


def strip_internal(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if not key.startswith("_")}


def compare_against_baseline(
    result: dict[str, Any], baseline: dict[str, Any], tolerances: dict[str, float]
) -> list[str]:
    failures = list(result.get("_check_failures", []))
    case_id = result["id"]

    def fail(message: str) -> None:
        failures.append(message)

    if baseline is None:
        return [f"{case_id}: 基线中不存在该用例"]

    base_ref_count = baseline.get("reference_count")
    cur_ref_count = result.get("reference_count")
    if base_ref_count != cur_ref_count:
        fail(f"参考条数变化: {base_ref_count} -> {cur_ref_count}")

    base_gen_count = baseline.get("generated_count")
    cur_gen_count = result.get("generated_count")
    if baseline.get("reference_count") is None and base_gen_count != cur_gen_count:
        fail(f"无参考用例的生成条数变化: {base_gen_count} -> {cur_gen_count}")

    if baseline.get("reference_count") is not None:
        for key, label in (("missing", "漏条"), ("extra", "额外条目")):
            before = baseline.get(key)
            after = result.get(key)
            if before is not None and after is not None and after > before:
                fail(f"{label}增加: {before} -> {after}")
        for key, label, tolerance_key in (
            ("char_accuracy", "字符正确率", "char_accuracy_drop"),
            ("exact_rate", "整条一致率", "exact_rate_drop"),
        ):
            before = baseline.get(key)
            after = result.get(key)
            if before is not None and after is not None:
                allowed_drop = tolerances.get(tolerance_key, DEFAULT_TOLERANCES[tolerance_key])
                if after < before - allowed_drop:
                    fail(f"{label}下降: {before:.2f}% -> {after:.2f}% (允许下降 {allowed_drop:.2f}pp)")
        for key, label, tolerance_key in (
            ("start_mae", "开始平均误差", "timing_mae_increase"),
            ("end_mae", "结束平均误差", "timing_mae_increase"),
        ):
            before = baseline.get(key)
            after = result.get(key)
            if before is not None and after is not None:
                allowed = tolerances.get(tolerance_key, DEFAULT_TOLERANCES[tolerance_key])
                if after > before + allowed:
                    fail(f"{label}变大: {before:.4f}s -> {after:.4f}s (允许增加 {allowed:.4f}s)")
        for key, before in (baseline.get("language_accuracy") or {}).items():
            if before is None:
                continue
            after = (result.get("language_accuracy") or {}).get(key)
            allowed_drop = tolerances.get("char_accuracy_drop", DEFAULT_TOLERANCES["char_accuracy_drop"])
            if after is not None and after < before - allowed_drop:
                label = {"ja": "日文", "zh": "中文", "en": "英文"}.get(key, key)
                fail(f"{label}字符正确率下降: {before:.2f}% -> {after:.2f}% (允许下降 {allowed_drop:.2f}pp)")
        for key, label in (
            ("start_within_0_2", "开始误差 ±0.2s 命中率"),
            ("end_within_0_2", "结束误差 ±0.2s 命中率"),
            ("both_within_0_2", "开始/结束都在 ±0.2s 内命中率"),
        ):
            before = baseline.get(key)
            after = result.get(key)
            if before is None or after is None:
                continue
            allowed_drop = tolerances.get(
                "timing_hit_rate_drop", DEFAULT_TOLERANCES["timing_hit_rate_drop"]
            )
            if after < before - allowed_drop:
                fail(f"{label}下降: {before:.2f}% -> {after:.2f}% (允许下降 {allowed_drop:.2f}pp)")

    for key, label in (
        ("review_high", "高置信度疑似合并"),
        ("review_low", "低置信度单行待确认"),
        ("autosplit_changes", "自动拆行修改条数"),
    ):
        before = baseline.get(key)
        after = result.get(key)
        if before != after:
            fail(f"{label}发生变化: {before} -> {after}")

    return failures


def format_language(value: dict[str, float | None] | None) -> str:
    parts = []
    for key, label in (("ja", "日"), ("zh", "中"), ("en", "英")):
        if value and value.get(key) is not None:
            parts.append(f"{label}{value[key]:.2f}%")
    return " ".join(parts) if parts else "-"


def print_result(result: dict[str, Any], failures: list[str]) -> None:
    status = "PASS" if not failures else "FAIL"
    ref_count = result.get("reference_count")
    if ref_count is None:
        detail = f"{result['generated_count']} 条（无 SRT 参考）"
    else:
        detail = (
            f"{ref_count}/{result['generated_count']} 条，匹配{result['matched']}，"
            f"漏{result['missing']}，多{result['extra']}，"
            f"字符{result['char_accuracy']:.2f}%，整条{result['exact_rate']:.2f}%，"
            f"开始/结束{result['start_mae']:.4f}/{result['end_mae']:.4f}s，"
            f"±0.2s双命中{result['both_within_0_2']:.2f}%"
        )
    print(f"[{status}] {result['id']}  {result['name']}")
    print(f"       {detail}")
    print(
        "       "
        f"审核 高{result['review_high']}/低{result['review_low']}，"
        f"自动拆行 {result['autosplit_changes']}，"
        f"分语言 {format_language(result.get('language_accuracy'))}"
    )
    for failure in failures:
        print(f"       - {failure}")


def main(argv: list[str] | None = None) -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(
        description="SRT 回归门禁：对比生成 SRT 和人工 SRT，并按已审核基线检查回归。"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"用例配置 JSON，默认 {DEFAULT_CONFIG}",
    )
    parser.add_argument("--case", action="append", help="只检查指定编号，可重复指定")
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="明确接受当前结果并更新基线；不指定时只检查、不修改任何输出。",
    )
    args = parser.parse_args(argv)

    config_path = args.config.resolve()
    if not config_path.is_file():
        raise SystemExit(f"找不到回归配置: {config_path}")
    config, all_cases = load_cases(config_path)
    cases = selected_cases(all_cases, args.case)
    config_dir = config_path.parent
    baseline_rel = config.get("baseline", "regression_srt_baseline.json")
    baseline_path = resolve_path(baseline_rel, config_dir)
    if baseline_path is None:
        raise SystemExit("配置缺少 baseline 路径")
    tolerances = {**DEFAULT_TOLERANCES, **(config.get("tolerances") or {})}

    if args.update_baseline:
        baseline: dict[str, Any] = (
            load_json(baseline_path) if baseline_path.is_file() else {"version": 1, "cases": {}}
        )
        baseline.setdefault("cases", {})
        if not args.case:
            configured_ids = {case["id"] for case in all_cases}
            baseline["cases"] = {
                case_id: value
                for case_id, value in baseline["cases"].items()
                if case_id in configured_ids
            }
        for case in cases:
            result = evaluate_case(case, config_dir)
            baseline["cases"][case["id"]] = strip_internal(result)
            print_result(result, result.get("_check_failures", []))
        baseline["version"] = 1
        baseline["updated_at"] = datetime.now().isoformat(timespec="seconds")
        baseline["method"] = config.get("method", "SRT metrics")
        save_json(baseline_path, baseline)
        print(f"\n基线已更新: {baseline_path}（仅更新了所选 {len(cases)} 个用例）")
        return 0

    if not baseline_path.is_file():
        raise SystemExit(
            f"找不到基线: {baseline_path}\n"
            "先检查结果，再明确运行 --update-baseline 建立基线。"
        )
    baseline = load_json(baseline_path)
    baseline_cases = baseline.get("cases", {})
    failed = 0
    for case in cases:
        result = evaluate_case(case, config_dir)
        failures = compare_against_baseline(result, baseline_cases.get(case["id"]), tolerances)
        print_result(result, failures)
        if failures:
            failed += 1
    print(f"\n结果: {len(cases) - failed} PASS / {failed} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
