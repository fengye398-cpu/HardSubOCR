# HardSubOCR

把视频里的**烧录硬字幕**提取成 SRT 的本地 OCR 工具。

- 支持中文、日文、英文、韩文硬字幕
- 使用 [VideoSubFinder](https://sourceforge.net/projects/videosubfinder/) 提取字幕画面
- 使用 [CrispEmbed](https://github.com/CrispStrobe/CrispEmbed) + GLM-OCR Q8 识别
- 全程本地处理，不上传视频、不联网
- 仅依赖 Python 标准库；外部程序单独准备

当前开源版本：**0.1.2**  
项目地址：[https://github.com/fengye398-cpu/HardSubOCR](https://github.com/fengye398-cpu/HardSubOCR)  
许可证：**Apache-2.0**

程序每次运行都会在启动横幅显示当前版本号和项目地址。

## 功能

- 单视频交互式处理
- 批量处理字幕位置一致的视频
- 按语言审查字幕：中文、日文、英文、韩文
- 清理异常字幕、近似重复字幕、制作人员信息
- 自动拆行并生成检查报告
- 默认布局下兼容中文安装目录
- 启动前自动预检 CrispEmbed/GLM-OCR 模型，失败时立即停止
- 不修改源视频文件
- 最终只输出一个 SRT；不会覆盖已有的同名或同语言 SRT
- 运行缓存自动清理，默认保留最近 5 个项目 / 5120 MB 数据

## 重要说明：本仓库不包含的东西

以下内容**不在 Git 仓库中**，需要自行获取并放到约定位置：

```text
CrispEmbed/
  crispembed-server.exe
  models/glm-ocr-q8_0.gguf

ffmpeg/
  ffmpeg.exe

videosubfinder-cli-windows-x64/
  VideoSubFinderCli.exe
  settings/general_high_recall.cfg

runtime/                         可选：便携 Python 运行时
```

测试视频、模型权重、OCR 结果、实验数据和个人运行记录也不在仓库中。

这些外部组件的版权和许可证归各自作者所有，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [licenses/](licenses/)。

## 系统要求

- Windows 10 / Windows 11 64 位；不支持 macOS / Linux。
- 需要支持 Vulkan 的显卡和驱动；**CrispEmbed 使用 Vulkan，不是 CUDA**。本机 RTX 3050 Laptop 4GB 显存实测可运行；大裁剪或全屏图片可能显存不足，建议 8GB 以上显存更稳妥。
- 建议 16GB 内存；8GB 及以下不建议。
- 建议 4 核以上 CPU；本机为 i5-11400H，6 核 12 线程。
- 建议 SSD，至少 10GB 可用磁盘空间；处理长视频建议预留 15–20GB。
- 便携包已包含 Python 3.10.10、FFmpeg、VideoSubFinder、CrispEmbed、GLM-OCR Q8 模型和 VC++ 运行库，不需要单独安装 Python、CUDA 或联网。
- 源码运行需要 Python 3.10 或更高版本，并准备上文列出的外部组件目录。
- FFmpeg 可以按需省略：便携包默认包含 `ffmpeg/`；系统已有 FFmpeg 时可删除该目录，并设置 `HARDSUB_FFMPEG` 或确保 `ffmpeg` 在 PATH 中。
- 没有可用 Vulkan 时，CrispEmbed 会尝试使用 CPU，但速度会非常慢，不建议作为日常运行方式。

## 本机实测环境与耗时参考

以下为当前开发机的真实配置和实际运行记录，供评估配置和预留时间时参考。

开发机配置：

- Windows 10 专业版 22H2（Build 19045，64 位）
- Intel Core i5-11400H，6 核 12 线程
- 16GB 内存
- NVIDIA GeForce RTX 3050 Laptop GPU，4GB 显存，NVIDIA 驱动 621.47，Vulkan
- Samsung NVMe SSD（512GB）
- 便携 Python 3.10.10
- CrispEmbed GLM-OCR Q8

实测耗时（从拖拽视频到最终 SRT）：

| 视频时长 | 分辨率 | 样本内容 | 实测总耗时 |
| --- | --- | --- | --- |
| 1:58:59 | 1280x720 | 访谈，约 3825 条字幕 | **19:12** |
| 24:45 | 368p–720p | 动画/剧集，多个样本 | **4:34–5:34** |
| 10:15 | 1030x720 | 韩语动画，212 条字幕 | **3:01–5:48** |
| 10:21 | 1280x720 | 美食节目 | **4:42–5:41** |
| 5:12 | 1920x1080 | 动画，47 条字幕 | **1:24–2:38** |

说明：

- 总耗时是“拖拽视频→最终 SRT”的实际时间，包含预览、确认或调整裁剪时的等待；提取和 OCR 并行执行。
- 当前版本每次运行还会做一次模型预检，通常只增加几秒钟。
- 实际时间主要受字幕变化次数、分辨率、裁剪区域、GPU/驱动、字幕密度和后台负载影响；上表只是同一台机器的样本，不是性能保证。

按实测结果，正常对话字幕、默认裁剪、720p–1080p 视频可粗略按 **视频时长的 0.2–0.4 倍**（偏保守）预留时间。长视频样本为 720p，1080p 长视频可能更慢：

| 视频时长 | 预计耗时（参考） |
| --- | --- |
| 30 分钟 | 约 6–12 分钟 |
| 1 小时 | 约 12–24 分钟 |
| 2 小时 | 约 24–48 分钟（本机 1:58:59 样本实测 19:12） |
| 3 小时 | 约 36–72 分钟 |

短片段、字幕变化少的视频会更快；字幕密集、高分辨率、裁剪范围大或 GPU 较弱时会明显更慢。

## 仓库结构

```text
src/
  entry/
    hardsub_ocr_console.py       单视频入口
    hardsub_ocr_batch.py         批量入口
  ocr/
    vsf_glm_ocr.py               VideoSubFinder 画面 + CrispEmbed OCR
  srt/
    srt_bilingual_review.py      语言审查和逐行审查
    srt_outlier_filter.py        异常字幕清理
    srt_duplicate_merge.py       近似重复字幕合并
    srt_credit_cleanup.py        制作信息清理
    srt_autosplit.py             自动拆行
  regression/
    srt_regression_check.py      SRT 回归检查
    README.md                    回归检查配置说明

docs/
  USAGE.md                       详细使用说明
  ARCHITECTURE.md                工作流与模块说明
  TESTING.md                     测试说明
  VSF_CONFIG_SELECTION.md        VSF 高召回/普通配置对比与选择记录

licenses/                        第三方许可证和声明
开始OCR.bat                      单视频 Windows 启动器
开始批量OCR.bat                  批量 Windows 启动器
```

## 快速开始

### 1. 准备外部组件

把外部程序放到仓库根目录：

```text
<repo>/
  CrispEmbed/
  ffmpeg/
  videosubfinder-cli-windows-x64/
```

也可以只设置环境变量，不必搬目录：

```powershell
$env:HARDSUB_CRISPEMBED = "D:\path\to\CrispEmbed"
$env:HARDSUB_FFMPEG = "D:\path\to\ffmpeg.exe"
```

`VideoSubFinder` 目前固定从仓库根目录的 `videosubfinder-cli-windows-x64\VideoSubFinderCli.exe` 查找。

### 2. 运行单视频

使用系统 Python：

```powershell
python src/entry/hardsub_ocr_console.py "video.mp4"
```

如果仓库里有便携 Python：

```powershell
.\runtime\python.exe src\entry\hardsub_ocr_console.py "video.mp4"
```

也可以把视频拖到 `开始OCR.bat` 上运行。

### 3. 运行批量处理

```powershell
python src/entry/hardsub_ocr_batch.py "folder-or-video1" "folder-or-video2"
```

批量模式要求所有视频字幕位置一致，只在第一个视频确认一次裁剪区域。

### 4. 查看版本

```powershell
python src/entry/hardsub_ocr_console.py --version
```

## 常用参数

```text
--version              显示版本号和项目地址
--crop 上,下,左,右      直接指定有效裁剪区域，跳过交互式选择
--no-reveal            完成后不打开输出目录
--no-overlap           关闭提取与 OCR 并行，便于排查问题
```

## 输出位置

单个视频处理后：

- 最终 SRT 保存在**视频所在目录**，与视频同名；
- 如果视频目录已有同名 `.srt` 或语言标记 SRT，新输出会加时间戳，绝不覆盖旧文件；
- 检查报告、原始结果、自动拆行文件和运行日志保存在：

```text
ocr_projects\run_<时间>_<编号>\
```

例如：

```text
review.txt
raw.srt
_autosplit.srt
_autosplit_changes.txt
pre_autosplit.srt
```

自动拆行结果会应用到最终 SRT。

## 语言和格式

支持：

- 中文
- 日文
- 英文
- 韩文（低频兼容；不做韩语自动拆行）

只识别画面中烧录的字幕；独立的 `.srt`、`.ass`、`.vtt` 字幕轨不会被自动读取。

输入视频格式取决于 VideoSubFinder 和 FFmpeg。当前环境实测可用：

```text
H.264: MP4 / MKV / MOV / AVI / M4V / TS / FLV
HEVC / H.265: MP4
VP9: WebM
MPEG-4: MP4
MPEG-2: MPG
WMV2: WMV / ASF
AV1: 自动转 H.264 后处理
```

## 限制

- 硬字幕 OCR 的质量取决于字幕清晰度、字体、背景和视频分辨率；
- 韩语是低频兼容，不保证和中文/日文/英文同等质量；
- 不提供自动删除非字幕画面的通用模型，异常清理依赖字幕语言分布和规则；
- 本仓库不包含测试视频和模型，回归门禁需要自行准备测试材料；
- 目前只支持 Windows。

## 测试

回归检查脚本在：

```text
src/regression/srt_regression_check.py
```

公开仓库不包含私有测试视频、测试参考 SRT、用例配置和基线文件。配置方式见 [docs/TESTING.md](docs/TESTING.md)。

VideoSubFinder 高召回配置和普通配置的对比及最终选择记录见 [docs/VSF_CONFIG_SELECTION.md](docs/VSF_CONFIG_SELECTION.md)。

基础语法检查：

```powershell
python -m compileall src
```

## 许可证

本项目代码采用 [Apache License 2.0](LICENSE)。

外部程序和模型不属于本仓库代码，不随本仓库分发：

- CrispEmbed：MIT 及其他第三方许可证，见 [licenses/CrispEmbed/](licenses/CrispEmbed/)
- GLM-OCR：Apache-2.0，见 [licenses/GLM-OCR/](licenses/GLM-OCR/)
- FFmpeg：当前使用的构建为 GPLv3，见 [licenses/FFmpeg/](licenses/FFmpeg/)
- VideoSubFinder：GPLv2，见 [licenses/VideoSubFinder/](licenses/VideoSubFinder/)
- Python：PSF License，见 [licenses/Python/](licenses/Python/)

详细说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 致谢

- [VideoSubFinder](https://sourceforge.net/projects/videosubfinder/)
- [CrispEmbed](https://github.com/CrispStrobe/CrispEmbed)
- [GLM-OCR](https://github.com/zai-org/GLM-OCR)
- [FFmpeg](https://ffmpeg.org/)
