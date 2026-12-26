# Third-Party Notices

HardSubOCR 的**源代码**采用 Apache License 2.0。下列外部程序和模型不由本仓库分发，使用时需要从各自上游获取，并遵守其许可证。

## VideoSubFinder

- 项目：https://sourceforge.net/projects/videosubfinder/
- 许可证：GNU General Public License v2
- 仓库位置（不随 Git 分发）：`videosubfinder-cli-windows-x64/`
- 许可证文本：`licenses/VideoSubFinder/`

## CrispEmbed

- 项目：https://github.com/CrispStrobe/CrispEmbed
- 主要许可证：MIT
- 其中部分原生组件包含 Apache-2.0 代码；相关声明见：
  - `licenses/CrispEmbed/LICENSE`
  - `licenses/CrispEmbed/Apache-2.0.txt`
  - `licenses/CrispEmbed/NOTICE.marker`
  - `licenses/CrispEmbed/NOTICE.sheenbidi`
  - `licenses/CrispEmbed/NOTICE.teleocr`
  - `licenses/CrispEmbed/SheenBidi-LICENSE.txt`
- 仓库位置（不随 Git 分发）：`CrispEmbed/`

## GLM-OCR

- 项目：https://github.com/zai-org/GLM-OCR
- 许可证：Apache-2.0
- 许可证文本：`licenses/GLM-OCR/LICENSE`
- 模型权重不随本仓库分发；模型文件位置：
  - `CrispEmbed/models/glm-ocr-q8_0.gguf`

## FFmpeg

- 项目：https://ffmpeg.org/
- 当前便携环境使用的是 full build（GPLv3 构建）
- 许可证文本：`licenses/FFmpeg/GPLv3.txt`
- 仓库位置（不随 Git 分发）：`ffmpeg/`
- 如果重新分发该 FFmpeg 二进制，需要自行满足 GPLv3 的源文件和许可提供义务。

## Python

- 项目：https://www.python.org/
- 许可证：Python Software Foundation License
- 许可证文本：`licenses/Python/LICENSE.txt`
- 仓库位置（不随 Git 分发）：`runtime/`

## Microsoft Visual C++ Redistributable

- 仓库位置（不随 Git 分发）：`redist/`
- 其使用和再分发受 Microsoft 自身的许可条款约束。

## 说明

HardSubOCR 通过独立的子进程或本地服务访问上述外部程序。仓库中的源代码不包含这些外部程序的二进制文件，也不包含 GLM-OCR 模型权重。
