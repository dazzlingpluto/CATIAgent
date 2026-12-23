# CATIAgent

（CAD课程大作业）

在 Windows 上用自然语言操作 CATIA V5。首页默认跟随系统外观，所有 CATIA 操作通过本机独立安装的 [catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server) 执行。

![CATIAgent 浅色首页](examples/catiagent.png)

[深色首页](examples/catiagent-dark.png) · [操作确认](examples/confirm.png) · [MCP 工具箱](examples/mcp_toolbox.png)

## 开始使用

1. 准备 Windows 64 位和 Python 3.11。实际执行 CAD 操作需要本机可用的 CATIA V5 及相应工作台许可。
2. 双击项目根目录的 [CATIAgent.exe](CATIAgent.exe)。首次缺少桌面依赖时，会提示安装到本项目的 `.venv`。启动器依赖项目文件。如需从桌面启动，请创建快捷方式。
3. 打开「设置 → 通用」，选择已安装外部服务的 `python.exe`。已有独立服务环境可直接复用。打开「MCP 工具箱」检查工具清单，此时无需启动 CATIA。
4. 输入需求，按 Enter 发送。Shift+Enter 换行。可点击「连接 CATIA」或直接发起操作。外部服务在首次访问文档时可能启动 CATIA。Ctrl+N 开始新对话，Ctrl+B 切换侧栏，Ctrl+O 选择文件。

如果尚未安装外部服务，在项目目录**以外**按[上游安装说明](https://github.com/daiemon12/catia-v5-mcp-server#manual-installation)创建独立环境。以下命令只需运行一次。

```powershell
git clone https://github.com/daiemon12/catia-v5-mcp-server.git
Set-Location -LiteralPath .\catia-v5-mcp-server
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

选择该目录下的 `.venv\Scripts\python.exe`。客户端使用标准输入输出启动 `python -I -X utf8 -m catia_mcp`。服务必须已安装到所选 Python 环境中。工具名称、数量及参数由该环境的 `tools/list` 决定。客户端只使用该服务公布的 `catia_*` 工具，不注册或托管工具。

## 对话和操作

| 需求 | 可直接输入 |
| --- | --- |
| 实体 | 创建一个直径 50 mm、高 20 mm 的圆柱，然后导出 STEP |
| 法兰 | 新建法兰盘，外径 120，厚 15，中心孔 40，分度圆 85，均布 6 个直径 10 的螺栓孔 |
| 曲面 | 创建变截面管道曲面，入口半径 60，出口半径 40，长度 200，加厚 2.5 mm |
| 文件 | 点击加号选择文件，直接发送打开，或输入“打开后测量体积和重心” |
| 参数 | 先查看当前零件参数，再复制完整名称，输入“把「参数名」改为 30” |
| 装配 | 选中一个组件文件，输入“新建装配并插入组件” |
| 出图 | 生成三视图工程图并导出 PDF |

- **本地模式**识别常用指令，支持以上示例。创建步骤的尺寸采用毫米，未指定的模板尺寸在确认时显示。可以修改需求后重新提交。复杂操作可在工具箱中查看参数并手动调用。
- **在线模式**在「设置 → 对话」填写服务地址、模型和 API Key。使用兼容 OpenAI 的 JSON 对话接口。需求、最近的对话内容、附件名和工具说明会发送给服务商，可能产生费用。设置存放在本机 `.env`。
- **操作确认**只读查询直接返回。其他对话操作先列出目标、步骤和参数，可查看完整工具详情。修改已有文档前会重新核对活动文档。出错后停止后续步骤，先前成功的步骤可能仍然生效。通信中断时不会自动重试写入。
- **文件**打开的是所选文件本身。工具箱会直接操作当前文档和手动填写的路径。开始编辑前请保留原件。新建文档不会自动保存，需要保留时请明确要求保存或在 CATIA 中保存。新对话及切换历史均不会切换 CATIA 当前文档。
- **语音**可在设置中选择 Windows SAPI 或联网的 Edge TTS。语音识别首次使用时可能需要下载 Whisper 模型。

## 本地数据与开发

对话保存在 `workspace/chats/`，对话另存文件在 `workspace/generated/`，截图和导出在 `workspace/exports/`，启动与调用日志在 `workspace/logs/`。应用不自动加载旧模型、目录索引或旧对话。请勿提交个人数据、密钥或日志。

应用解释器可以通过 `CATIAGENT_PYTHON` 指定。外部服务解释器按 `CATIAGENT_MCP_PYTHON`、本机 `workspace/mcp-python.txt`、当前应用解释器的顺序查找。详见 [.env.example](.env.example)。外观选项为 `system`、`light` 和 `dark`。

在项目根目录运行以下验证命令。默认测试使用临时工作区和模拟工具。设置 `CATIAGENT_MCP_E2E=1` 可读取真实外部工具清单并校验示例参数。只有显式设置 `CATIAGENT_CATIA_E2E=1` 的连接测试会访问本机 CATIA。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Check
.\.venv\Scripts\python.exe -m pytest -q tests
.\.venv\Scripts\python.exe -m desktop.app
```

修改 [启动器](scripts/Launcher.cs) 或 [图标](desktop/assets/catiagent.png) 后，在配有 .NET Framework 4.x 编译器的 Windows 上执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_launcher.ps1` 重新生成启动器及多尺寸图标。
