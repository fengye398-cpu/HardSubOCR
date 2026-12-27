# HardSubOCR 使用说明

## 1. 用途

把视频里的硬字幕提取成 SRT。当前支持：

- 中文
- 日文
- 英文
- 韩文（低频兼容）

输出还会包含语言审查、异常字幕清理、近似重复字幕合并、制作信息清理和自动拆行结果。只识别烧录在画面里的字幕；独立的 `.srt`、`.ass`、`.vtt` 字幕轨不会被读取。

## 2. 环境

- Windows 10 / Windows 11 64 位；不支持 macOS / Linux
- 支持 Vulkan 的显卡及驱动；本机 RTX 3050 Laptop 4GB 实测可运行，建议 8GB 以上显存
- 建议 16GB 内存、4 核以上 CPU、SSD，至少 10GB 可用空间（长视频建议 15–20GB）
- Python 3.10+（源码运行需要；便携包已自带）
- FFmpeg（便携包已自带；系统已有 FFmpeg 时可省略）
- VideoSubFinder CLI、CrispEmbed 服务端、GLM-OCR Q8 模型
- CrispEmbed 使用 Vulkan，不是 CUDA；CPU 回退速度很慢，不建议日常使用

本机实测环境和耗时表见 README 的“本机实测环境与耗时参考”：2 小时视频实测约 19 分钟，24 分钟动画约 4.5–5.5 分钟；正常对话、默认裁剪、720p–1080p 可按视频时长的 0.2–0.4 倍预留。长视频样本为 720p，1080p 长视频可能更慢。

外部组件不随仓库分发。推荐放到：

```text
<repo>/
  CrispEmbed/
    crispembed-server.exe
    models/glm-ocr-q8_0.gguf
  ffmpeg/
    ffmpeg.exe
  videosubfinder-cli-windows-x64/
    VideoSubFinderCli.exe
    settings/general_high_recall.cfg
  runtime/                  可选：便携 Python
```

如果使用系统 Python，`runtime` 可以不存在；两个 `.bat` 会优先使用 `runtime\python.exe`，不存在时回退到 `python`。

## 3. 外部程序查找规则

### FFmpeg

优先读取环境变量：

```text
HARDSUB_FFMPEG
FFMPEG_PATH
FFMPEG
```

可以填写 `ffmpeg.exe` 路径、包含 `ffmpeg.exe` 的目录，或者 PATH 中的命令名。未设置时才使用：

```text
<repo>\ffmpeg\ffmpeg.exe
<repo>\ffmpeg\bin\ffmpeg.exe
系统 PATH 中的 ffmpeg
```

实际路径会在运行时打印。

便携包默认包含 `ffmpeg\ffmpeg.exe`。如果系统已经安装 FFmpeg，可以删除便携包里的 `ffmpeg` 目录以减小体积；删除后必须设置 `HARDSUB_FFMPEG`，或者确保 `ffmpeg` 在系统 PATH 中，否则程序会在开始处理前报错退出。打包脚本支持用 `-WithoutFFmpeg` 直接生成不含 FFmpeg 的便携包。

### CrispEmbed

优先读取：

```text
HARDSUB_CRISPEMBED
CRISPEMBED_DIR
```

如果没有设置，默认使用：

```text
<repo>\CrispEmbed
```

需要包含：

```text
crispembed-server.exe
models\glm-ocr-q8_0.gguf
```

### VideoSubFinder

当前固定使用：

```text
<repo>\videosubfinder-cli-windows-x64\VideoSubFinderCli.exe
<repo>\videosubfinder-cli-windows-x64\settings\general_high_recall.cfg
```

### 中文路径兼容

CrispEmbed 的原生代码不能可靠处理中文绝对路径。程序现在会：

- 以 CrispEmbed 目录为工作目录；
- 把模型路径改成相对路径后启动 server；
- 发送 OCR 请求时把图片绝对路径转换成相对路径；
- 如果相对路径本身仍包含非 ASCII 字符，则在请求前报错。

