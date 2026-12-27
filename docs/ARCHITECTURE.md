# HardSubOCR 架构

## 总览

HardSubOCR 是一个本地硬字幕 OCR 工具。它不重新编码视频，也不修改源视频；目标是把烧录字幕转换为 SRT、语言审查报告和自动拆行结果。

```text
视频文件
  │
  ├─ FFmpeg：编码检测、必要的 AV1 → H.264 转换
  │
  ├─ VideoSubFinder：高召回提取带字幕的 RGB 图片
  │
  ├─ vsf_glm_ocr.py
  │     └─ CrispEmbed server + GLM-OCR Q8
  │           └─ 临时 SRT
  │
  ├─ SRT 处理链
  │     ├─ srt_bilingual_review.py
  │     ├─ srt_outlier_filter.py
  │     ├─ srt_duplicate_merge.py
  │     ├─ srt_credit_cleanup.py
  │     └─ srt_autosplit.py
  │
  └─ 最终 SRT + 运行报告
```

OCR worker 启动 CrispEmbed 时，以 CrispEmbed 自己的目录为工作目录，模型和请求图片都使用相对路径，避免原生程序无法处理中文绝对路径的问题。正式的 VideoSubFinder 提取开始前，主程序会调用一次 `--check-model` 预检；预检真正发送一张探测图片，确认 OCR 模型已加载，而不是只依赖 `/health`。

提取与 OCR 可以重叠执行，由 `hardsub_ocr_console.py` 协调；可用 `--no-overlap` 关闭。

## 模块

### `src/entry/hardsub_ocr_console.py`

单视频控制入口，负责：

- 参数解析、环境变量和工具路径解析；
- 视频编码检测与 AV1 预处理；
- VideoSubFinder 提取与 OCR 并行调度；
- 字幕检查、异常清理、重复合并、制作信息清理、自动拆行；
- 输出命名和“永不覆盖已有 SRT”的保护；
- 运行目录、时间记录和缓存清理；
- 预览图生成与交互式裁剪。

主要环境变量：

| 变量 | 作用 |
|---|---|
| `HARDSUB_FFMPEG` / `FFMPEG_PATH` / `FFMPEG` | FFmpeg 路径或目录 |
| `OCR_PREVIEW_OPEN=0` | 禁止自动打开预览图 |
| `HARDSUB_PROJECT_LIMIT` | 保留的 `ocr_projects/run_*` 数量 |
| `HARDSUB_PROJECTS_MAX_MB` | 项目缓存容量上限 |
| `OCR_TIME_LOG` | 耗时记录路径 |

### `src/entry/hardsub_ocr_batch.py`

批量入口：

- 接收多个视频文件或文件夹；
- 递归收集支持的视频；
- 在所有视频上复用同一个裁剪区域；
- 批量调用单视频入口。

### `src/ocr/vsf_glm_ocr.py`

OCR 桥接层：

- 读取 VideoSubFinder 输出的 RGBImages 目录；
- 解析图片文件名中的时间戳；
- 启动本地 CrispEmbed server；
- 将图片送入 GLM-OCR；
- 合并相邻相同文本并生成 SRT。

CrispEmbed 路径优先级：

1. `HARDSUB_CRISPEMBED`
2. `CRISPEMBED_DIR`
3. `<repo>/CrispEmbed`

### `src/srt/`

所有 SRT 工具只依赖 Python 标准库。

| 文件 | 职责 |
|---|---|
| `srt_bilingual_review.py` | 解析 SRT、语言分类、双语配对检查、逐行审查报告 |
| `srt_outlier_filter.py` | 异常字幕/背景碎片清理 |
| `srt_duplicate_merge.py` | 近似重复条目合并 |
| `srt_credit_cleanup.py` | 制作人员、版权/品牌信息清理 |
| `srt_autosplit.py` | 保守自动拆行 |

### `src/regression/`

含 `srt_regression_check.py`，用于对比生成的 SRT 与参考 SRT、检查漏条/额外条目、文本准确率、语言准确率、时间轴误差和关键文案。

私有测试视频、用例配置、基线和参考字幕不在公开仓库中。

## 输出策略

1. 最终 SRT 位于视频目录，与视频同名；
2. 如果同名或同语言 SRT 已存在，则加时间戳，禁止覆盖；
3. 审查报告、原始结果、自动拆行候选、拆行前版本和日志放入 `ocr_projects/run_*`；
4. 自动拆行结果会应用到最终 SRT；
5. 缓存自动清理只处理 `ocr_projects/run_*`，默认保留最近 5 个项目。

## 语言策略

- 中文、日文、英文、韩文使用不同语言检查规则；
- 韩语为低频兼容：可以审查、做韩中配对检查、清理异常，但不做韩语自动拆行；
- 自动拆行只处理符合安全条件的合并字幕；
- 拆行规则保持保守，避免改变已有正确字幕。

## 设计取舍

- **保守清理**：宁可少删，也不误删正常对白；
- **不自动改源**：源视频和已有 SRT 均不修改；
- **不自动检测最差帧**：裁剪由预览和人工判断决定；
- **外部大件不进 Git**：模型、FFmpeg、CrispEmbed、运行时不进入源码仓库；
- **回归数据私有**：测试视频和参考字幕不公开，避免版权和隐私问题。
