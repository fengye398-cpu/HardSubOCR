#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interactive console front-end for the hard-subtitle OCR workflow.

CMD batch files are kept ASCII-only because Chinese text in a UTF-8 .bat can
be mis-parsed by cmd.exe on some Windows consoles. All Chinese interaction is
handled here by Python.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

APP_VERSION = "0.1.2"
REPO_URL = "https://github.com/fengye398-cpu/HardSubOCR"
RELEASES_URL = f"{REPO_URL}/releases"

SCRIPT_DIR = Path(__file__).resolve().parent
SRC_DIR = SCRIPT_DIR.parent
# Runtime assets (CrispEmbed, FFmpeg, VSF, projects, tests) stay at
# the HardSubOCR root; Python sources live under src/{entry,ocr,srt,regression}.
TOOLS_DIR = SRC_DIR.parent
VSF_DIR = TOOLS_DIR / "videosubfinder-cli-windows-x64"
VSF = VSF_DIR / "VideoSubFinderCli.exe"
OCR_SCRIPT = SRC_DIR / "ocr" / "vsf_glm_ocr.py"
REVIEW_SCRIPT = SRC_DIR / "srt" / "srt_bilingual_review.py"
AUTOSPLIT_SCRIPT = SRC_DIR / "srt" / "srt_autosplit.py"
OUTLIER_SCRIPT = SRC_DIR / "srt" / "srt_outlier_filter.py"
DEDUPE_SCRIPT = SRC_DIR / "srt" / "srt_duplicate_merge.py"
CREDIT_SCRIPT = SRC_DIR / "srt" / "srt_credit_cleanup.py"
HIGH_CFG = VSF_DIR / "settings" / "general_high_recall.cfg"
PROJECTS_DIR = TOOLS_DIR / "ocr_projects"
TIME_LOG = Path(os.environ.get("OCR_TIME_LOG", str(SRC_DIR / "data" / "ocr_time_log.tsv")))
PROCESS_START = time.perf_counter()

