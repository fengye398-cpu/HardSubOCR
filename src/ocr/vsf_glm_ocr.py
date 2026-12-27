#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OCR VideoSubFinder RGBImages with CrispEmbed GLM-OCR and write an SRT.

The input must be VideoSubFinder's RGBImages folder. Filenames from
VideoSubFinder look like:
    0_04_55_000__0_04_57_032_0000008641920021619201080.jpeg
The first two groups are start and end timestamps.

This script uses a separately installed CrispEmbed server and keeps it alive
for the whole folder, so the GLM-OCR model is loaded only once.
CrispEmbed is not bundled in this repository. Set HARDSUB_CRISPEMBED (or
CRISPEMBED_DIR), or place it at <repo>/CrispEmbed.
The model and image arguments passed to the native server are relative to the
server working directory, which keeps Chinese installation paths working.
Use --check-model to start the server, probe the model, and exit.
It only uses the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

TIME_RE = re.compile(
    r"^(\d+)_(\d{2})_(\d{2})_(\d{3})__"
    r"(\d+)_(\d{2})_(\d{2})_(\d{3})_"
)

ROOT_DIR = Path(__file__).resolve().parents[2]
CRISP_ENV = os.environ.get("HARDSUB_CRISPEMBED") or os.environ.get("CRISPEMBED_DIR")
CRISP_DIR = Path(CRISP_ENV).expanduser() if CRISP_ENV else ROOT_DIR / "CrispEmbed"
DEFAULT_SERVER = CRISP_DIR / "crispembed-server.exe"
DEFAULT_MODEL = CRISP_DIR / "models" / "glm-ocr-q8_0.gguf"


class NativePathError(RuntimeError):
    """Raised when a path cannot be passed safely to the native OCR server."""


class OcrUnavailableError(RuntimeError):
    """Raised when the OCR server reports that its model is unavailable."""


def native_path(path: Path, base_dir: Path) -> str:
    """Return a path relative to the native server's working directory.

    CrispEmbed's native code does not consistently handle non-ASCII absolute
    paths on Windows.  Model and image names in the default layout are ASCII,
    so making them relative to the server's working directory avoids the
    problem even when the installed application lives under a Chinese folder.
    """
    try:
        relative = os.path.relpath(str(path), str(base_dir))
    except ValueError:
        relative = str(path)
    if not relative.isascii():
        raise NativePathError(
            "CrispEmbed 无法处理该非 ASCII 路径: "
            f"{relative}（原始路径: {path}）"
        )
    return relative.replace("\\", "/")


def write_probe_png(path: Path, width: int = 640, height: int = 480) -> None:
    """Write a small valid white PNG used for model-load preflight."""
    row = b"\x00" + (b"\xff" * width * 3)
    raw = row * height

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
        )
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def print_server_log_tail(log_path: Path, limit: int = 30) -> None:
    try:
        lines = log_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return
    if lines:
        print(f"[服务端日志] {log_path}")
        print("\n".join(lines[-limit:]))


def parse_timestamp_groups(groups) -> tuple[float, float]:
    h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(x) for x in groups)
    start = h1 * 3600 + m1 * 60 + s1 + ms1 / 1000.0
    end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000.0
    return start, end


def parse_image_times(path: Path) -> tuple[float, float] | None:
    match = TIME_RE.match(path.name)
    if not match:
        return None
    return parse_timestamp_groups(match.groups())


