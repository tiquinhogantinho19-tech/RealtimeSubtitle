<#
.SYNOPSIS
    一键下载离线语音识别所需的模型文件（Silero VAD + SenseVoice int8 2024-07-17）。
.DESCRIPTION
    默认优先使用国内镜像（hf-mirror.com），失败时自动回退到 HuggingFace / GitHub Releases。
#>
param(
    [switch]$UseOfficial
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$modelsDir = Join-Path $root 'models'
$svDir = Join-Path $modelsDir 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17'

New-Item -ItemType Directory -Force $modelsDir | Out-Null
New-Item -ItemType Directory -Force $svDir | Out-Null

function Download-WithFallback {
    param(
        [string]$OutFile,
        [string[]]$Urls,
        [long]$MinBytes = 1024
    )
    if ((Test-Path $OutFile) -and ((Get-Item $OutFile).Length -ge $MinBytes)) {
        Write-Host "[Skip] Already exists: $OutFile"
        return
    }
    foreach ($u in $Urls) {
        Write-Host "[Download] $u -> $OutFile"
        & curl.exe -f -L --retry 3 --connect-timeout 20 --progress-bar -o "$OutFile.tmp" $u
        if (($LASTEXITCODE -eq 0) -and (Test-Path "$OutFile.tmp") -and ((Get-Item "$OutFile.tmp").Length -ge $MinBytes)) {
            Move-Item -Force "$OutFile.tmp" $OutFile
            Write-Host "[OK] $(Split-Path -Leaf $OutFile) ($((Get-Item $OutFile).Length) bytes)"
            return
        }
        Remove-Item -Force "$OutFile.tmp" -ErrorAction SilentlyContinue
        Write-Warning "Failed from $u, trying next mirror..."
    }
    throw "All download mirrors failed for $OutFile"
}

$vadUrls = @(
    'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx'
)
$hfBase = 'https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main'
$mirrorBase = 'https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main'

$bases = if ($UseOfficial) { @($hfBase, $mirrorBase) } else { @($mirrorBase, $hfBase) }

Download-WithFallback -OutFile (Join-Path $modelsDir 'silero_vad.onnx') -Urls $vadUrls -MinBytes 100000
Download-WithFallback -OutFile (Join-Path $svDir 'tokens.txt') -Urls ($bases | ForEach-Object { "$_/tokens.txt" }) -MinBytes 100000
Download-WithFallback -OutFile (Join-Path $svDir 'model.int8.onnx') -Urls ($bases | ForEach-Object { "$_/model.int8.onnx" }) -MinBytes 100000000

Write-Host "All offline models are ready in: $modelsDir"
