param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CommitMessageParts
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
    $branch = (& git rev-parse --abbrev-ref HEAD 2>$null | Select-Object -First 1)
    if ([string]::IsNullOrWhiteSpace($branch)) {
        Fail '无法读取当前 Git 分支。'
    }
    if ($branch -ne 'main') {
        Fail "当前分支是 '$branch'。本脚本只更新 main 分支。"
    }
    $remote = (& git remote get-url origin 2>$null | Select-Object -First 1)
    if ([string]::IsNullOrWhiteSpace($remote)) {
        Fail '没有配置 origin remote。'
    }

    $version = 'unknown'
    $versionPath = Join-Path $root 'VERSION'
    if (Test-Path -LiteralPath $versionPath) {
        $version = (Get-Content -LiteralPath $versionPath -Raw -Encoding UTF8).Trim()
    }

    Write-Host '============================================================'
    Write-Host " HardSubOCR GitHub 更新"
    Write-Host " 版本: $version"
    Write-Host " 分支: $branch"
    Write-Host " 远端: $remote"
    Write-Host '============================================================'

    $status = @(& git status --short)
    if ($status.Count -gt 0) {
        Write-Host ''
        Write-Host '当前源码变更:'
        $status | ForEach-Object { Write-Host "  $_" }
    } else {
        Write-Host '没有源码改动，检查是否有尚未推送的提交。'
    }

    & git add -A
    if ($LASTEXITCODE -ne 0) {
        Fail 'git add 失败。'
    }

    $staged = @(& git -c core.quotepath=false diff --cached --name-only)
    $staged = @($staged | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })

    if ($staged.Count -gt 0) {
        $largeFiles = @()
        foreach ($relative in $staged) {
            $fullPath = Join-Path $root ($relative -replace '/', '\')
            if (Test-Path -LiteralPath $fullPath -PathType Leaf) {
                $size = (Get-Item -LiteralPath $fullPath).Length
                if ($size -gt 50MB) {
                    $largeFiles += ('{0} ({1} MB)' -f $relative, [math]::Round($size / 1MB, 1))
                }
            }
        }
        if ($largeFiles.Count -gt 0) {
            & git reset | Out-Null
            Write-Host ''
            Write-Host '发现超过 50MB 的待提交文件，已取消提交：' -ForegroundColor Red
            $largeFiles | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
            Fail '请把大文件放入 .gitignore，或不要放入 Git。'
        }

        if ($CommitMessageParts -and $CommitMessageParts.Count -gt 0) {
            $message = ($CommitMessageParts -join ' ').Trim()
        } else {
            $now = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
            $message = "Update HardSubOCR $version $now"
        }
        if ([string]::IsNullOrWhiteSpace($message)) {
            $message = "Update HardSubOCR $version"
        }

        Write-Host ''
        Write-Host "提交信息: $message"
        & git commit -m $message
        if ($LASTEXITCODE -ne 0) {
            Fail 'git commit 失败。'
        }
        $commit = (& git rev-parse --short HEAD | Select-Object -First 1)
        Write-Host "已提交: $commit"
    } else {
        Write-Host '没有新的可提交内容。'
    }

    Write-Host ''
    Write-Host '正在推送到 GitHub...'
    & git push -u origin main
    if ($LASTEXITCODE -ne 0) {
        Fail 'git push 失败。请检查网络、远程权限或先手动处理远程更新。'
    }

    Write-Host ''
    Write-Host "GitHub 更新完成: https://github.com/fengye398-cpu/HardSubOCR"
    Write-Host "当前版本: $version"
    exit 0
}
catch {
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
