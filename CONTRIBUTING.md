# 贡献指南 (Contributing)

感谢你对 **实时字幕 (RealtimeSubtitle)** 的关注与支持！欢迎通过 Issue 或 Pull Request 参与改进。

## 开发环境搭建

1. 建议使用 Windows 10/11 (x64) 与 Python 3.10+。
2. 克隆仓库并安装依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\tools\download_models.ps1
```

3. 运行主程序与自动化回归测试：

```powershell
.\.venv\Scripts\python realtime_subtitle.py
.\.venv\Scripts\python tests\test_ui.py
```

## 提交规范

- **Issue**：请使用仓库提供的 Bug 反馈或功能建议模板，尽量附上系统版本、复现步骤或截图。
- **Pull Request**：
  - 请基于 `main` 分支切出独立功能分支（如 `feat/bilingual-translate`、`fix/hidpi-resize`）。
  - 提交前请确保 `tests\test_ui.py` 全部通过，且未将模型权重（`*.onnx`）、`dist/`、`build/` 或 `.venv/` 提交到仓库。
  - 建议使用清晰的提交信息前缀：`feat:`、`fix:`、`docs:`、`refactor:`、`chore:`。
