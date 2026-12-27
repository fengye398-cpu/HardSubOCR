# 维护者脚本

这些脚本只用于源码仓库维护，不进入便携发行包。

## 一键更新 GitHub

```text
一键更新GitHub.bat
```

流程：

- 检查当前分支是否为 `main`；
- `git add -A`；
- 拒绝超过 50MB 的待提交文件；
- 自动生成提交信息，或使用传入的文字；
- `git push -u origin main`。

可选传入提交信息：

```powershell
.\一键更新GitHub.bat "Fix OCR path handling"
```

脚本不会创建 Release，也不会上传便携包。

## 一键压缩分发包

```text
一键压缩分发包.bat
```

流程：

- 从当前工作区读取公开源码和文档；
- 自动排除 `.gitignore` 里的测试视频、模型对比资料、内部文档、回归数据和私有日志；
- 复制运行组件：
  - `CrispEmbed`
  - `ffmpeg`
  - `runtime`
  - `videosubfinder-cli-windows-x64`
  - `redist`
- 生成 `便携版说明.txt`；
- 检查运行必需文件；
- 默认执行 CrispEmbed/GLM-OCR 模型预检；
- 生成带顶层目录的 ZIP 和 SHA256 文件。

输出位置：

```text
dist\HardSubOCR-<VERSION>-portable-win64\
dist\HardSubOCR-<VERSION>-portable-win64.zip
dist\HardSubOCR-<VERSION>-portable-win64.zip.sha256
```

如果当前机器暂时不方便占用 GPU，可跳过预检：

```powershell
.\一键压缩分发包.bat -SkipPreflight
```

压缩包仍会检查必需文件和禁止分发的内部文件。
