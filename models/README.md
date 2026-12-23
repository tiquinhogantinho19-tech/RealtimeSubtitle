# 离线语音模型目录

由于语音识别模型单文件超过 GitHub 100 MB 限制，模型权重不随仓库源码提交。

## 一键下载（推荐）

在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\download_models.ps1
```

如在海外网络或 GitHub Actions 环境，可附加 `-UseOfficial` 参数优先从 HuggingFace 官方源下载：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\download_models.ps1 -UseOfficial
```

## 所需目录结构

下载完成后，`models/` 目录应包含以下文件：

```text
models/
├── silero_vad.onnx
└── sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/
    ├── model.int8.onnx
    └── tokens.txt
```