因此默认包布局下，可以把整个程序放在中文目录（例如 `D:\下载\HardSubOCR`）中使用。

以下情况仍可能无法转换：

- CrispEmbed 和图片目录在不同盘符；
- 自定义的 `CrispEmbed` 目录或 `ocr_projects` 子目录中有中文；
- 模型文件名被改成非 ASCII 名称。

这些情况下程序会给出明确错误，而不会继续处理全部图片。

## 4. 运行

每次运行会显示当前版本号、项目地址和最新版下载地址；`--version` 和批量入口的 `--version` 也会显示这些信息。

### 单视频

```powershell
python src\entry\hardsub_ocr_console.py "video.mp4"
```

或者：

```powershell
.\runtime\python.exe src\entry\hardsub_ocr_console.py "video.mp4"
```

也可以把视频拖到 `开始OCR.bat` 上。

### 批量

```powershell
python src\entry\hardsub_ocr_batch.py "folder-or-video"
```

匹配规则：

- 参数可以是视频文件，也可以是文件夹；
- 文件夹会被递归扫描；
- 所有视频共用同一个裁剪区域；
- 只在第一个视频确认一次裁剪；
- 只适合字幕位置一致的同一部剧或同一合集。

## 5. 裁剪与预览

首次进入裁剪时，会等待输入预览时间，默认 30 秒。

菜单：

```text
1=上边界 2=下边界 3=左边界 4=右边界 5=外扩边距 6=预览时间
0=返回上一层
```

直接回车确认当前裁剪。

默认设置：

```text
上=80 下=100 左=0 右=100 外扩=2
```

有效边界为上边界减去外扩边距。默认有效上边界约为 78。

预览会生成：

```text
ocr_projects\run_*\preview.png
```

并自动打开。可以修改预览时间反复查看不同画面。

环境变量：

```text
OCR_PREVIEW_OPEN=0
```

可以禁止自动打开预览图。

### 三行字幕提示

如果视频里可能出现三行字幕，建议不要把上边界压得太低。可以先在可能的三行字幕时间点预览，再留出足够余量。例如默认的有效上边界 78 对三行字幕通常比 86 更安全。

## 6. 输出规则

对每个视频，最终 SRT 输出在视频所在目录：

```text
<视频名>.srt
```

如果同目录已经存在同名 `.srt`，或者存在同名的语言标记 SRT（例如 `.zh.srt`、`.ja.srt`）：

- 程序不会覆盖；
- 新结果会加时间戳；
- 例如：

```text
1-01.水たまり.mp4-混合文件_20261226_071526.srt
```

检查报告、原始 OCR 结果、自动拆行候选和运行日志位于：

```text
ocr_projects\run_<时间>_<编号>\
```

典型文件：

```text
result.srt
result.srt_review.txt
result.srt_autosplit.srt
result.srt_autosplit_changes.txt
pre_autosplit.srt
```

自动拆行候选如果存在，会复制到最终 SRT；拆行前版本会保留在 `pre_autosplit.srt`。

## 7. 处理流程

```text
视频
  → 裁剪/预览确认
  → CrispEmbed/GLM-OCR 模型预检
  → VideoSubFinder 高召回提取字幕画面
  → CrispEmbed + GLM-OCR 识别
  → 语言审查 / 换行报告
  → 异常字幕清理
  → 近似重复字幕合并
  → 制作人员信息清理
  → 自动拆行
  → 最终 SRT
```

模型预检在字幕提取开始前完成；如果 CrispEmbed 或模型不可用，程序会立即停止并保留预检日志，不会启动 VideoSubFinder。

提取和 OCR 默认并行执行。遇到异常时可以在单视频命令末尾加：

```text
--no-overlap
```

关闭并行，恢复串行流程，便于排查。

## 8. 异常字幕清理

