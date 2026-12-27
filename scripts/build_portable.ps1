param(
    [switch]$SkipPreflight,
    [switch]$WithoutFFmpeg
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

function Fail([string]$Message) {
    Write-Host "[错误] $Message" -ForegroundColor Red
    exit 1
}

try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Fail '未找到 git。'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $root '.git'))) {
        Fail '当前目录不是 Git 仓库。'
    }

    $versionPath = Join-Path $root 'VERSION'
    if (-not (Test-Path -LiteralPath $versionPath)) {
        Fail '找不到 VERSION 文件。'
    }
    $version = (Get-Content -LiteralPath $versionPath -Raw -Encoding UTF8).Trim()
    if ([string]::IsNullOrWhiteSpace($version)) {
        Fail 'VERSION 文件为空。'
    }

    $entryPath = Join-Path $root 'src\entry\hardsub_ocr_console.py'
    $entryText = Get-Content -LiteralPath $entryPath -Raw -Encoding UTF8
    $appVersionPattern = 'APP_VERSION\s*=\s*"' + [regex]::Escape($version) + '"'
    if ($entryText -notmatch $appVersionPattern) {
        Fail "VERSION ($version) 与代码里的 APP_VERSION 不一致。"
    }

    $components = @(
        'CrispEmbed',
        'ffmpeg',
        'runtime',
        'videosubfinder-cli-windows-x64',
        'redist'
    )
    if ($WithoutFFmpeg) {
        $components = @($components | Where-Object { $_ -ne 'ffmpeg' })
    }
    foreach ($component in $components) {
        $componentPath = Join-Path $root $component
        if (-not (Test-Path -LiteralPath $componentPath -PathType Container)) {
            Fail "缺少运行组件目录: $component"
        }
    }

    $dist = Join-Path $root 'dist'
    $folderName = "HardSubOCR-$version-portable-win64"
    $stage = Join-Path $dist $folderName
    $zip = Join-Path $dist ($folderName + '.zip')
    $hashFile = $zip + '.sha256'

    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
    if (Test-Path -LiteralPath $zip) {
        Remove-Item -LiteralPath $zip -Force
    }
    New-Item -ItemType Directory -Path $stage -Force | Out-Null

    $ffmpegMode = if ($WithoutFFmpeg) { '不包含，使用系统 FFmpeg' } else { '包含（可删除，改用系统 FFmpeg）' }
    Write-Host '============================================================'
    Write-Host " HardSubOCR 便携发行包"
    Write-Host " 版本: $version"
    Write-Host " FFmpeg: $ffmpegMode"
    Write-Host " 输出: $dist"
    Write-Host '============================================================'

    $excludeExact = @(
        '.gitignore',
        '.gitattributes',
        '一键更新GitHub.bat',
        '一键压缩分发包.bat',
        '便携版说明.txt'
    )
    $publicFiles = @(
        & git -C $root -c core.quotepath=false ls-files --cached --others --exclude-standard
    )
    if ($LASTEXITCODE -ne 0) {
        Fail '无法读取 Git 文件列表。'
    }

    Write-Host '[1/5] 复制公开源码与文档...'
    foreach ($relative in $publicFiles) {
        if ([string]::IsNullOrWhiteSpace($relative)) {
            continue
        }
        $relative = $relative.Trim()
        if ($relative.StartsWith('scripts/')) {
            continue
        }
        if ($excludeExact -contains $relative) {
            continue
        }
        $source = Join-Path $root ($relative -replace '/', '\')
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            continue
        }
        $destination = Join-Path $stage ($relative -replace '/', '\')
        $parent = Split-Path -Parent $destination
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination -Force
    }

    Write-Host '[2/5] 复制运行组件...'
    foreach ($component in $components) {
        Copy-Item -LiteralPath (Join-Path $root $component) `
            -Destination (Join-Path $stage $component) -Recurse -Force
    }

    Write-Host '[3/5] 清理运行缓存并写入便携版说明...'
    Get-ChildItem -LiteralPath $stage -Recurse -Directory -Filter '__pycache__' `
        -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Get-ChildItem -LiteralPath $stage -Recurse -File -Filter '*.pyc' `
        -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue

    $ffmpegLine = if ($WithoutFFmpeg) {
        '- ffmpeg/                           未包含（使用系统 FFmpeg，见下方说明）'
    } else {
        '- ffmpeg/                           FFmpeg（系统已有 FFmpeg 时可删除）'
    }
    $ffmpegNote = if ($WithoutFFmpeg) {
        '- 本包未包含 FFmpeg。运行前请设置 HARDSUB_FFMPEG 指向 ffmpeg.exe，或把 ffmpeg 加入系统 PATH。'
    } else {
        '- 本包包含 FFmpeg。如果系统已经安装 FFmpeg，可以删除 ffmpeg 目录以减小体积；删除后请设置 HARDSUB_FFMPEG，或把 ffmpeg 加入系统 PATH。'
    }
    $note = @"
HardSubOCR $version Windows x64 便携版
========================================

本包由源码仓库自动构建，包含以下组件：
- runtime/                          便携 Python
- CrispEmbed/                       CrispEmbed server 与 GLM-OCR Q8 模型
$ffmpegLine
- videosubfinder-cli-windows-x64/   VideoSubFinder CLI
- redist/                           VC++ 运行库

使用方法：
1. 将压缩包解压到一个目录。
2. 把视频文件拖到“开始OCR.bat”上。
3. 首次运行会询问预览时间并生成预览，确认裁剪区域后开始处理。
4. 也可以命令行运行：
   runtime\python.exe src\entry\hardsub_ocr_console.py video.mp4

说明：
- 每次运行会显示 HardSubOCR 版本号。
- 默认包布局下支持中文安装目录；启动前会预检 CrispEmbed/GLM-OCR 模型。
- 如果模型预检失败，程序会在字幕提取前停止，不会处理整部视频。
$ffmpegNote
- 不要删除 CrispEmbed、runtime、videosubfinder-cli-windows-x64 等必需组件。
- 本包不包含测试视频、实验日志和内部开发文档。
- 外部组件许可证见 THIRD_PARTY_NOTICES.md 和 licenses/。
"@
    [System.IO.File]::WriteAllText(
        (Join-Path $stage '便携版说明.txt'),
        $note + "`r`n",
        [System.Text.UTF8Encoding]::new($false)
    )

    $required = @(
        '开始OCR.bat',
        '开始批量OCR.bat',
        '便携版说明.txt',
        'CrispEmbed\crispembed-server.exe',
        'CrispEmbed\models\glm-ocr-q8_0.gguf',
        'videosubfinder-cli-windows-x64\VideoSubFinderCli.exe',
        'videosubfinder-cli-windows-x64\settings\general_high_recall.cfg',
        'runtime\python.exe',
        'redist\vc_redist.x64.exe'
    )
    if (-not $WithoutFFmpeg) {
        $required += 'ffmpeg\ffmpeg.exe'
    }
    $missing = @()
    foreach ($relative in $required) {
        if (-not (Test-Path -LiteralPath (Join-Path $stage $relative))) {
            $missing += $relative
        }
    }
    if ($missing.Count -gt 0) {
        Fail ('缺少必要文件：' + ($missing -join ', '))
    }

    Write-Host '[4/5] 构建压缩包...'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $stage,
        $zip,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )

    if (-not (Test-Path -LiteralPath $zip -PathType Leaf)) {
        Fail '压缩包没有生成。'
    }

    $archive = [System.IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName -replace '\\', '/' })
    } finally {
        $archive.Dispose()
    }
    $missingInZip = @()
    foreach ($relative in $required) {
        $entryName = "$folderName/" + ($relative -replace '\\', '/')
        if ($names -notcontains $entryName) {
            $missingInZip += $entryName
        }
    }
    if ($missingInZip.Count -gt 0) {
        Fail ('压缩包缺少必要文件：' + ($missingInZip -join ', '))
    }

    $relativeNames = @(
        $names | Where-Object {
            $_.StartsWith($folderName + '/') -and $_.Length -gt ($folderName.Length + 1)
        } | ForEach-Object {
            $_.Substring($folderName.Length + 1)
        }
    )
    $forbiddenPatterns = @(
        '^使用说明\.txt$',
        '^docs/(OCR模型升级与多语言开发计划|VSE风格非字幕过滤测试报告|回归测试记录|模型对比测试与选型封存_20261226|韩语兼容说明_20261226)',
        '^docs/Qwen_GLM模型对比_20261226\.zip$',
        '^src/data/',
        '^src/regression/regression_srt_(cases|baseline)\.json$',
        '(^|/)__pycache__/'
    )
    $forbidden = @()
    foreach ($pattern in $forbiddenPatterns) {
        $forbidden += @($relativeNames | Where-Object { $_ -match $pattern })
    }
    if ($forbidden.Count -gt 0) {
        Fail ('压缩包包含不应分发的内部文件：' + (($forbidden | Sort-Object -Unique) -join ', '))
    }

    Write-Host '[5/5] 生成 SHA256...'
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
    [System.IO.File]::WriteAllText(
        $hashFile,
        "$hash  $folderName.zip`r`n",
        [System.Text.Encoding]::ASCII
    )

    if (-not $SkipPreflight) {
        Write-Host ''
        Write-Host '[预检] 验证便携包里的 CrispEmbed/GLM-OCR 模型...'
        $preflightOutput = Join-Path $dist '.package_preflight.srt'
        $preflightLog = $preflightOutput + '.server.log'
        foreach ($path in @($preflightOutput, $preflightLog)) {
            if (Test-Path -LiteralPath $path) {
                Remove-Item -LiteralPath $path -Force
            }
        }
        & (Join-Path $stage 'runtime\python.exe') `
            (Join-Path $stage 'src\ocr\vsf_glm_ocr.py') `
            --check-model -o $preflightOutput
        if ($LASTEXITCODE -ne 0) {
            foreach ($path in @($zip, $hashFile)) {
                if (Test-Path -LiteralPath $path) {
                    Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
                }
            }
            Fail "便携包模型预检失败。日志: $preflightLog"
        }
        foreach ($path in @($preflightOutput, $preflightLog)) {
            if (Test-Path -LiteralPath $path) {
                Remove-Item -LiteralPath $path -Force
            }
        }
    } else {
        Write-Host '[跳过] 未执行模型预检。'
    }

    Write-Host ''
    Write-Host '============================================================'
    Write-Host ' 打包完成'
    Write-Host " 目录: $stage"
    Write-Host " 压缩包: $zip"
    Write-Host " SHA256: $hash"
    Write-Host " 校验文件: $hashFile"
    Write-Host '============================================================'
    exit 0
}
catch {
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
