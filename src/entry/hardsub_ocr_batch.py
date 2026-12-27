#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Batch front-end for the hard-subtitle OCR workflow.

The whole batch uses one crop rectangle, chosen once on the first video. This
is intentionally conservative: only use it for videos whose subtitle positions
are identical (for example, episodes from the same series).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

# The portable runtime runs with an isolated ._pth path that does not add the
# script directory automatically; make the sibling console module explicit.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hardsub_ocr_console import (
    APP_VERSION,
    RELEASES_URL,
    REPO_URL,
    choose_crop,
    format_duration,
    make_workdir,
)

SINGLE_SCRIPT = Path(__file__).resolve().with_name("hardsub_ocr_console.py")
VIDEO_SUFFIXES = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv",
    ".ts", ".m4v", ".webm", ".mpg", ".mpeg", ".rmvb",
}


def say(text: str = "") -> None:
    print(text, flush=True)


def error(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def collect_videos(raw_paths: list[str]) -> list[Path]:
    videos: list[Path] = []
    seen: set[Path] = set()

    for raw in raw_paths:
        candidate = Path(raw.strip().strip('"')).expanduser()
        if not candidate.exists():
            error(f"[警告] 路径不存在，跳过: {candidate}")
            continue
        if candidate.is_file():
            if candidate.suffix.lower() in VIDEO_SUFFIXES:
                resolved = candidate.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    videos.append(resolved)
            continue
        for path in candidate.rglob("*"):
            if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES:
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    videos.append(resolved)
    videos.sort()
    return videos


def get_video_paths(argv: list[str]) -> list[str]:
    if argv:
        return argv
    raw = input("未提供视频或文件夹。请输入视频所在文件夹路径（可拖入窗口）: ").strip()
    return [raw] if raw else []


def ask_batch_confirmation(count: int) -> bool:
    say("=" * 60)
    say(" 批量 OCR 重要提醒")
    say(" 1. 本批所有视频将共用同一个裁剪区域。")
    say(" 2. 此模式只适用于字幕位置一致的视频（如同一部剧/同一合集）。")
    say(" 3. 如果某些视频字幕位置不同，会被裁错，请拆成不同批次。")
    say(" 4. 批量模式只在第一个视频上确认一次裁剪，后续视频不再预览。")
    say("=" * 60)
    say(f" 待处理视频: {count} 个")
    answer = input("确认所有视频字幕位置一致，输入 Y 继续，其他键取消: ").strip()
    return answer.lower() in ("y", "yes")


def run_video(
    video: Path,
    crop_spec: str,
    index: int,
    total: int,
) -> tuple[bool, float]:
    say()
    say("=" * 60)
    say(f" [{index}/{total}] 开始: {video.name}")
    say("=" * 60)
    command = [
        sys.executable,
        str(SINGLE_SCRIPT),
        str(video),
        "--crop", crop_spec,
        "--no-reveal",
    ]
    started = time.perf_counter()
    try:
        result = subprocess.run(command)
    except OSError as exc:
        error(f"[错误] 无法启动单视频处理: {exc}")
        return False, time.perf_counter() - started
    elapsed = time.perf_counter() - started
    if result.returncode == 0:
        say(f" [{index}/{total}] 完成: {video.name}  用时 {format_duration(elapsed)}")
        return True, elapsed
    error(f" [{index}/{total}] 失败: {video.name}  返回码 {result.returncode}")
    return False, elapsed


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    raw_args = sys.argv[1:] if argv is None else argv
    if len(raw_args) == 1 and raw_args[0] == "--version":
        say(f"HardSubOCR {APP_VERSION}")
        say(f"项目地址: {REPO_URL}")
        say(f"最新版下载: {RELEASES_URL}")
        return 0

    say(f"HardSubOCR {APP_VERSION} - 批量 OCR")
    say(f"项目地址: {REPO_URL}")
    say(f"最新版下载: {RELEASES_URL}")
    raw_paths = get_video_paths(raw_args)
    if not raw_paths:
        error("未提供视频文件或文件夹。")
        return 1
    videos = collect_videos(raw_paths)
    if not videos:
        error("没有找到支持的视频文件。")
        return 1

    if not ask_batch_confirmation(len(videos)):
        say("已取消。")
        return 0

    if not SINGLE_SCRIPT.is_file():
        error(f"[错误] 找不到单视频处理脚本: {SINGLE_SCRIPT}")
        return 1

    preview_work = make_workdir()
    try:
        bounds = choose_crop(videos[0], preview_work)
    except KeyboardInterrupt:
        say()
        error("已取消。")
        shutil.rmtree(preview_work, ignore_errors=True)
        return 1
    shutil.rmtree(preview_work, ignore_errors=True)

    crop_spec = ",".join(str(value) for value in bounds)
    say()
    say(f"[批量] 统一裁剪: 上={bounds[0]} 下={bounds[1]} 左={bounds[2]} 右={bounds[3]}")
    say(f"[批量] 将处理 {len(videos)} 个视频；后续视频不再预览。")
    say(f"[批量] 高召回提取 + GLM-OCR Q8 为当前固定配置。")

    success = 0
    failures: list[tuple[Path, int]] = []
    total_started = time.perf_counter()

    for index, video in enumerate(videos, 1):
        ok, elapsed = run_video(video, crop_spec, index, len(videos))
        if ok:
            success += 1
        else:
            failures.append((video, 1))

    total_seconds = time.perf_counter() - total_started
    say()
    say("=" * 60)
    say(f" [批量完成] 成功 {success} / 失败 {len(videos) - success}")
    say(f" 批量总耗时: {format_duration(total_seconds)}")
    if failures:
        say(" 失败视频:")
        for video, _ in failures:
            say(f"   {video}")
    say("=" * 60)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
