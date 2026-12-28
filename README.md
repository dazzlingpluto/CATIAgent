<div align="center">

<img src="desktop/assets/catiagent.png" alt="CATIAgent Logo" width="88" />

# CATIAgent

**在 Windows 上用自然语言操作 CATIA V5，支持零件建模、装配、测量与工程图导出**

[![GitHub Stars](https://img.shields.io/github/stars/dazzlingpluto/CATIAgent?style=flat-square&logo=github)](https://github.com/dazzlingpluto/CATIAgent/stargazers)
[![Last Commit](https://img.shields.io/github/last-commit/dazzlingpluto/CATIAgent?style=flat-square&logo=github)](https://github.com/dazzlingpluto/CATIAgent/commits/main)
[![Issues](https://img.shields.io/github/issues/dazzlingpluto/CATIAgent?style=flat-square&logo=github)](https://github.com/dazzlingpluto/CATIAgent/issues)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)
![Platform](https://img.shields.io/badge/Platform-Windows%2064--bit-0078D4?style=flat-square&logo=windows11&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6-41CD52?style=flat-square&logo=qt&logoColor=white)
![Protocol](https://img.shields.io/badge/Protocol-MCP-111827?style=flat-square)

[核心特性](#核心特性) · [界面预览](#界面与示例展示) · [工作原理](#工作原理) · [快速开始](#快速开始) · [指令示例](#常用指令示例) · [开发与测试](#本地开发与测试) · [提交 Issue](https://github.com/dazzlingpluto/CATIAgent/issues)

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="examples/catiagent-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="examples/catiagent.png">
  <img alt="CATIAgent 桌面端界面" src="examples/catiagent.png" width="100%">
</picture>

<sub>主图会自动跟随 GitHub 的浅色 / 深色主题切换。</sub>

</div>

> [!NOTE]
> 本项目起源于 **CAD 课程大作业**，现作为开源桌面客户端发布在 GitHub，用于探索「自然语言 / LLM + MCP + 工业 CAD 软件」的交互方式。欢迎点亮 Star、本地试用，或通过 [GitHub Issues](https://github.com/dazzlingpluto/CATIAgent/issues) 反馈问题与交流想法。

> [!IMPORTANT]
> 所有 CATIA V5 操作均通过本机独立安装的外部服务 [daiemon12/catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server) 经 `stdio`（`python -I -X utf8 -m catia_mcp`）执行。客户端只使用该服务通过 `tools/list` 公布的 `catia_*` 工具，不注册、托管或重写工具；工具名称、数量与参数以你所选服务环境为准。

---

## 核心特性

- **双规划模式（本地 + 在线）**：默认「本地模式」无需 API Key 即可开箱使用，覆盖常见实体、法兰盘、变截面曲面建模、参数修改、测量、装配与三视图出图；「在线模式」兼容 OpenAI 的 JSON 对话接口（默认配置 DeepSeek，可在「设置 → 对话」自定义服务地址、模型与 API Key）。
- **操作确认与安全护栏**：只读查询直接返回；写入与建模等其他对话操作先列出目标、步骤和参数详情，支持修改需求后重新提交。修改已有文档前会重新核对活动文档；出错后停止后续步骤，通信中断时绝不自动重试写入。
- **可视化 MCP 工具箱**：动态读取外部服务的 `tools/list`，支持工具搜索、参数说明与 JSON Schema 查看，以及手动填写参数直接调用（检查工具清单时无需启动 CATIA）。
- **本地语音输入与播报**：集成 `faster-whisper` 语音转写（首次使用可能下载 Whisper 模型），播报支持 Windows SAPI 或联网的 Edge TTS，并可在设置中按需开启。
- **原生 Windows 桌面体验**：基于 PySide6 构建，支持 `system` / `light` / `dark` 三种外观模式、本地对话历史管理、附件选择及常用快捷键，并提供根目录一键启动器 [`CATIAgent.exe`](CATIAgent.exe)。

## 界面与示例展示

<table>
  <tr>
    <td width="50%" align="center">
      <img src="examples/confirm.png" alt="CATIAgent 操作确认卡片" width="100%" />
      <br />
      <sub><b>操作确认</b>：写入前列出目标、步骤与完整工具详情，核对无误后再执行。</sub>
    </td>
    <td width="50%" align="center">
      <img src="examples/mcp_toolbox.png" alt="CATIAgent MCP 工具箱" width="100%" />
      <br />
      <sub><b>MCP 工具箱</b>：浏览外部服务工具清单与 JSON Schema，支持手动调用。</sub>
    </td>
  </tr>
</table>

<details>
<summary>查看更多截图与内置示例零件</summary>

<br />

- **深色主题首页**

  <img src="examples/catiagent-dark.png" alt="CATIAgent 深色首页" width="90%" />

- **内置示例零件**：带双梯形环槽和减重孔的皮带轮（外径 120 mm，轴孔 20 mm，轮缘宽 30 mm，2 道旋转切槽和 6 个 Φ10 mm 减重孔）
  - 源文件：[`examples/double_groove_pulley.CATPart`](examples/double_groove_pulley.CATPart)
  - 构造描述：[`examples/double_groove_pulley.build.json`](examples/double_groove_pulley.build.json)

  <img src="examples/double_groove_pulley.png" alt="双槽皮带轮示例零件" width="52%" />

</details>

## 工作原理

```mermaid
flowchart LR
    U["用户输入 (文字 / 语音)"] --> UI["CATIAgent 桌面端 (PySide6)"]
    UI --> P{"规划模式"}
    P -->|本地模式| R["本地规则引擎"]
    P -->|在线模式| L["OpenAI 兼容 JSON 接口"]
    R --> G{"安全校验与确认"}
    L --> G
    G -->|只读查询| C["MCP stdio 客户端 (python -I -X utf8 -m catia_mcp)"]
    G -->|写入 / 建模| K["步骤确认卡片"]
    K -->|用户确认| C
    UI --> T["MCP 工具箱 (查看 Schema / 手动调用)"]
    T --> C
    C --> S["外部 catia-v5-mcp-server"]
    S --> V["CATIA V5 (Windows COM)"]
```

## 快速开始

### 前置条件

- **操作系统**：Windows 64 位
- **Python**：Python 3.11（或兼容的 64 位 Python 3.11+）
- **CAD 环境**：实际执行 CAD 操作需要本机可用的 CATIA V5 及相应工作台许可（仅查看 MCP 工具清单时无需启动 CATIA）

### 1. 克隆本仓库

```powershell
git clone https://github.com/dazzlingpluto/CATIAgent.git
Set-Location -LiteralPath .\CATIAgent
```

### 2. 在项目目录以外安装外部 MCP 服务

如果尚未安装 `catia-v5-mcp-server`，请在项目目录**以外**按[上游安装说明](https://github.com/daiemon12/catia-v5-mcp-server#manual-installation)创建独立环境。以下命令只需运行一次：

```powershell
git clone https://github.com/daiemon12/catia-v5-mcp-server.git
Set-Location -LiteralPath .\catia-v5-mcp-server
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

### 3. 启动 CATIAgent

- **推荐方式**：双击项目根目录的 [`CATIAgent.exe`](CATIAgent.exe)。首次缺少桌面依赖时，会提示联网安装到本项目的 `.venv`。启动器依赖项目文件，如需从桌面启动请创建快捷方式。
- **命令行方式**：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_env.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

### 4. 绑定 MCP 解释器并开始使用

1. 打开「设置 → 通用」，选择外部服务目录下的 `.venv\Scripts\python.exe`（已有独立服务环境可直接复用）。
2. 打开「MCP 工具箱」检查工具清单，确认服务可正常通过 `tools/list` 返回 `catia_*` 工具（此时无需启动 CATIA）。
3. 回到对话页，点击「连接 CATIA」或直接输入需求发起操作；外部服务在首次访问文档时可能启动本机 CATIA V5。

## 常用指令示例

| 需求 | 可直接输入 |
| --- | --- |
| 实体 | 创建一个直径 50 mm、高 20 mm 的圆柱，然后导出 STEP |
| 法兰 | 新建法兰盘，外径 120，厚 15，中心孔 40，分度圆 85，均布 6 个直径 10 的螺栓孔 |
| 曲面 | 创建变截面管道曲面，入口半径 60，出口半径 40，长度 200，加厚 2.5 mm |
| 文件 | 点击加号选择文件，直接发送打开，或输入“打开后测量体积和重心” |
| 参数 | 先查看当前零件参数，再复制完整名称，输入“把「参数名」改为 30” |
| 装配 | 选中一个组件文件，输入“新建装配并插入组件” |
| 出图 | 生成三视图工程图并导出 PDF |

**常用快捷键**：`Enter` 发送 · `Shift+Enter` 换行 · `Ctrl+N` 新对话 · `Ctrl+O` 选择文件 · `Ctrl+B` 切换侧栏 · `Ctrl+,` 打开设置

## 使用须知

- **本地模式**：识别常用指令并支持上表全部示例。创建步骤的尺寸默认采用毫米，未指定的模板尺寸会在确认卡片中显示；确认前可修改需求后重新提交。复杂操作可在 MCP 工具箱中查看参数并手动调用。
- **在线模式**：在「设置 → 对话」填写服务地址、模型与 API Key，使用兼容 OpenAI 的 JSON 对话接口。请求时，需求文本、最近的对话内容、附件名和工具说明会发送给所选服务商，可能产生费用；设置保存在本机 `.env`。
- **操作确认**：只读查询直接返回。其他对话操作先列出目标、步骤和参数，可查看完整工具详情；修改已有文档前会重新核对活动文档。执行出错后会停止后续步骤，但先前成功的步骤可能仍然生效；通信中断时不会自动重试写入。
- **语音**：可在设置中选择 Windows SAPI 或联网的 Edge TTS；语音识别使用 `faster-whisper`，首次使用时可能需要下载 Whisper 模型。

> [!WARNING]
> **文件与写入安全**：打开的是所选文件本身；MCP 工具箱会直接操作 CATIA 当前文档与手动填写的路径。开始编辑前请保留原件。新建文档不会自动保存，需要保留时请明确要求保存或在 CATIA 中手动保存。新对话及切换历史对话均不会切换 CATIA 当前文档。

## 配置与本地数据

运行产生的数据统一保存在 `workspace/` 下（已加入 `.gitignore`）：

- `workspace/chats/`：本地对话历史
- `workspace/generated/`：对话中另存的 CAD 文档
- `workspace/exports/`：导出的模型、工程图与截图
- `workspace/logs/`：启动与 MCP 调用日志

应用不会自动加载旧模型、目录索引或旧对话。**请勿将个人数据、`.env` 密钥或运行日志提交到 GitHub。**

**解释器查找顺序**：应用解释器可通过 `CATIAGENT_PYTHON` 指定；外部服务解释器按 `CATIAGENT_MCP_PYTHON` → 本机 `workspace/mcp-python.txt` → 当前应用解释器的顺序查找。外观选项支持 `system`、`light` 和 `dark`。完整默认值见 [`.env.example`](.env.example)。

<details>
<summary>查看环境变量一览</summary>

<br />

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 空 | 在线模式 API Key（兼容 OpenAI 接口的服务商密钥） |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 在线模式接口地址 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | 在线模式模型名称 |
| `CATIAGENT_DEMO_MODE` | `true` | 是否默认使用本地模式 |
| `CATIAGENT_MCP_PYTHON` | 空 | 安装了 `catia-v5-mcp-server` 的 `python.exe` 路径 |
| `CATIAGENT_PYTHON` | 自动探测 | 指定运行桌面端的应用 Python 解释器路径 |
| `CATIAGENT_THEME` | `system` | 界面外观：`system` / `light` / `dark` |
| `CATIAGENT_VOICE_TTS_ENABLED` | `false` | 是否开启语音播报 |
| `CATIAGENT_VOICE_TTS_ENGINE` | `sapi` | 播报引擎：Windows SAPI（`sapi`）或 Edge TTS |
| `CATIAGENT_VOICE_TTS_VOICE` | `zh-CN-XiaoxiaoNeural` | Edge TTS 音色名称 |
| `CATIAGENT_VOICE_AUTO_SEND` | `false` | 语音转写完成后是否自动发送 |
| `CATIAGENT_WHISPER_MODEL` | `base` | `faster-whisper` 语音识别模型规格 |

</details>

<details>
<summary>查看项目目录结构</summary>

<br />

```text
CATIAgent/
├── CATIAgent.exe           # Windows 图形启动器
├── backend/                # 规划引擎、MCP stdio 客户端、知识库、语音模块与配置
│   ├── agents/             # 本地规则与在线 JSON 规划、参数校验
│   ├── catia_mcp/          # 异步 MCP stdio 会话管理与调用日志
│   ├── knowledge/          # 内置帮助文档
│   └── voice/              # faster-whisper 识别与 SAPI / Edge TTS 播报
├── config/                 # 默认配置（settings.yaml）
├── desktop/                # PySide6 桌面端主窗口、主题、控件与工作线程
│   ├── assets/             # 应用图标与 Logo
│   └── widgets/            # 对话区、MCP 工具箱、设置弹窗
├── examples/               # 界面截图与双槽皮带轮示例零件
├── scripts/                # 环境检测、安装、运行与启动器编译脚本
├── tests/                  # 单元测试与端到端校验
├── .env.example            # 环境变量示例
└── requirements.txt        # Python 依赖清单
```

</details>

## 本地开发与测试

在项目根目录运行以下验证命令。默认测试使用临时工作区和模拟工具，不会触碰本机 CATIA：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Check
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m desktop.app
```

- 设置 `CATIAGENT_MCP_E2E=1` 可读取真实外部 MCP 服务的工具清单并校验示例参数。
- 只有显式设置 `CATIAGENT_CATIA_E2E=1` 的连接测试会访问本机 CATIA V5。

<details>
<summary>重新编译 Windows 启动器与图标</summary>

<br />

修改 [`scripts/Launcher.cs`](scripts/Launcher.cs) 或 [`desktop/assets/catiagent.png`](desktop/assets/catiagent.png) 后，在配有 .NET Framework 4.x 编译器的 Windows 上执行以下命令，重新生成 [`CATIAgent.exe`](CATIAgent.exe) 及多尺寸图标：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_launcher.ps1
```

</details>

## 参与贡献与致谢

- 遇到环境配置、MCP 连接或建模规划问题，欢迎提交 [GitHub Issue](https://github.com/dazzlingpluto/CATIAgent/issues)。
- 欢迎 Fork 本仓库并提交 [Pull Request](https://github.com/dazzlingpluto/CATIAgent/pulls)，例如扩展本地建模模板、补充测试覆盖或改进桌面端交互。

**致谢**

- [daiemon12/catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server) — 提供 CATIA V5 COM 的 MCP 服务端实现
- [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) — 工具发现与调用协议
- [PySide6](https://doc.qt.io/qtforpython-6/) — 桌面端界面框架
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) & [edge-tts](https://github.com/rany2/edge-tts) — 语音转写与语音合成支持

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