def srt_time(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def attach_kill_on_close_job(process: subprocess.Popen) -> int | None:
    """Make Windows kill the OCR server if this Python process dies.

    Closing a console window can terminate the Python parent abruptly, so its
    normal ``finally`` cleanup may never run. The OCR server would then remain
    alive and keep the GGUF model loaded in VRAM. Assigning it to a job object
    with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE prevents that orphan.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE
    ]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    info.BasicLimitInformation.LimitFlags = 0x00002000
    if not kernel32.SetInformationJobObject(
        job, 9, ctypes.byref(info), ctypes.sizeof(info)
    ):
        kernel32.CloseHandle(job)
        return None
    if not kernel32.AssignProcessToJobObject(
        job, wintypes.HANDLE(int(process._handle))
    ):
        kernel32.CloseHandle(job)
        return None
    return int(job)


def close_job_object(job: int | None) -> None:
    if sys.platform != "win32" or not job:
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(wintypes.HANDLE(job))


def wait_for_server(process: subprocess.Popen, port: int, timeout: float, log_path: Path) -> None:
    deadline = time.time() + timeout
    health_url = f"http://127.0.0.1:{port}/health"
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"CrispEmbed server exited with code {process.returncode}. "
                f"See {log_path}"
            )
        try:
            with urllib.request.urlopen(health_url, timeout=2) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"CrispEmbed server did not become ready within {timeout:.0f}s")


def ocr_image(
    port: int,
    image: Path,
    timeout: float,
    base_dir: Path,
) -> str:
    image_arg = native_path(image, base_dir)
    body = json.dumps({"image": image_arg}).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/ocr/model",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            raise OcrUnavailableError(
                "CrispEmbed OCR 服务不可用（HTTP 503），"
                "模型可能未加载"
            ) from exc
        raise
    payload = json.loads(raw)
    return str(
        payload.get("latex")
        or payload.get("text")
        or payload.get("full_text")
        or ""
    ).strip()


def clean_ocr_text(text: str) -> str:
    """Drop markdown fences and empty/symbol-only OCR artifacts."""
    kept: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("```"):
            continue
        if re.fullmatch(r"[-_—–=*~`]{2,}", line):
            continue
        kept.append(line)
    cleaned = "\n".join(kept).strip()
    if not any(ch.isalnum() for ch in cleaned):
        return ""
    return cleaned


def scan_images(images_dir: Path) -> list[tuple[float, float, Path]]:
    """Return timestamped images in deterministic chronological order."""
    images: list[tuple[float, float, Path]] = []
    if not images_dir.is_dir():
        return images
    for path in images_dir.iterdir():
        if not path.is_file():
            continue
        times = parse_image_times(path)
        if times is not None:
            images.append((*times, path))
    images.sort(key=lambda item: (item[0], item[1], item[2].name))
    return images


def merge_entries(raw_entries: list[dict]) -> list[dict]:
    """Sort OCR entries and merge adjacent identical subtitle texts.

    Watch mode can OCR images in whatever order they become complete.  Final
    sorting restores the same chronological merge behaviour as the original
    sequential implementation.
    """
    merged: list[dict] = []
    for entry in sorted(
        raw_entries,
        key=lambda item: (item["start"], item["end"], item["name"]),
    ):
        if merged:
            previous = merged[-1]
            if (
                normalize_text(previous["text"]) == normalize_text(entry["text"])
                and entry["start"] - previous["end"] <= 0.35
            ):
                previous["end"] = max(previous["end"], entry["end"])
                print(f"[合并] {srt_time(previous['start'])} {entry['text']!r}")
                continue
        merged.append(dict(entry))
    return merged


def write_stats(path: Path | None, data: dict) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"[警告] 无法写入 OCR 统计: {exc}")


def process_ordered(
    port: int,
    images: list[tuple[float, float, Path]],
    timeout: float,
    base_dir: Path,
) -> tuple[list[dict], float, int]:
    raw_entries: list[dict] = []
    request_seconds = 0.0
    failed = 0
    for index, (start, end, path) in enumerate(images, 1):
        if end <= start:
            print(f"[跳过] 时间无效: {path.name}")
            continue
        started = time.perf_counter()
        try:
            text = clean_ocr_text(ocr_image(port, path, timeout, base_dir))
        except (NativePathError, OcrUnavailableError):
            raise
        except Exception as exc:
            print(f"[失败] {path.name}: {exc}")
            failed += 1
            continue
        finally:
            request_seconds += time.perf_counter() - started
        if not text:
            print(f"[空文本] {path.name}")
            continue
        raw_entries.append(
            {"start": start, "end": end, "text": text, "name": path.name}
        )
        print(f"[{index}/{len(images)}] {srt_time(start)} {text!r}")
    return raw_entries, request_seconds, failed


def process_watch(
    port: int,
    images_dir: Path,
    done_marker: Path,
    timeout: float,
    base_dir: Path,
) -> tuple[list[dict], float, int]:
    """OCR new images while VideoSubFinder is still generating them.

    A file is processed only after its size stops changing between two scans
    and its mtime is at least 0.75 seconds old.  After the done marker appears
    all remaining files are processed immediately.  Failed requests are tried
    at most twice, matching the normal pipeline's failure handling.
    """
    raw_entries: list[dict] = []
    request_seconds = 0.0
    failed = 0
    processed: set[Path] = set()
    attempts: dict[Path, int] = {}
    last_sizes: dict[Path, int] = {}
    print("[并行] 等待 VideoSubFinder 生成字幕图片...")

    while True:
        done = done_marker.exists()
        files = scan_images(images_dir)
        ready: list[tuple[float, float, Path]] = []
        for start, end, path in files:
            if path in processed or attempts.get(path, 0) >= 2:
                continue
            if end <= start:
                processed.add(path)
                print(f"[跳过] 时间无效: {path.name}")
                continue
            if done:
                ready.append((start, end, path))
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size <= 0:
                continue
            previous_size = last_sizes.get(path)
            last_sizes[path] = stat.st_size
            if (
                previous_size == stat.st_size
                and time.time() - stat.st_mtime >= 0.75
            ):
                ready.append((start, end, path))

        if ready:
            for start, end, path in ready:
                if path in processed:
                    continue
                attempts[path] = attempts.get(path, 0) + 1
                started = time.perf_counter()
                try:
                    text = clean_ocr_text(
                        ocr_image(port, path, timeout, base_dir)
                    )
                except (NativePathError, OcrUnavailableError):
                    raise
                except Exception as exc:
                    print(f"[失败] {path.name}: {exc}")
                    failed += 1
                    continue
                finally:
                    request_seconds += time.perf_counter() - started
                if not text:
                    print(f"[空文本] {path.name}")
                    processed.add(path)
                    continue
                raw_entries.append(
                    {"start": start, "end": end, "text": text, "name": path.name}
                )
                processed.add(path)
                print(f"[并行] {srt_time(start)} {text!r}")
            continue

        if done:
            unresolved = [
                path
                for _, _, path in files
                if path not in processed and attempts.get(path, 0) < 2
            ]
            if not unresolved:
                break
        time.sleep(0.5)

    return raw_entries, request_seconds, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="?", help="VideoSubFinder RGBImages folder")
    parser.add_argument("-o", "--output", help="Output .srt path")
    parser.add_argument(
        "--check-model",
        action="store_true",
        help="Only start CrispEmbed, verify the OCR model, then exit",
    )
    parser.add_argument(
        "--server",
        default=str(DEFAULT_SERVER),
        help="crispembed-server.exe path",
    )
    parser.add_argument("--timeout", type=float, default=180.0, help="OCR request timeout in seconds")
    parser.add_argument("--startup-timeout", type=float, default=180.0, help="Server startup timeout")
    parser.add_argument("--limit", type=int, default=0, help="Only process the first N images (0 = all)")
    parser.add_argument(
        "--watch-done",
        help="Watch mode: process images as they appear and finish when this marker file exists",
    )
    parser.add_argument(
        "--stats-file",
        help="Write OCR request/startup statistics as JSON to this file",
    )
    parser.add_argument("--keep-server-log", action="store_true", help="Keep the server log file")
    args = parser.parse_args(argv)

    check_model = args.check_model
    if not check_model and not args.images:
        print("[错误] 缺少 VideoSubFinder RGBImages 文件夹")
        return 1
    if check_model and not args.output:
        print("[错误] --check-model 需要 -o/--output 指定日志路径前缀")
        return 1

    images_dir = (
        Path(args.images).expanduser().resolve()
        if args.images
        else None
    )
    watch_done = (
        Path(args.watch_done).expanduser().resolve()
        if args.watch_done and not check_model
        else None
    )
    stats_path = (
        Path(args.stats_file).expanduser().resolve()
        if args.stats_file
        else None
    )
    if not check_model and watch_done is None and not images_dir.is_dir():
        print(f"[错误] 文件夹不存在: {images_dir}")
        return 1

    server = Path(args.server).expanduser().resolve()
    model = DEFAULT_MODEL.resolve()
    if not server.is_file():
        print(f"[错误] CrispEmbed server 不存在: {server}")
        return 1
    if not model.is_file():
        print(f"[错误] OCR 模型不存在: {model}")
        return 1
    print(f"[OCR模型] {model}")

    if args.output:
        output = Path(args.output).expanduser().resolve()
    elif images_dir is not None:
        output = images_dir.parent / "glm_ocr.srt"
    else:
        print("[错误] 缺少 -o/--output")
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)

    images: list[tuple[float, float, Path]] = []
    if not check_model and watch_done is None:
        images = scan_images(images_dir)
        if args.limit > 0:
            images = images[: args.limit]
        if not images:
            print("[错误] 没有找到带时间戳的 VideoSubFinder 图片")
            return 1

    server_cwd = server.parent
    try:
        model_arg = native_path(model, server_cwd)
    except NativePathError as exc:
        print(f"[错误] {exc}")
        return 2

    port = free_port()
    log_path = output.with_suffix(output.suffix + ".server.log")
    server_log = open(log_path, "w", encoding="utf-8", errors="replace")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    command = [
        str(server),
        "--ocr", model_arg,
        "--host", "127.0.0.1",
        "--port", str(port),
    ]
    print(f"[启动] GLM-OCR server (port {port}) ...")
    process = subprocess.Popen(
        command,
        cwd=str(server_cwd),
        stdout=server_log,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    job = attach_kill_on_close_job(process)

    raw_entries: list[dict] = []
    request_seconds = 0.0
    failed = 0
    startup_seconds = 0.0
    check_passed = False
    path_error: str | None = None
    unavailable_error: str | None = None
    run_error: str | None = None
    probe_path: Path | None = None
    try:
        try:
            startup_started = time.perf_counter()
            wait_for_server(process, port, args.startup_timeout, log_path)
            startup_seconds = time.perf_counter() - startup_started
            if check_model:
                probe_path = output.parent / f".ocr_probe_{os.getpid()}.png"
                write_probe_png(probe_path)
                clean_ocr_text(
                    ocr_image(
                        port,
                        probe_path,
                        min(args.timeout, 60.0),
                        server_cwd,
                    )
                )
                check_passed = True
                print("[预检] CrispEmbed/GLM-OCR 模型加载成功")
            elif watch_done is not None:
                raw_entries, request_seconds, failed = process_watch(
                    port,
                    images_dir,
                    watch_done,
                    args.timeout,
                    server_cwd,
                )
            else:
                print(f"[开始] 共 {len(images)} 张字幕图片")
                raw_entries, request_seconds, failed = process_ordered(
                    port,
                    images,
                    args.timeout,
                    server_cwd,
                )
        except NativePathError as exc:
            path_error = str(exc)
        except OcrUnavailableError as exc:
            unavailable_error = str(exc)
        except Exception as exc:
            run_error = f"{type(exc).__name__}: {exc}"
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        server_log.close()
        close_job_object(job)
        if probe_path is not None:
            try:
                probe_path.unlink()
            except OSError:
                pass

    if path_error:
        print(f"[错误] {path_error}")
        print_server_log_tail(log_path)
        return 2
    if unavailable_error:
        print(f"[错误] {unavailable_error}")
        print_server_log_tail(log_path)
        return 2
    if check_model:
        if run_error or not check_passed:
            print(f"[错误] CrispEmbed/GLM-OCR 模型预检失败: {run_error or '未知错误'}")
            print_server_log_tail(log_path)
            return 2
        if not args.keep_server_log:
            try:
                log_path.unlink()
            except OSError:
                pass
        return 0
    if run_error:
        print(f"[错误] OCR 服务错误: {run_error}")
        print_server_log_tail(log_path)
        return 1

    entries = merge_entries(raw_entries)
    write_stats(
        stats_path,
        {
            "mode": "watch" if watch_done is not None else "normal",
            "ocr_request_seconds": round(request_seconds, 3),
            "server_startup_seconds": round(startup_seconds, 3),
            "raw_entries": len(raw_entries),
            "merged_entries": len(entries),
            "failed_requests": failed,
            "images_expected": len(images) if watch_done is None else None,
        },
    )
    if not entries:
        print("[错误] 未得到任何 OCR 文本")
        return 1

    lines: list[str] = []
    for number, entry in enumerate(entries, 1):
        lines.append(str(number))
        lines.append(f"{srt_time(entry['start'])} --> {srt_time(entry['end'])}")
        lines.append(entry["text"])
        lines.append("")
    output.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[完成] {len(entries)} 条字幕 → {output}")
    if not args.keep_server_log and log_path.exists():
        try:
            log_path.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