FFMPEG_ENV_NAMES = ("HARDSUB_FFMPEG", "FFMPEG_PATH", "FFMPEG")
VIDEO_CODEC_RE = re.compile(
    r"Stream #\d+:\d+[^\r\n]*Video:\s*([A-Za-z0-9_]+)"
)
VSF_UNSUPPORTED_CODECS = {"av1", "av01"}
FFMPEG_FALLBACKS = (
    TOOLS_DIR / "ffmpeg" / "ffmpeg.exe",
    TOOLS_DIR / "ffmpeg" / "bin" / "ffmpeg.exe",
)


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def _env_positive_float(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default


PROJECT_LIMIT = _env_int("HARDSUB_PROJECT_LIMIT", 5)
PROJECTS_MAX_BYTES = int(
    _env_positive_float("HARDSUB_PROJECTS_MAX_MB", 5120.0) * 1024 * 1024
)


def _resolve_tool_candidate(raw_value: str, executable_names: tuple[str, ...]) -> Path | None:
    """Resolve an env-provided exe path, tool directory, or PATH command."""
    raw = raw_value.strip().strip('"')
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    try:
        if candidate.is_file():
            return candidate.resolve()
        if candidate.is_dir():
            for exe_name in executable_names:
                direct = candidate / exe_name
                if direct.is_file():
                    return direct.resolve()
                nested = candidate / "bin" / exe_name
                if nested.is_file():
                    return nested.resolve()
    except OSError:
        pass
    found = shutil.which(raw)
    if found:
        try:
            return Path(found).resolve()
        except OSError:
            return Path(found)
    return None


def find_ffmpeg() -> Path | None:
    """Find FFmpeg, preferring explicit environment variables."""
    for env_name in FFMPEG_ENV_NAMES:
        raw_value = os.environ.get(env_name)
        if raw_value:
            resolved = _resolve_tool_candidate(
                raw_value, ("ffmpeg.exe", "ffmpeg")
            )
            if resolved is not None:
                return resolved
    for fallback in FFMPEG_FALLBACKS:
        try:
            if fallback.is_file():
                return fallback
        except OSError:
            continue
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def detect_video_codec(video: Path, ffmpeg: Path) -> str | None:
    """Read the first video stream codec name without decoding the video."""
    command = [str(ffmpeg), "-hide_banner", "-nostdin", "-i", str(video)]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None
    match = VIDEO_CODEC_RE.search(result.stdout or "")
    return match.group(1).lower() if match else None


def prepare_vsf_input(
    video: Path,
    work: Path,
    ffmpeg: Path,
) -> tuple[Path, float]:
    """Make AV1 input readable by the bundled VideoSubFinder decoder.

    VideoSubFinder 6.10.5's bundled decoder fails on AV1 on this Windows
    setup.  The source is still hard-subtitled; only the picture codec needs
    converting.  The original video is never modified.
    """
    codec = detect_video_codec(video, ffmpeg)
    if codec not in VSF_UNSUPPORTED_CODECS:
        return video, 0.0

    target_path = work / "input_h264.mp4"
    say(
        f"[兼容] 检测到 {codec.upper()} 视频，VideoSubFinder 无法直接解码；"
        "正在转换为 H.264（不改源文件）..."
    )
    command = [
        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-y", "-i", str(video),
        "-map", "0:v:0", "-an", "-sn",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(target_path),
    ]
    started = time.perf_counter()
    try:
        result = subprocess.run(command)
    except OSError as exc:
        raise RuntimeError(f"AV1 转 H.264 失败: {exc}") from exc
    elapsed = time.perf_counter() - started
    if result.returncode != 0 or not target_path.is_file():
        raise RuntimeError(
            f"AV1 转 H.264 失败，FFmpeg 退出码 {result.returncode}"
        )
    say(f"[兼容] AV1 转 H.264 完成: {elapsed:.1f}s")
    return target_path, elapsed


def _directory_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def prune_ocr_projects(
    exclude: Path | None = None,
    projects_dir: Path = PROJECTS_DIR,
    limit: int = PROJECT_LIMIT,
    max_bytes: int = PROJECTS_MAX_BYTES,
) -> tuple[int, int, int]:
    """Keep at most limit project folders and max_bytes, oldest deleted first.

    Only ``run_*`` folders under the managed cache directory are considered.
    The current run can be excluded from deletion but still counts toward the
    limits, so the newest project is never removed while it is in use.
    """
    projects_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []
    try:
        excluded = exclude.resolve() if exclude is not None else None
    except OSError:
        excluded = exclude
    for path in projects_dir.iterdir():
        if not path.is_dir() or not path.name.startswith("run_"):
            continue
        try:
            stat = path.stat()
            size = _directory_size(path)
        except OSError:
            continue
        entries.append({
            "path": path,
            "mtime": stat.st_mtime,
            "size": size,
            "excluded": excluded is not None and path.resolve() == excluded,
            "failed": False,
        })

    entries.sort(key=lambda item: (item["mtime"], item["path"].name))
    total = sum(item["size"] for item in entries)
    removed = 0
    while len(entries) > limit or total > max_bytes:
        candidates = [
            item for item in entries
            if not item["excluded"] and not item["failed"]
        ]
        if not candidates:
            break
        victim = min(candidates, key=lambda item: (item["mtime"], item["path"].name))
        try:
            shutil.rmtree(victim["path"])
        except OSError as exc:
            error(f"[警告] 无法清理缓存项目 {victim['path']}: {exc}")
            victim["failed"] = True
            continue
        total -= victim["size"]
        entries.remove(victim)
        removed += 1
    return removed, len(entries), total

CROP_FIELD_ALIASES = {
    "1": "top", "上": "top", "上边界": "top", "top": "top",
    "2": "bottom", "下": "bottom", "下边界": "bottom", "bottom": "bottom",
    "3": "left", "左": "left", "左边界": "left", "left": "left",
    "4": "right", "右": "right", "右边界": "right", "right": "right",
    "5": "safe", "安全": "safe", "安全边距": "safe", "外扩": "safe",
    "外扩边距": "safe", "safe": "safe",
    "6": "time", "时间": "time", "预览时间": "time", "预览": "time",
    "preview": "time", "time": "time",
}
CROP_LABELS = {
    "top": "上边界", "bottom": "下边界", "left": "左边界",
    "right": "右边界", "safe": "外扩边距",
}
BOUNDARY_FIELDS = {"top", "bottom", "left", "right"}


def say(text: str = "") -> None:
    print(text, flush=True)


def error(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def read_ocr_stats(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ask_int(prompt: str, default: int, minimum: int, maximum: int) -> int:
    while True:
        raw = input(f"{prompt} [默认{default}]: ").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            error("请输入整数。")
            continue
        if value < minimum or value > maximum:
            error(f"请输入 {minimum}-{maximum} 的整数。")
            continue
        return value


def ask_preview_time() -> str:
    raw = input(
        "请输入预览时间点（秒可带小数，如 52.5；或 时:分:秒；直接回车=30 秒）: "
    ).strip()
    return raw or "30"


def effective_bounds(state: dict[str, int]) -> tuple[int, int, int, int]:
    safe = state["safe"]
    return (
        max(0, state["top"] - safe),
        min(100, state["bottom"] + safe),
        max(0, state["left"] - safe),
        min(100, state["right"] + safe),
    )


def parse_crop_edit(raw: str) -> tuple[str, str | None] | None:
    parts = re.split(r"[\s=:：]+", raw.strip(), maxsplit=1)
    if not parts or not parts[0]:
        return None
    field = CROP_FIELD_ALIASES.get(parts[0].lower())
    if field is None:
        return None
    value = parts[1].strip() if len(parts) > 1 else None
    return field, value


def preview_crop(
    video: Path,
    work: Path,
    preview_time: str,
    bounds: tuple[int, int, int, int],
) -> bool:
    preview = work / "preview.png"
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        error(
            "[错误] 找不到 FFmpeg；请设置环境变量 HARDSUB_FFMPEG "
            "指向 ffmpeg.exe 或所在目录。"
        )
        return False
    cmd = [
        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-y", "-ss", preview_time, "-i", str(video),
        "-frames:v", "1", "-vf", drawbox_filter(bounds), str(preview),
    ]
    say(f"[预览] 正在生成第 {preview_time} 秒的画面...")
    try:
        result = subprocess.run(cmd)
    except FileNotFoundError:
        error(f"[错误] 找不到 FFmpeg: {ffmpeg}")
        return False
    if result.returncode != 0 or not preview.exists():
        error("[错误] 预览画面生成失败，请修改预览时间或检查视频文件。")
        return False
    if os.environ.get("OCR_PREVIEW_OPEN", "1") != "0":
        try:
            os.startfile(str(preview))
        except OSError as exc:
            error(f"[警告] 无法打开预览图: {exc}")
    return True


def choose_crop(video: Path, work: Path) -> tuple[int, int, int, int]:
    state = {"top": 80, "bottom": 100, "left": 0, "right": 100, "safe": 2}
    preview_time = ask_preview_time()

    while True:
        bounds = effective_bounds(state)
        top, bottom, left, right = bounds
        say()
        say("自定义裁剪（百分比，上/下边界距顶部，左/右边界距左侧）:")
        say("  外扩边距：从上下左右边界向外多留的百分比；0=不扩展")
        say(
            f"  当前: 上={state['top']} 下={state['bottom']} "
            f"左={state['left']} 右={state['right']} 外扩={state['safe']}"
        )
        say(f"  有效: 上={top} 下={bottom} 左={left} 右={right}")
        say(f"  预览时间: {preview_time} 秒")
        preview_ok = preview_crop(video, work, preview_time, bounds)

        say("输入要修改的项；直接回车确认当前裁剪:")
        say("  1=上边界 2=下边界 3=左边界 4=右边界 5=外扩边距 6=预览时间")
        say("  0=返回上一层（重新输入预览时间，保留当前裁剪）")
        say("  例: 1 75 / 上=75 / 外扩=0 / 6=5")
        say("  左/右默认 0/100，不需要可不动。")
        raw = input("修改项（直接回车确认）: ").strip()
        if not raw:
            if not preview_ok:
                error("预览没有成功生成；请先修改预览时间后再确认。")
                continue
            return bounds

        if raw.lower() in ("0", "b", "back", "返回", "上一层", "返回上一层"):
            preview_time = ask_preview_time()
            continue

        parsed = parse_crop_edit(raw)
        if parsed is None:
            error("格式不正确。示例: 1 75 / 上=75 / 外扩=0 / 6=5")
            continue
        field, value = parsed

        if field == "time":
            if value is None:
                value = input(f"预览时间点 [当前{preview_time}]: ").strip()
                if not value:
                    value = preview_time
            preview_time = value
            continue

        label = CROP_LABELS[field]
        if field == "safe":
            minimum, maximum = 0, 25
        else:
            minimum, maximum = 0, 100

        if value is None:
            value = str(ask_int(label, state[field], minimum, maximum))
        else:
            try:
                int_value = int(value)
            except ValueError:
                error(f"{label} 请输入整数。")
                continue
            if not minimum <= int_value <= maximum:
                error(f"{label} 请输入 {minimum}-{maximum} 的整数。")
                continue
            value = str(int_value)

        candidate = dict(state)
        candidate[field] = int(value)
        if field in BOUNDARY_FIELDS and not (
            candidate["top"] < candidate["bottom"]
            and candidate["left"] < candidate["right"]
        ):
            error("上边界必须小于下边界，左边界必须小于右边界。")
            continue
        state = candidate


def drawbox_filter(bounds: tuple[int, int, int, int]) -> str:
    top, bottom, left, right = bounds
    x = left / 100.0
    y = top / 100.0
    w = (right - left) / 100.0
    h = (bottom - top) / 100.0
    return (
        f"drawbox=x=iw*{x:.6f}:y=ih*{y:.6f}:"
        f"w=iw*{w:.6f}:h=ih*{h:.6f}:color=red@0.8:t=5"
    )


def as_fraction(percent: float) -> str:
    value = f"{percent / 100.0:.4f}".rstrip("0").rstrip(".")
    return value or "0"


def make_workdir() -> Path:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        work = PROJECTS_DIR / f"run_{stamp}_{random.randint(1000, 9999)}"
        try:
            work.mkdir()
            return work
        except FileExistsError:
            continue


def source_has_srt_subtitles(video: Path) -> bool:
    """Return True when any existing SRT would be overwritten.

    Two cases are protected: an exact <video stem>.srt (whether it is an
    original source or an older final) and language-tagged SRTs such as
    foo.zh.srt.  The exact file is never overwritten, even if TIME_LOG says an
    earlier run generated it.  .ass/.vtt/etc. do not collide with .srt output.
    """
    if video.with_suffix(".srt").is_file():
        return True

    language_sidecar = re.compile(
        re.escape(video.stem)
        + r"\.[A-Za-z]{2,5}(?:[-_][A-Za-z]{2,5})?"
        + r"\.srt$",
        re.IGNORECASE,
    )
    try:
        for candidate in video.parent.iterdir():
            if candidate.is_file() and language_sidecar.fullmatch(candidate.name):
                return True
    except OSError:
        pass
    return False


def choose_output_srt(video: Path) -> Path:
    """Choose the final SRT name without replacing an existing SRT.

    Normal case: <video stem>.srt.  If any same-name or language-tagged SRT
    already exists, append a generation timestamp instead of overwriting it.
    """
    base = video.with_name(video.stem + ".srt")
    if not source_has_srt_subtitles(video):
        return base

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = video.with_name(f"{video.stem}_{stamp}.srt")
    counter = 2
    while output.exists():
        output = video.with_name(f"{video.stem}_{stamp}_{counter}.srt")
        counter += 1
    return output


def format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def append_time_to_review(
    report: Path,
    total_seconds: float,
    raw_srt_seconds: float,
    extraction_seconds: float,
    ocr_seconds: float,
    post_seconds: float,
    parallel_note: str | None = None,
    compat_seconds: float = 0.0,
) -> bool:
    if not report.is_file():
        return False
    phase_line = (
        f"阶段耗时: 提取 {extraction_seconds:.1f}s | "
        f"OCR {ocr_seconds:.1f}s | 检查与拆行 {post_seconds:.1f}s"
    )
    if compat_seconds > 0:
        phase_line += f" | AV1 转码 {compat_seconds:.1f}s"
    lines = [
        "",
        "=" * 60,
        "OCR 耗时",
        f"完成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"总耗时（拖拽视频→全部输出完成）: {format_duration(total_seconds)}",
        f"到原始 SRT 生成: {format_duration(raw_srt_seconds)}",
        phase_line,
    ]
    if parallel_note:
        lines.append(f"并行说明: {parallel_note}")
    lines.extend([
        "说明: 总耗时包含预览、确认和修改裁剪时等待的时间。",
        "",
    ])
    try:
        with report.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
    except OSError as exc:
        error(f"[警告] 耗时写入检查报告失败: {exc}")
        return False
    return True


def append_time_log(
    video: Path,
    output: Path,
    total_seconds: float,
    extraction_seconds: float,
    ocr_seconds: float,
    post_seconds: float,
) -> None:
    try:
        TIME_LOG.parent.mkdir(parents=True, exist_ok=True)
        new_file = not TIME_LOG.exists()
        with TIME_LOG.open("a", encoding="utf-8", newline="") as handle:
            if new_file:
                handle.write(
                    "完成时间\t视频\t总耗时秒\t总耗时\t提取秒\tOCR秒\t检查与拆行秒\t输出文件\n"
                )
            handle.write(
                "\t".join(
                    [
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        video.name,
                        f"{total_seconds:.1f}",
                        format_duration(total_seconds),
                        f"{extraction_seconds:.1f}",
                        f"{ocr_seconds:.1f}",
                        f"{post_seconds:.1f}",
                        output.name,
                    ]
                )
                + "\n"
            )
    except OSError as exc:
        error(f"[警告] 耗时记录写入失败: {exc}")


def parse_crop_argument(value: str) -> tuple[int, int, int, int]:
    parts = [part.strip() for part in value.split(",")]
    if len(parts) != 4:
        raise ValueError("裁剪参数格式应为 上,下,左,右")
    try:
        top, bottom, left, right = (int(part) for part in parts)
    except ValueError as exc:
        raise ValueError("裁剪参数必须是整数") from exc
    if not (0 <= top < bottom <= 100 and 0 <= left < right <= 100):
        raise ValueError("裁剪参数必须在 0-100 内，且上<下、左<右")
    return top, bottom, left, right


def run_workflow(
    video: Path,
    crop_override: tuple[int, int, int, int] | None = None,
    reveal: bool = True,
    overlap: bool = True,
) -> int:
    if not VSF.is_file():
        error(f"[错误] 找不到 VideoSubFinderCli.exe: {VSF}")
        return 1
    if not HIGH_CFG.is_file():
        error(f"[错误] 找不到高召回配置文件: {HIGH_CFG}")
        return 1
    if not OCR_SCRIPT.is_file():
        error(f"[错误] 找不到 OCR 脚本: {OCR_SCRIPT}")
        return 1
    if not REVIEW_SCRIPT.is_file():
        error(f"[错误] 找不到换行检查脚本: {REVIEW_SCRIPT}")
        return 1
    if not AUTOSPLIT_SCRIPT.is_file():
        error(f"[错误] 找不到自动拆行脚本: {AUTOSPLIT_SCRIPT}")
        return 1
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        error(
            "[错误] 找不到 FFmpeg；请设置环境变量 HARDSUB_FFMPEG "
            "指向 ffmpeg.exe 或所在目录。"
        )
        return 1

    say("=" * 60)
    say(f" HardSubOCR {APP_VERSION}")
    say(f" 项目地址: {REPO_URL}")
    say(f" 最新版下载: {RELEASES_URL}")
    say(" 硬字幕 OCR（VideoSubFinder + CrispEmbed GLM-OCR）")
    say(f" 输入视频: {video}")
    say(f" FFmpeg: {ffmpeg}")
    say("=" * 60)

    removed, remaining, cache_bytes = prune_ocr_projects()
    if removed:
        say(
            f"[缓存] 启动前清理了 {removed} 个旧项目，"
            f"剩余 {remaining} 个（{cache_bytes / (1024 ** 3):.2f} GB）。"
        )
    if cache_bytes > PROJECTS_MAX_BYTES:
        error(
            f"[缓存警告] 项目缓存仍超过上限 "
            f"{PROJECTS_MAX_BYTES / (1024 ** 3):.2f} GB；"
            "当前运行项目会保留。"
        )

    work = make_workdir()
    if crop_override is None:
        bounds = choose_crop(video, work)
    else:
        bounds = crop_override
    top, bottom, left, right = bounds

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    preflight_prefix = work / "ocr_preflight.srt"
    say()
    say("[预检] 正在验证 CrispEmbed/GLM-OCR 模型...")
    preflight = subprocess.run(
        [
            sys.executable,
            str(OCR_SCRIPT),
            "--check-model",
            "-o",
            str(preflight_prefix),
        ],
        env=env,
    )
    if preflight.returncode != 0:
        error("[错误] GLM-OCR 模型预检失败，已停止；尚未开始字幕提取。")
        error(
            f"请查看日志: "
            f"{preflight_prefix.with_suffix('.srt.server.log')}"
        )
        return 1
    preflight_log = work / "ocr_preflight.srt.server.log"
    if preflight_log.exists():
        try:
            preflight_log.unlink()
        except OSError:
            pass

    try:
        vsf_input, compat_seconds = prepare_vsf_input(video, work, ffmpeg)
    except RuntimeError as exc:
        error(f"[错误] {exc}")
        return 1

    say()
    say(f"[裁剪] 上={top} 下={bottom} 左={left} 右={right}（百分比）")
    use_overlap = overlap and os.environ.get("OCR_NO_OVERLAP", "0") != "1"
    say()
    if use_overlap:
        say("[1/2] 正在提取字幕帧，同时启动 GLM-OCR，请等待 VideoSubFinder 打印 FINISH...")
    else:
        say("[1/2] 正在提取字幕帧，可能较慢，请等待 VideoSubFinder 打印 FINISH...")
    say(f"工作目录: {work}")

    vsf_args = [
        str(VSF), "-r", "-i", str(vsf_input), "-o", str(work),
        "-ces", str(work / "timing.srt"),
        "-te", as_fraction(100 - top),
        "-be", as_fraction(100 - bottom),
        "-le", as_fraction(left),
        "-re", as_fraction(right),
        "-nthr", "8",
        "-gs", str(HIGH_CFG),
    ]

    result_srt = work / "result.srt"
    stats_file = work / "ocr_stats.json"
    overlap_note: str | None = None
    extraction_seconds = 0.0
    ocr_seconds = 0.0
    # compat_seconds is set before extraction; declared earlier for the report.

    if use_overlap:
        rgb = work / "RGBImages"
        done_marker = work / "vsf.done"
        try:
            done_marker.unlink()
        except FileNotFoundError:
            pass
        ocr_watch_command = [
            sys.executable,
            str(OCR_SCRIPT),
            str(rgb),
            "-o", str(result_srt),
            "--stats-file", str(stats_file),
            "--watch-done", str(done_marker),
        ]
        ocr_start = time.perf_counter()
        ocr_proc = subprocess.Popen(ocr_watch_command, env=env)
        extraction_start = time.perf_counter()
        vsf_proc = subprocess.Popen(vsf_args, cwd=str(VSF_DIR))
        vsf_return = vsf_proc.wait()
        extraction_seconds = time.perf_counter() - extraction_start
        if vsf_return != 0:
            stop_process(ocr_proc)
            error("[错误] VideoSubFinder 执行失败。")
            return 1
        if not rgb.is_dir() or not any(rgb.glob("*.jpeg")):
            stop_process(ocr_proc)
            error("[错误] 没有检测到字幕帧；请换裁剪区域或确认视频确实有烧录字幕。")
            return 1
        try:
            done_marker.write_text("done\n", encoding="utf-8")
            ocr_return = ocr_proc.wait()
        except KeyboardInterrupt:
            stop_process(ocr_proc)
            raise
        ocr_wall_seconds = time.perf_counter() - ocr_start
        if ocr_return != 0 or not result_srt.is_file():
            error("[警告] 并行 OCR 未成功，自动回退到串行识别...")
            ocr_start = time.perf_counter()
            fallback = subprocess.run(
                [
                    sys.executable,
                    str(OCR_SCRIPT),
                    str(rgb),
                    "-o", str(result_srt),
                    "--stats-file", str(stats_file),
                ],
                env=env,
            )
            ocr_seconds = time.perf_counter() - ocr_start
            if fallback.returncode != 0 or not result_srt.is_file():
                error("[错误] GLM-OCR 识别失败。")
                error(f"请查看工作目录里的日志: {work / 'result.srt.server.log'}")
                return 1
        else:
            stats = read_ocr_stats(stats_file)
            if stats and "ocr_request_seconds" in stats:
                ocr_seconds = float(stats["ocr_request_seconds"])
                overlap_note = (
                    "提取与 OCR 并行执行；OCR 为识别请求累计时间（与提取重叠），"
                    "阶段耗时不可相加。"
                )
            else:
                ocr_seconds = ocr_wall_seconds
                overlap_note = "提取与 OCR 并行执行；OCR 时间为识别进程总耗时。"
    else:
        extraction_start = time.perf_counter()
        result = subprocess.run(vsf_args, cwd=str(VSF_DIR))
        extraction_seconds = time.perf_counter() - extraction_start
        if result.returncode != 0:
            error("[错误] VideoSubFinder 执行失败。")
            return 1

        rgb = work / "RGBImages"
        if not rgb.is_dir() or not any(rgb.glob("*.jpeg")):
            error("[错误] 没有检测到字幕帧；请换裁剪区域或确认视频确实有烧录字幕。")
            return 1

        say()
        say("[2/2] 开始 GLM-OCR 识别，请等待...")
        say()
        ocr_start = time.perf_counter()
        ocr_result = subprocess.run(
            [
                sys.executable,
                str(OCR_SCRIPT),
                str(rgb),
                "-o", str(result_srt),
                "--stats-file", str(stats_file),
            ],
            env=env,
        )
        ocr_seconds = time.perf_counter() - ocr_start
        if ocr_result.returncode != 0 or not result_srt.is_file():
            error("[错误] GLM-OCR 识别失败。")
            error(f"请查看工作目录里的日志: {work / 'result.srt.server.log'}")
            return 1

    output = choose_output_srt(video)
    if output.name != video.stem + ".srt":
        say(f"[命名] 已存在同名/语言 SRT，保留原文件并使用时间戳文件名: {output.name}")
    else:
        say(f"[命名] 最终 SRT: {output.name}")
    shutil.copy2(result_srt, output)
    raw_srt_seconds = time.perf_counter() - PROCESS_START

    if (
        os.environ.get("HARDSUB_OUTLIER_CLEANUP", "1").strip().lower()
        not in {"0", "false", "no", "off"}
        and OUTLIER_SCRIPT.is_file()
    ):
        cleanup_result = subprocess.run(
            [
                sys.executable,
                str(OUTLIER_SCRIPT),
                str(output),
                "--in-place",
                "--log", str(work / "outliers_removed.txt"),
            ],
            env=env,
        )
        if cleanup_result.returncode != 0:
            error("[警告] 明显异常字幕清理失败，原 OCR 输出保留。")
    elif not OUTLIER_SCRIPT.is_file():
        error(f"[警告] 找不到异常字幕清理脚本，已跳过: {OUTLIER_SCRIPT}")

    if (
        os.environ.get("HARDSUB_DUPLICATE_MERGE", "1").strip().lower()
        not in {"0", "false", "no", "off"}
        and DEDUPE_SCRIPT.is_file()
    ):
        dedupe_result = subprocess.run(
            [
                sys.executable,
                str(DEDUPE_SCRIPT),
                str(output),
                "--in-place",
                "--log", str(work / "duplicates_merged.txt"),
            ],
            env=env,
        )
        if dedupe_result.returncode != 0:
            error("[警告] 近似重复字幕合并失败，后续检查使用当前文本。")
    elif not DEDUPE_SCRIPT.is_file():
        error(f"[警告] 找不到近似重复字幕合并脚本，已跳过: {DEDUPE_SCRIPT}")

    if (
        os.environ.get("HARDSUB_CREDIT_CLEANUP", "1").strip().lower()
        not in {"0", "false", "no", "off"}
        and CREDIT_SCRIPT.is_file()
    ):
        credit_result = subprocess.run(
            [
                sys.executable,
                str(CREDIT_SCRIPT),
                str(output),
                "--in-place",
                "--log", str(work / "credits_cleaned.txt"),
            ],
            env=env,
        )
        if credit_result.returncode != 0:
            error("[警告] 制作信息清理失败，后续检查使用当前文本。")
    elif not CREDIT_SCRIPT.is_file():
        error(f"[警告] 找不到制作信息清理脚本，已跳过: {CREDIT_SCRIPT}")

    report = work / (output.stem + "_review.txt")
    post_start = time.perf_counter()
    review_result = subprocess.run(
        [sys.executable, str(REVIEW_SCRIPT), str(output), "-o", str(report)],
        env=env,
    )
    if review_result.returncode != 0:
        error("[警告] 换行检查报告生成失败，OCR 字幕不受影响。")
    else:
        say(f"[检查报告] {report}")

    autosplit_srt = work / (output.stem + "_autosplit.srt")
    autosplit_changes = work / (output.stem + "_autosplit_changes.txt")
    autosplit_result = subprocess.run(
        [
            sys.executable,
            str(AUTOSPLIT_SCRIPT),
            str(output),
            "-o", str(autosplit_srt),
            "--changes", str(autosplit_changes),
        ],
        env=env,
    )
    if autosplit_result.returncode != 0:
        error("[警告] 自动拆行候选生成失败，原始 OCR 字幕不受影响。")

    autosplit_applied = autosplit_srt.is_file()
    if autosplit_applied:
        shutil.copy2(output, work / "pre_autosplit.srt")
        shutil.copy2(autosplit_srt, output)

    post_seconds = time.perf_counter() - post_start
    total_seconds = time.perf_counter() - PROCESS_START
    time_in_review = append_time_to_review(
        report=report,
        total_seconds=total_seconds,
        raw_srt_seconds=raw_srt_seconds,
        extraction_seconds=extraction_seconds,
        ocr_seconds=ocr_seconds,
        post_seconds=post_seconds,
        parallel_note=overlap_note,
        compat_seconds=compat_seconds,
    )
    append_time_log(
        video=video,
        output=output,
        total_seconds=total_seconds,
        extraction_seconds=extraction_seconds,
        ocr_seconds=ocr_seconds,
        post_seconds=post_seconds,
    )

    removed, remaining, cache_bytes = prune_ocr_projects(exclude=work)
    if removed:
        say(
            f"[缓存] 已清理 {removed} 个旧项目，"
            f"剩余 {remaining} 个（{cache_bytes / (1024 ** 3):.2f} GB）。"
        )
    if cache_bytes > PROJECTS_MAX_BYTES:
        error(
            f"[缓存警告] 当前项目缓存 {cache_bytes / (1024 ** 3):.2f} GB，"
            f"超过上限 {PROJECTS_MAX_BYTES / (1024 ** 3):.2f} GB；"
            "当前刚完成的项目已保留，下次启动时会尝试继续清理。"
        )

    say()
    say("=" * 60)
    say(" [完成] OCR 字幕已生成:")
    say(f" {output}")
    say(f" 检查报告: {report}")
    if autosplit_applied:
        say(" 自动拆行: 已应用到最终 SRT")
        say(f" 自动拆行候选: {autosplit_srt}")
        say(f" 自动拆行修改记录: {autosplit_changes}")
        say(f" 拆行前版本: {work / 'pre_autosplit.srt'}")
    else:
        say(" 自动拆行: 未发现可安全自动拆行的单行合并字幕")
    say()
    say(f" 总耗时（拖拽视频→全部输出完成）: {format_duration(total_seconds)}")
    say(f" 到原始 SRT 生成: {format_duration(raw_srt_seconds)}")
    say(
        f" 阶段耗时: 提取 {extraction_seconds:.1f}s | "
        f"OCR {ocr_seconds:.1f}s | 检查与拆行 {post_seconds:.1f}s"
    )
    if compat_seconds > 0:
        say(f" AV1 转码: {compat_seconds:.1f}s")
    if overlap_note:
        say(f" 并行说明: {overlap_note}")
    if time_in_review:
        say(f" 耗时已写入检查报告: {report}")
    else:
        error("[警告] 检查报告不存在，耗时未写入检查报告。")
    say(f" 全局耗时记录: {TIME_LOG}")
    say()
    say(" 中间文件保留在:")
    say(f" {work}")
    say("=" * 60)

    if reveal:
        try:
            # Use the same command-line form that worked from the old batch.
            # Passing /select, and the path as one Python argv item makes Python
            # quote the whole switch, which can make Explorer fall back to the
            # Documents folder instead of selecting the SRT file.
            reveal_path = output
            subprocess.Popen(f'explorer.exe /select,"{reveal_path}"', shell=True)
        except OSError:
            pass
    return 0


def main() -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    if "--version" in sys.argv[1:]:
        say(f"HardSubOCR {APP_VERSION}")
        say(f"项目地址: {REPO_URL}")
        say(f"最新版下载: {RELEASES_URL}")
        return 0

    if len(sys.argv) < 2 or not sys.argv[1].strip():
        error("请把视频文件拖到批处理上运行。")
        return 1

    parser = argparse.ArgumentParser(
        description="硬字幕 OCR 单视频处理"
    )
    parser.add_argument(
        "--version",
        action="version",
        version=(
            f"HardSubOCR {APP_VERSION}\n"
            f"项目地址: {REPO_URL}\n"
            f"最新版下载: {RELEASES_URL}"
        ),
    )
    parser.add_argument("video", help="视频文件")
    parser.add_argument(
        "--crop",
        help="批量调用时使用的有效裁剪：上,下,左,右（0-100）",
    )
    parser.add_argument(
        "--no-reveal",
        action="store_true",
        help="完成后不在资源管理器中打开输出目录",
    )
    parser.add_argument(
        "--no-overlap",
        action="store_true",
        help="关闭提取与 OCR 并行（用于排查问题）",
    )
    args = parser.parse_args()

    video = Path(args.video).expanduser().resolve()
    if not video.is_file():
        error(f"[错误] 视频文件不存在: {video}")
        return 1
    crop_bounds = None
    if args.crop:
        try:
            crop_bounds = parse_crop_argument(args.crop)
        except ValueError as exc:
            error(f"[错误] {exc}")
            return 1
    try:
        return run_workflow(
            video,
            crop_override=crop_bounds,
            reveal=not args.no_reveal,
            overlap=not args.no_overlap,
        )
    except KeyboardInterrupt:
        say()
        error("已取消。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
