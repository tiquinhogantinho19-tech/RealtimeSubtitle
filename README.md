# 实时字幕 (RealtimeSubtitle)

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?logo=windows)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![ASR](https://img.shields.io/badge/ASR-SenseVoice%20int8%20%2B%20Silero%20VAD-22C55E)
![Offline](https://img.shields.io/badge/Mode-100%25%20Offline-8B5CF6)
![License](https://img.shields.io/badge/License-MIT-F59E0B)

一款**完全离线运行**的 Windows 桌面实时字幕悬浮工具。无需联网、无需 API Key，自动捕获电脑系统播放的声音（网课视频、在线会议、直播等）或麦克风语音，在屏幕最顶层实时显示可自由缩放、可深度定制外观的半透明字幕条。

---

## 界面预览

### 悬浮字幕条
<p align="center">
  <img src="docs/preview_bar.png" alt="悬浮字幕条预览" width="720" />
</p>

### 悬浮外观设置面板（点击右上角「⚙ 设置」）
<p align="center">
  <img src="docs/preview_panel.png" alt="外观设置面板预览" width="320" />
</p>

---

## 核心特性

- **100% 本地离线识别**：内置 `Silero VAD` + `SenseVoice (2024-07-17 int8)` ONNX 模型，纯 CPU 即可低延迟流式出字，自带标点与数字规整（ITN），保护隐私、零 API 费用。
- **默认中 + 英文混合识别**：针对网课/技术视频/会议场景优化，默认专注中英文混合识别（避免短句误识别为日/韩/粤语），同时支持右键切换自动多语言（中/英/日/韩/粤）或单语种。
- **系统声音回环采集**：基于 `PyAudioWPatch` 直接走 Windows WASAPI 回环拾音，不依赖虚拟声卡，插拔耳机或切换默认播放设备自动重连；也支持一键切换为麦克风。
- **全屏防打扰 & 最高层级置顶守护**：
  - 字幕窗口、外观设置面板、右键菜单全面采用 Win32 `WS_EX_NOACTIVATE` + `WM_MOUSEACTIVATE (MA_NOACTIVATE)`，**在全屏视频上点击、拖动、缩放、调设置都不会抢占焦点，不会弹出系统任务栏**。
  - 兼容以管理员权限运行的播放器（如小鹅通学员版等），在 Windows UIPI 隔离下依然流畅拖动、缩放与拉动滑块。
  - 自动保持在钉选置顶的视频窗口与系统任务栏之上，同时智能避让系统托盘弹出层与输入法候选框；防拖出屏幕边界保护 + 一键回中。
- **像普通窗口一样八方向自由缩放**：鼠标移到字幕条任意四条边或四个角即可拖拽缩放；窗口拉高自动展示多行历史字幕，压扁自动切换单行模式。
- **可视化外观设置**：点击右上角「⚙ 设置」实时调节**窗口颜色**（8 种预设 + 内联 RGB 调色）、**窗口不透明度**、**字幕大小**、**字幕颜色**以及**是否显示前一句话**，全部自动记忆。
- **字幕记录导出**：可选开启按日期保存完整识别文本至同目录 `字幕记录/YYYY-MM-DD.txt`。

---

## 快速开始

### 方式一：直接下载发布版（推荐普通用户）

1. 前往仓库右侧 **[Releases](../../releases)** 页面下载最新的 `RealtimeSubtitle-Windows-x64.zip`。
2. 解压到本地任意目录，直接双击运行 `RealtimeSubtitle.exe` 即可。

> **注意**：`RealtimeSubtitle.exe` 需与同目录的 `_internal/`、`models/` 保持在一起，移动位置时请移动整个文件夹。

### 方式二：从源码运行

```powershell
# 1. 克隆仓库
git clone https://github.com/tiquinhogantinho19-tech/RealtimeSubtitle.git
cd RealtimeSubtitle

# 2. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

# 3. 一键下载离线语音模型（约 240 MB，默认优先国内镜像）
powershell -ExecutionPolicy Bypass -File .\tools\download_models.ps1

# 4. 启动程序
.\.venv\Scripts\python realtime_subtitle.py
```

### 方式三：本地一键打包为 `.exe`

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

构建完成后，完整绿色版将输出到 `dist\RealtimeSubtitle\RealtimeSubtitle.exe`（若缺少模型，`build.ps1` 会自动先执行模型下载）。

---

## 操作指南

| 操作 | 效果 |
| --- | --- |
| **左键按住内部拖动** | 自由移动字幕条位置（自动记忆） |
| **左键按住四边 / 四角拖动** | 八方向自由调整窗口大小（拉高显示多行历史，压扁自动单行） |
| **点击右上角「⚙ 设置」** | 打开悬浮外观设置面板（窗口颜色/透明度、字号、字幕颜色、是否显示前一句话） |
| **鼠标悬停 + `Ctrl` 滚轮** | 快速放大 / 缩小字幕字号 |
| **右键字幕条 / 右键托盘图标** | 锁定鼠标穿透、暂停识别、切换音频来源、切换识别语言、保存字幕记录、重置窗口位置等 |
| **单击托盘「字」图标** | 若已锁定穿透则自动解锁，并将字幕提到最顶层 |
| **双击托盘「字」图标** | 一键解锁并将字幕条重置回屏幕正下方居中 |

---

## 技术架构

```text
系统播放音频 (WASAPI Loopback) / 麦克风
        │  PyAudioWPatch (Float32 实时回调)
        ▼
  FIR 低通抗混叠流式重采样 (→ 16 kHz Mono)
        │
        ▼
  Silero VAD 语音端点检测 (sherpa-onnx)
   ├── 语音进行中 ──▶ 周期性局部解码 ──▶ 实时临时字幕 (partial)
   └── 停顿断句   ──▶ 完整段落解码   ──▶ 定稿字幕 (final) + 可选落盘日志
        │  SenseVoice int8 (use_itn=True)
        ▼
  PySide6 无焦点最高层级悬浮窗 (WS_EX_NOACTIVATE + Topmost 守护 + 八方向缩放)
```

---

## 项目结构

```text
RealtimeSubtitle/
├── realtime_subtitle.py          # 主程序（采集、重采样、VAD/ASR 线程、悬浮窗与外观设置面板）
├── build.ps1                     # PyInstaller 一键打包脚本
├── requirements.txt              # Python 依赖清单
├── app.ico                       # 应用图标
├── tools/
│   ├── download_models.ps1       # 离线模型一键下载脚本（支持镜像回退）
│   └── make_icon.py              # 图标生成脚本
├── tests/
│   ├── test_ui.py                # 自动化 UI / Win32 置顶 / UIPI 拖动 / 外观持久化回归测试
│   └── loopback_test.py          # 系统音频回环端到端识别测试
├── models/
│   └── README.md                 # 离线模型目录说明（权重文件不入库）
├── docs/                         # README 界面预览图
├── .github/
│   ├── workflows/build.yml       # GitHub Actions 自动测试与 Windows 打包发布流水线
│   ├── ISSUE_TEMPLATE/           # Bug 反馈与功能建议模板
│   └── PULL_REQUEST_TEMPLATE.md  # PR 提交模板
├── CHANGELOG.md                  # 版本更新日志
├── CONTRIBUTING.md               # 贡献指南
└── LICENSE                       # MIT 开源协议
```

---

## 开发规划（Roadmap）

### v1.0（当前已完成）
- [x] Windows WASAPI 系统声音回环采集 + 麦克风一键切换 + 设备热插拔重连
- [x] 完全离线 Silero VAD + SenseVoice int8 中英文识别（带标点与 ITN）
- [x] 全屏防弹出任务栏（`WS_EX_NOACTIVATE` + 无焦点右键菜单/外观面板）
- [x] 管理员权限前台窗口兼容（UIPI 免疫拖动、缩放与滑块）
- [x] 最高层级置顶守护（钉选置顶视频 / 任务栏之上）与防拖出屏幕保护
- [x] 八方向自由缩放 + 自适应单行/多行历史显示
- [x] 右上角外观设置面板（窗口颜色/透明度、字号、字幕颜色、显示前一句话开关）
- [x] 按日期保存文本字幕记录 & PyInstaller 一键打包 exe

### v1.1（近期规划）
- [ ] **双语实时字幕**：支持英文识别并实时离线/在线翻译为中文，双行对照显示
- [ ] **全局快捷键自定义**：支持自定义快捷键一键暂停/恢复、隐藏/显示、锁定穿透
- [ ] **字幕导出 SRT / LRC**：按时间戳导出标准外挂字幕文件，方便视频剪辑与复盘
- [ ] **指定音频设备选择**：支持在多扬声器/多麦克风场景下手动指定监听设备

### v1.2（远期规划）
- [ ] **可选 GPU (CUDA / DirectML) 推理加速**与大模型切换（如 Whisper / Paraformer / FireRedASR）
- [ ] **字幕历史回看弹窗**：支持搜索与一键复制历史识别记录
- [ ] **字体家族与文字描边/阴影调节**：在透明背景下进一步增强高对比度可读性

---

## 常见问题（FAQ）

1. **为什么离线模型没有直接放在仓库里？**
   SenseVoice int8 模型单文件约 228 MB，超过 GitHub 100 MB 单文件限制。通过运行 `tools\download_models.ps1` 或直接下载 Releases 压缩包即可完整获取。
2. **为什么程序识别有时没有出字？**
   请确认电脑当前正在播放声音，且右键菜单「音频来源」选择的是「系统播放声音」（若是自己说话请切到「麦克风」），且未勾选「暂停识别」。
3. **杀毒软件提示未知应用？**
   PyInstaller 打包的未签名 exe 偶尔会触发 Defender 首次提示，点击「更多信息 → 仍要运行」，或自行从源码执行 `build.ps1` 本地打包即可。

---

## 参与贡献与协议

欢迎提交 Issue 反馈问题、提出新需求或直接发起 Pull Request，详情请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)。

本项目采用 [MIT License](LICENSE) 开源。

### 致谢
- [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) — 高性能离线语音推理框架
- [FunAudioLLM/SenseVoice](https://github.com/FunAudioLLM/SenseVoice) — 多语种语音识别与标点模型
- [snakers4/silero-vad](https://github.com/snakers4/silero-vad) — 轻量高精度语音端点检测
- [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch) — Windows WASAPI 回环采集支持
- [Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/) — 跨平台桌面界面框架
