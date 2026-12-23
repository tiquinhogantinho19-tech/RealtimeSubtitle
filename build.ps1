param(
    [switch]$UseOfficialMirror
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$py = if (Test-Path '.\.venv\Scripts\python.exe') { '.\.venv\Scripts\python.exe' } else { 'python' }

# 如缺少离线模型则自动下载
$vad = 'models\silero_vad.onnx'
$sv = Get-ChildItem models -Directory -Filter '*sense-voice*2024-07-17' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not (Test-Path $vad) -or -not $sv -or -not (Test-Path "$($sv.FullName)\model.int8.onnx")) {
    Write-Host 'Offline models not found, downloading...'
    if ($UseOfficialMirror) {
        & .\tools\download_models.ps1 -UseOfficial
    } else {
        & .\tools\download_models.ps1
    }
    $sv = Get-ChildItem models -Directory -Filter '*sense-voice*2024-07-17' | Select-Object -First 1
}

& $py tools\make_icon.py
& $py -m PyInstaller --noconfirm --clean --windowed `
    --name RealtimeSubtitle --icon app.ico `
    --collect-all sherpa_onnx --collect-all soundcard --collect-all pyaudiowpatch `
    --exclude-module tkinter --exclude-module matplotlib `
    realtime_subtitle.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

# 复制模型（仅需要的文件）
$dst = 'dist\RealtimeSubtitle\models'
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item models\silero_vad.onnx $dst -Force
if (-not $sv) { $sv = Get-ChildItem models -Directory -Filter '*sense-voice*' | Select-Object -First 1 }
New-Item -ItemType Directory -Force "$dst\$($sv.Name)" | Out-Null
Copy-Item "$($sv.FullName)\model.int8.onnx", "$($sv.FullName)\tokens.txt" "$dst\$($sv.Name)" -Force
Copy-Item README.md, LICENSE dist\RealtimeSubtitle\ -Force -ErrorAction SilentlyContinue
Write-Host "Build done: $(Resolve-Path dist\RealtimeSubtitle\RealtimeSubtitle.exe)"