生成 SRT 后，程序会检查整份字幕的语言分布。当英文+中文、中文+日文或中文+韩文双语条目占绝对多数时，会清理明显不是对话字幕的条目，例如：

- 片头品牌名；
- 数字；
- 包装标签；
- 图像描述；
- 制作人员信息；
- 版权标记；
- 背景中的单个字母/数字碎片；
- 带明显 ASCII 图形符号的屏幕图文碎片。

被删除和保留的非双语条目记录在：

```text
ocr_projects\run_*\outliers_removed.txt
```

该清理和自动拆行规则是保守规则，不保证覆盖所有非字幕画面。

## 9. 语言审查与自动拆行

- 语言模式包括中文、日文、英文、韩中；
- 韩语是低频兼容，不参与自动拆行；
- 自动拆行只对安全候选生效；
- 自动拆行规则已冻结，避免无提示地改变输出；
- 高/低置信度条目和拆行候选会记录在审查报告与 changes 文件中。

## 10. 缓存与清理

运行缓存位于：

```text
ocr_projects\run_*
```

启动和完成时会自动清理旧项目，默认：

```text
保留最近 5 个项目
最多 5120 MB
```

环境变量：

```text
HARDSUB_PROJECT_LIMIT=5
HARDSUB_PROJECTS_MAX_MB=5120
```

当前刚完成的运行不会在本次运行中被删除。

## 11. 格式兼容

实测通过的输入格式：

```text
H.264：MP4 / MKV / MOV / AVI / M4V / TS / FLV
HEVC / H.265：MP4
VP9：WebM
MPEG-4：MP4
MPEG-2：MPG
WMV2：WMV / ASF
AV1：自动转 H.264 后提取
```

VideoSubFinder 自带的解码器在 Windows 上无法直接读取 AV1 时，程序会先在当前运行目录把视频转成 H.264，再交给 VideoSubFinder。源视频不会被修改。

未列出的格式不保证；如果提取失败，可以先用 FFmpeg 转成 H.264 MP4。

## 12. 记录与测试

耗时记录默认写入：

```text
src\data\ocr_time_log.tsv
```

可通过以下环境变量修改：

```text
OCR_TIME_LOG
```

公开仓库不包含测试视频、测试参考 SRT、回归用例配置和基线文件。回归检查的配置方式见 [TESTING.md](TESTING.md)。

## 13. 常见问题

### 提示缺少 VCRUNTIME140.dll / MSVCP140.dll

安装 Microsoft Visual C++ Redistributable。便携发行版可以在 `redist` 中准备对应运行库。

### FFmpeg 找不到

设置：

```powershell
$env:HARDSUB_FFMPEG = "D:\path\to\ffmpeg.exe"
```

或者把 `ffmpeg.exe` 放到 `<repo>\ffmpeg\`。

### CrispEmbed 找不到

检查：

```text
<repo>\CrispEmbed\crispembed-server.exe
<repo>\CrispEmbed\models\glm-ocr-q8_0.gguf
```

或者设置：

```powershell
$env:HARDSUB_CRISPEMBED = "D:\path\to\CrispEmbed"
```

### 显卡没有 Vulkan 驱动

CrispEmbed 会尝试 CPU，但会明显变慢。请安装支持 Vulkan 的显卡驱动，或在能使用 Vulkan 的机器上运行。

### 字幕被裁掉一部分

这是裁剪上边界过高导致的。请降低上边界或增加外扩边距，并在字幕最多行的画面重新预览。程序不会自动检测“最差帧”。

## 14. 已知限制

- 韩语识别质量低于中文、日文和英文；
- 只支持 Windows；
- 不提供网页界面；
- 不保证所有非字幕画面都能清理；
- 视频清晰度、字体、背景和字幕行数都会影响 OCR；
- 没有模型或外部组件时无法运行完整 OCR 流程。

## 15. 许可

项目源代码采用 Apache-2.0。外部程序、模型和第三方库的许可证见：

```text
THIRD_PARTY_NOTICES.md
licenses\
```
