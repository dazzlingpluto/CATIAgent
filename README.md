<div align="center">

# ✈️ WingMind · 翼智

### 动力翼段多智能体协同设计系统

**用自然语言规划 CATIA V5 零件，在桌面端审查方案、重建模型并核对几何尺寸**

`LangGraph 多智能体` · `CATIA MCP Server` · `RAG + 知识图谱` · `DeepSeek` · `实时 3D 驾驶舱` · `语音交互`

《三维 CAD 软件建模实验》设计大作业 · 桌面端实现与 v0.2 原始设计方案

</div>

## 克隆后启动

使用 Windows 64 位和 Python 3.11 x64。实际建模还需要本机已安装、授权且可正常打开的 CATIA V5，部分工具依赖对应工作台。仓库已包含 [CATIA V5 MCP 源码](catia_mcp/) 和 [MIT 许可证](catia_mcp/LICENSE)，无需下载第二个仓库、配置子模块或安装全局 MCP。

1. 克隆或解压到有写权限的目录。双击 **启动翼智桌面端.bat**。已有可用的项目 `.venv` 或 `wingmind` 环境会被复用。首次安装时按提示输入 `Y`，脚本会联网安装 Python 依赖到项目的 `.venv`。
2. 首次运行自动建立 `workspace/`，复制随附模型并生成初始目录。已修改的工作副本不会被覆盖。初始目录中的参数取自模板，未经测量的体积和质量显示为「待实测」。
3. 默认使用离线模板，可直接点「双槽皮带轮」并确认建模。要在线规划，可在设置中填写自己的 DeepSeek Key，取消离线模式后保存。提交 Git 时请保留 `.gitignore`，不要上传个人 `.env`、虚拟环境、工作副本或日志。

也可在项目根目录手动安装并检查环境。自定义 Python 路径可通过环境变量 `WINGMIND_PYTHON` 指向解释器。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_env.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Check
.\.venv\Scripts\python.exe -m desktop.app
```

## 内置 CATIA V5 MCP

翼智以 [daiemon12/catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server) 0.2.2 为底层。[统一服务](backend/catia_mcp/server.py) 通过本地 stdio 运行，**111 个上游工具和 19 个翼智工具**共享同一条 CATIA 连接与一个串行 COM 线程。详见[工具、使用示例与维护说明](catia_mcp/README.md)。

- **设计驾驶舱**支持自然语言和工艺审查。规划器只使用受支持的特征，实体和装配复用上游的拉伸、切除、旋转与旋转切槽，曲面复用样条与加厚或封闭操作。可用的原生工具数不代表自然语言能自动编排其中的每一种操作。
- **MCP 工具箱**位于标签栏右侧。可以搜索工具、查看参数、执行原生 `catia_*` 工具。修改前会要求确认。此类调用直接作用于 CATIA 当前文档，不自动创建翼智版本。需要回滚时优先使用设计驾驶舱的改参流程。
- **示例** [双槽皮带轮方案](examples/double_groove_pulley.build.json) 的毛坯体积约 251.1808 cm³，两道梯形槽各去除约 12.9685 cm³，六孔共去除约 5.6549 cm³。保存并重新打开[示例 CATPart](examples/double_groove_pulley.CATPart) 后，CATIA 实测约 219.5889 cm³。

<img src="examples/double_groove_pulley.png" width="360" alt="CATIA 实测的双槽皮带轮">

## 当前可用的实体建模功能

双击 `启动翼智桌面端.bat` 启动 PySide6 桌面端。下文第 0～14 节保留原设计目标和演示脚本，具体实现以本节和代码为准。

1. 在设置中选择 DeepSeek 或离线演示。在线模式先拆解结构，再生成特征和参数。请求或格式校验失败会明确提示，无法识别的需求不会自动变成长方体。在线规划按服务商规则计费，重试和人工调整方案会产生额外调用。
2. 点击「多特征车轮」或输入「生成一个汽车轮子」。审查卡通过后可确认建模。开启人工确认时，在线实体方案还可点「调整方案」补充尺寸和局部要求。失败重规划后会再次确认。
3. 点击「轮组装配」可生成独立轮毂和轮胎并保存为 CATProduct。在模型中心选择装配，双击组件查看对应 CATPart。移动装配时需保留外部零件链接。
4. 在 `workspace/generated/` 找到模型和同名 `.build.json`，在 `workspace/previews/` 查看斜视和俯视图。历史中保留规划来源、每轮方案、工艺意见和切削体积变化。新建时如遇重名，系统会添加后缀。

| 范围 | 实现与限制 |
|---|---|
| 实体 | 拉伸、切除、旋转、旋转切槽、加强筋、孔、圆角、倒角、抽壳、镜像、原生矩形及圆周阵列。加强筋用闭合截面拉伸，单孔用圆形切除。孔组逐孔校验，可用单个种子特征创建原生阵列。 |
| 支撑与改参 | 支持基准面、偏移面和按编号选择的已有平面。高度、盲孔深度、部分直径及正向平面偏移可绑定命名参数。调整参数需同时满足拓扑与几何约束。 |
| 几何核对 | 逐步更新并检查体积。自动方向切削未生效时尝试反向。轮辋和辐板按切削深度内的材料区间检查。俯视图仅估计可见开口，不能检验侧孔、盲孔或替代尺寸测量。 |
| 装配 | 将独立零件按位姿插入并回读变换。体积和质量按组件求和。尚未自动建立装配约束或执行干涉检查。未赋材料时质量使用默认密度，仅供演示。 |
| 案例 | 可在 `backend/knowledge/modeling_cases.yaml` 编辑车轮、法兰、翼肋和支架案例。离线演示采用有限的参数模板。提示词在 `backend/prompts/`。 |

### 本地验证

安装完成后在项目根目录执行以下 PowerShell 命令。第一组无需联网或启动 CATIA。第二组需要先启动 CATIA V5，测试仅创建临时未保存文档。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m pytest -q tests/test_bundled_mcp.py tests/test_mcp_dialog.py tests/test_groove_planner.py tests/test_generation_workflow.py tests/test_modeling_planner.py tests/test_builders.py tests/test_rules.py tests/test_solid_execution.py tests/test_solid_details.py tests/test_build_assembly.py
$env:WINGMIND_CATIAGEOM = "1"
& $python -m pytest -q tests/test_solid_geometry_catia.py
Remove-Item Env:WINGMIND_CATIAGEOM
```

---

## 0. 三十秒看懂

> 🎙️ 用户对着麦克风说：**"在板厚不低于 2 毫米的前提下，把副翼翼肋减重 10%，然后出一张 A3 图纸。"**

1. 屏幕中央的**智能体协作图**依次亮起：总设计师拆解任务，知识专家检索规范和历史案例，图谱中命中的节点闪烁。
2. 工艺审查官和结构校核员**并行会审**第 1 轮方案，结果是"孔边距不足"被驳回，流程图上可以看到一条红色的回退箭头。
3. 第 2、3 轮方案依次在 **CATIA 中真实重建**，网页 3D 视图同步刷新，修改部位用**差异热力图**高亮显示，迭代曲线逐步收敛到 -10.4%。
4. 评审通过后，制图员自动生成带国标标题栏的 A3 工程图并导出 PDF，系统用语音播报："副翼翼肋减重 10.4%，屈曲裕度 1.62，7 项工艺规则全部通过。"
5. 这次设计案例写入知识图谱。下次遇到类似需求，系统会直接避开本次踩过的坑。

---

## 1. 八大亮点

| # | 亮点 | 展示效果 |
|---|---|---|
| ① | **多智能体专家团队** | 7 个角色各有头像和发言气泡，像一场真实的设计评审会 |
| ② | **思维过程实时可视化** | LangGraph 节点图实时点亮，重试回路以动画显示，每一步的输入输出都能点开查看 |
| ③ | **双屏 3D 联动** | 左边网页 three.js 视图，右边 CATIA 真机窗口；支持修改前后对比滑块、偏差热力图、装配爆炸动画 |
| ④ | **一句话生成整段翼盒** | NACA 翼型 → 点、线、面 → 蒙皮 → 自动排布翼肋和梁 → 减轻孔阵列，创成式曲面全流程 |
| ⑤ | **目标驱动调优与设计空间探索** | 每一轮都在 CATIA 中真实重建，迭代收敛曲线和**帕累托前沿**（质量 vs 强度裕度）实时绘制 |
| ⑥ | **工程可信** | 规则引擎拦截违规数值；每个数值都带"数值 + 单位 + 来源"；附结构工程估算（屈曲、剪切裕度） |
| ⑦ | **会学习的知识图谱** | 3D 力导向图谱，推理时命中的节点会发光；成功和失败案例自动入库，越用越准 |
| ⑧ | **标准 MCP 开放接口** | 同一个 CATIA MCP Server 既供本系统调用，也能接入 Claude Desktop、Cursor 等第三方客户端（现场可演示） |

---

## 2. 作业要求对照

| 作业要求 | WingMind 实现 | 超出要求的部分 |
|---|---|---|
| Python + PyCatia 应用程序 | PyCatia/COM 工具层封装为 **CATIA MCP Server** | 40+ 原子工具，可回放的调用日志 |
| 自然语言输入（文字 / 语音） | 文字聊天 + 语音录入（faster-whisper） | **语音播报回复**（edge-tts），全程语音交互 |
| 大模型理解，生成提示词库 | DeepSeek + `prompts/` 下按版本管理的提示词库 | 每个角色一套提示词，输出 JSON 并经 Pydantic 强校验 |
| 与 CATIA 通信，生成草图/实体/曲面 | 实体特征库 + GSD 曲面库 | 一句话生成**完整翼盒**并插入装配体 |
| 对已有模型调参修改 | 动力翼段 26 个零件的参数语义化与修改 | **目标驱动调优**、设计空间探索、版本回滚 |
| RAG / LangGraph / MCP / 提示词工程 | 全部使用 | 另加**知识图谱**、**多智能体并行会审**和人在回路确认 |
| 参考文档《基于 LangGraph…》三套实验 | 实验一（参数化建模）、实验二（自动出图）、实验三（装配干涉检查）**全部融入同一系统** | 三套实验打通为一个闭环 |

**四个方向的覆盖：**参数化（主线）✅ · 创成式曲面（翼盒生成）✅ · 组合体（实体零件生成 + 自动出图）✅ · 自由曲面（共用 GSD 管线）✅

---

## 3. 输入资产

### 3.1 动力翼段模型（`动力翼段catia文件/`）

装配体 `wing_iyi.CATProduct` + 26 个零件。从文件中提取的特征类型如下：

| 类别 | 零件 | 主要特征 | 在系统中的角色 |
|---|---|---|---|
| 主翼外形 | `wing_loft_taper` | 多截面 Loft、Pattern、Fillet | 外形基准，图谱的根节点 |
| 翼肋 ×4 | `aileron_rib` `bomb_rib` `gear_rib` `hydra_rib` | Loft 截面 + 减轻孔 Pocket + Pattern + Thickness | **调参与调优的主角** |
| 梁 ×2 | `rib_beams` `beams_aileron` | Loft + 多 Pocket + Pattern | 调参，用于干涉检查 |
| 蒙皮 / 前后缘 | `aileron_skin` `tank_skin` `LE` `TE` | Loft + Thickness | 厚度调参，干涉对象 |
| 起落架 | `gear_door` `wheel` `oleo_strut` `oleo_hinge` `gear_pin` | Pad、Shaft、Mirror | 装配展示，爆炸动画 |
| 液压作动 | `hydra_strut` `hydra_hinge` | Pad + Pocket | 装配展示 |
| 外挂 / 武器 | `bomb` `gun` `gun_fastener` | Shaft、圆周阵列、Fillet | 装配展示 |
| 销钉 | `aileron_pin` `gear_pin` | Pad | 新零件生成的对照样例 |

> [!IMPORTANT]
> 这批模型**没有命名参数**，只有 `PartBody\Pocket.1\FirstLimit\Depth` 这类特征自带的尺寸。因此第一步是**参数语义化**（见 F0）：扫描全部参数，由 AI 标注语义，人工确认一次后建立白名单和区间；再在 CATIA 中创建用户参数，用公式关联到原尺寸，把模型改造成真正的参数化模板。原始文件一律只读，所有修改都在工作副本上进行，并做版本化管理。

### 3.2 参考资料

- `基于LangGraph.docx`（老师参考）：状态定义、五类节点、条件路由，是本系统智能体流程的骨架。
- `1、组合体…指导书.docx`：翼肋参数模板、规则层、失败重试、知识图谱本体。
- `2、创成式曲面…技术方案.docx`：五层对象链、来源三元组、三级容差、加厚失败根因表。
- `catia工程图模板/`：GB 图框标题栏和 drafting 标准，**会安装到 CATIA**（`B32\win_b64\...`）。

### 3.3 本机环境（已确认）

| 项 | 状态 |
|---|---|
| CATIA V5-6R2022 | ✅ COM 已注册；GSD、Drafting、DMU、GPS 许可证可用 |
| Python | Anaconda → 新建 **Python 3.11** 环境（默认的 3.14 太新） |
| Node.js 24 | ✅ 用于构建前端（PowerShell 中使用 `npm.cmd`） |
| 管理员权限 | ✅ 用于安装国标工程图模板 |
| DeepSeek API | 开发后期由用户提供 |

---

## 4. 总体架构

```mermaid
flowchart LR
    subgraph FE["设计驾驶舱 Web 前端"]
        CHAT["对话 + 语音"]
        FLOW["智能体协作图"]
        V3D["three.js 3D 视图"]
        CHART["ECharts 曲线/帕累托"]
        KGV["3D 知识图谱"]
    end
    FE <-->|WebSocket 事件流| API["FastAPI 后端"]
    API <--> AG["LangGraph 多智能体编排<br/>检查点 · 中断 · 回放"]
    AG <--> LLM["DeepSeek<br/>deepseek-flash / deepseek-v4-pro"]
    AG <--> RAG["RAG<br/>Chroma + BGE 中文"]
    AG <--> KG["知识图谱<br/>Neo4j / NetworkX"]
    AG <--> RULE["规则引擎 + 结构估算"]
    AG <-->|MCP stdio| MCP["CATIA MCP Server<br/>独立进程"]
    MCP <-->|COM / pycatia| CATIA["CATIA V5-6R2022"]
    MCP --> EXP["STL/STEP/PNG/PDF 导出"]
    EXP --> V3D
    EXT["Claude Desktop / Cursor<br/>（第三方 MCP 客户端）"] -.->|MCP| MCP
```

### 4.1 分层原则：让 AI 聪明，又不让它乱来

| 层 | 负责者 | 职责 | 红线 |
|---|---|---|---|
| 语义层 | 大模型 | 理解意图、拆解任务、生成候选方案、解释结果 | 不做最终数值判定，不直接写 COM 代码 |
| 规则层 | Python | 区间、几何自洽、工艺下限、来源核查、结构估算 | 不调用大模型 |
| 执行层 | MCP Server | 只执行已通过会审的操作 JSON | 不执行任意代码 |
| 知识层 | Chroma + 图谱 | 规范条文、相似案例和失败案例、设计过程沉淀 | 只存路径，不存几何文件 |

> [!NOTE]
> 把 CATIA 交给独立的 MCP Server 进程独占，可以彻底避开 COM 在 Web 多线程下"连接丢失"的问题；同时它是一个**标准 MCP 服务**，任何 MCP 客户端都能直接驱动 CATIA。

---

## 5. 多智能体团队

| 角色 | 头像 | 职责 | 实现 |
|---|---|---|---|
| 总设计师 Chief | 🧑‍✈️ | 意图识别、任务拆解、调度、最终总结 | LangGraph Supervisor + DeepSeek |
| 知识专家 Librarian | 📚 | 检索规范条文、相似案例和失败案例，抽取参数区间 | RAG + 图谱查询 |
| CATIA 建模师 Modeler | 🤖 | 把方案翻译成 MCP 工具调用序列并执行 | MCP Client |
| 工艺审查官 Process | 🛠️ | 壁厚、孔边距、刀具半径、深宽比等工艺规则 | 规则引擎（确定性） |
| 结构校核员 Structure | 🧮 | 质量、腹板剪切屈曲、减轻孔削弱、干涉检查 | 工程公式 + CATIA 测量与干涉检查 |
| 制图员 Drafter | 📐 | 视图布局、GB 图框标题栏、PDF | Drafting 工具组 |
| 档案员 Archivist | 🗃️ | 版本、回滚、图谱回写、评审单 | 版本库 + 图谱 |

### 5.1 协作流程（LangGraph 状态图）

```mermaid
flowchart TD
    S([🎙️ 用户需求]) --> C1["🧑‍✈️ 总设计师<br/>意图识别 · 任务拆解"]
    C1 -->|查询| QA["📚 直接作答"]
    C1 -->|修改/调优/生成/出图| L["📚 知识专家<br/>RAG + 图谱 → 参数区间"]
    L --> P["🧑‍✈️ 方案生成<br/>操作 JSON（含来源）"]
    P --> R1["🛠️ 工艺审查"]
    P --> R2["🧮 结构预校核"]
    R1 --> J{"⚖️ 设计会审<br/>汇总意见"}
    R2 --> J
    J -->|驳回 · 轮次<N| P
    J -->|驳回 · 轮次≥N| H
    J -->|通过| H{"👤 人在回路确认<br/>可配置跳过"}
    H -->|修改意见| P
    H -->|确认| M["🤖 CATIA 建模师<br/>MCP 执行 · 失败自动回滚"]
    M --> E{"🧮 后置评估<br/>重建 · 质量 · 干涉 · 目标"}
    E -->|未达标| P
    E -->|达标| D["📐 制图员（按需）"]
    D --> A["🗃️ 档案员<br/>版本 · 图谱 · 评审单"]
    QA --> O
    A --> O([🔊 回复 + 语音播报])
```

- **并行会审**：工艺审查与结构校核通过 LangGraph 扇出并行执行，再汇总成一张"会审意见卡"，前端以投票形式展示 ✅ / ❌。
- **检查点**：每一步状态都写入 SQLite，支持**时间回溯**，可以点开任意历史步骤查看当时的状态，用于答辩讲解。
- **重试有上限**：超过 N 轮转为人工处理，避免死循环；每轮失败原因都会写进下一轮的提示词。

### 5.2 状态对象（在参考文档 `CatiaModelState` 基础上扩展）

```python
class WingState(TypedDict):
    user_query: str; intent: str; subtasks: list[dict]
    target: dict                      # {product, part, params}
    model_snapshot: dict              # 参数值、质量、包围盒
    rag_knowledge: list[dict]         # 命中条文（含出处）
    kg_cases: list[dict]              # 相似成功/失败案例
    constraints: dict                 # {param: [lo, hi, unit, source]}
    plan: dict                        # 操作 JSON
    reviews: dict                     # {process: {...}, structure: {...}}
    errors: list[str]; iteration: int
    exec_result: dict; evaluation: dict
    version_id: str; artifacts: dict  # stl/png/pdf/step 路径
    history: list[dict]               # 每轮快照，用于曲线与回放
```

### 5.3 操作 JSON（大模型的唯一输出形式）

```json
{
  "intent": "optimize",
  "part": "aileron_rib",
  "objective": {"metric": "mass", "target": "-10%"},
  "operations": [
    {"op": "set_parameter", "name": "Hole_Count",    "value": {"v": 5,   "unit": "-",  "source": "plan:iter2"}},
    {"op": "set_parameter", "name": "Web_Thickness", "value": {"v": 2.2, "unit": "mm", "source": "rule:RIB-T-01"}}
  ],
  "checks": ["rebuild_ok", "mass_delta", "buckling_margin>=1.5", "clash:aileron_skin"],
  "rationale": "第1轮孔边距不足被驳回，本轮减小孔径、增加孔数，以保持减重效果"
}
```

---

## 6. 功能清单

### F0 · 模型导入与参数语义化（"AI 读懂一架机翼"）

1. 遍历装配树，读取每个零件的特征树、全部参数、质量属性、包围盒，并导出 STL 和截图。
2. 由 AI 给每个参数标注候选语义，例如 `Pocket.1\FirstLimit\Depth` 对应"减轻孔深度"，同时生成**零件知识卡**。
3. 在驾驶舱中逐项确认，形成白名单与区间，写入 `config/param_map/`。
4. 自动创建用户参数并用公式关联原尺寸，另存为**参数化模板**。
5. 零件、特征、参数、相邻关系写入知识图谱。**演示时可以看到图谱从空白开始"生长"出整架机翼。**

### F1 · 自然语言查询

> "副翼翼肋有几个减轻孔？现在多重？哪些零件和它相邻？"

回答时附带数据来源，3D 视图同步**高亮**相关零件。

### F2 · 自然语言参数修改

> "副翼翼肋减轻孔改成 5 个，孔深加到 4 mm。"

完整闭环：检索 → 方案 → 并行会审 → 确认 → CATIA 重建 → 评估 → 新版本。界面展示参数对比表、**修改前后对比滑块**和**偏差热力图**。

### F3 · 目标驱动调优 + 设计空间探索 ⭐

> "板厚不低于 2 mm、屈曲裕度不低于 1.5，副翼翼肋减重 10%。"
>
> "对板厚和孔径做一次设计空间扫描，给我看质量和强度的帕累托前沿。"

- **调优模式**：大模型根据上一轮的真实测量结果和会审意见提出新参数，迭代收敛曲线实时绘制。
- **探索模式**：在白名单参数的网格或拉丁超立方采样点上批量真实重建，绘制帕累托前沿；点击任一点可在 CATIA 中切换到该方案。
- 结构估算采用工程公式（腹板剪切屈曲、开孔削弱系数），界面上明确标注为**"工程估算"**；挑战目标是调用 CATIA GPS 做一次有限元验证。

### F4 · 一句话生成翼盒（创成式曲面）⭐

> "用 NACA 2412，根弦 1500、梢弦 900、展长 3000、前缘后掠 15°、上反 3°，蒙皮 2 mm，每隔 300 mm 一个翼肋，每个翼肋 4 个减轻孔，前后梁分别位于 25% 和 70% 弦长。"

```mermaid
flowchart LR
    A["NACA 公式<br/>翼型坐标"] --> B["GSD 点"] --> C["样条曲线<br/>根/梢截面"] --> D["多截面曲面<br/>扭转·后掠·上反"]
    D --> E["接合 · 封闭"] --> F["蒙皮加厚"]
    E --> G["平面切割<br/>翼肋站位"] --> H["翼肋 + 减轻孔阵列"]
    E --> I["前后梁"]
    F & H & I --> J["装配成翼盒"]
```

- 每一步都有前置校验（点数与阶次、截面方向、闭合性）和后置评估（未接合边数为 0、加厚是否成功），加厚失败时按根因表自动给出修正方向。
- 生成过程在 CATIA 中**逐步可见**，前端同步显示"点 → 线 → 面 → 体"的进度条。

### F5 · 实体零件生成（组合体方向）

> "新建 Φ20×80 销钉，两端倒角 1 mm，装到起落架铰链孔上。"

使用实体特征库（草图、凸台、凹槽、旋转、孔、阵列、圆角、倒角），可直接插入装配体并做干涉检查。

### F6 · 国标工程图自动生成

> "给副翼翼肋出一张 A3 图纸。"

安装 GB 模板 → 新建 CATDrawing → 生成主视图、俯视图、左视图和轴测图 → 加 GB 图框标题栏 → 自动填写零件名、材料、比例、日期、设计者 → 导出 PDF。驾驶舱内可直接预览。

### F7 · 装配级分析

干涉与间隙检查（DMU）、整翼质量和重心统计、**装配爆炸动画**；修改某个零件后，自动对图谱中与它相邻的零件做干涉检查。

### F8 · 语音全双工交互

按住说话（faster-whisper 中文识别）→ 执行 → edge-tts 播报结论。可选"演示主持人"模式，每个阶段都配有语音解说。

### F9 · 版本、回滚与设计评审单

- 每次修改生成一个版本，附带 diff、截图和 STL；一句"撤销上一步"即可回滚。
- 每个案例自动生成一份 **HTML/PDF 设计评审单**：需求 → 依据（带出处）→ 各轮方案 → 会审意见 → 最终指标 → 三维截图。

---

## 7. 设计驾驶舱（前端界面）

深色航空风格的单页应用，**FastAPI + Vue 3 + Vite**，组件库为 Naive UI（暗色主题），配合 three.js、ECharts、Vue Flow、3d-force-graph。前端构建后由后端统一托管，**一条命令启动**。

```
┌────────────────────────────────────────────────────────────────────────────┐
│ ✈ WingMind   零件 26 │ 参数 412 │ 规则 38 │ 知识 260 │ 案例 17 │ ● CATIA 已连接 │
├───────────────┬──────────────────────────────────┬─────────────────────────┤
│ 💬 对话 / 🎙️    │        🛩️ 3D 视图 (three.js)       │  🧠 智能体协作图（实时）  │
│               │   ┌──────────────────────────┐   │   Chief → Librarian →    │
│ 🧑‍✈️ 总设计师：  │   │  修改部位热力图高亮        │   │   Plan ⇉ Process/Struct  │
│ 已拆解为3个子  │   │  [前后对比滑块] [爆炸]     │   │   ⟲ 第2轮 → Modeler ✓    │
│ 任务…          │   └──────────────────────────┘   ├─────────────────────────┤
│ 🛠️ 工艺审查：   ├──────────────────────────────────┤  ⚖️ 会审意见卡            │
│ ❌ 孔边距不足   │  📈 迭代曲线 / 帕累托前沿           │  🛠️ ✅ 7/7  🧮 ✅ 裕度1.62 │
│ …              │                                  │  [确认执行] [修改意见]    │
├───────────────┴──────────────────────────────────┴─────────────────────────┤
│ 📜 MCP 工具调用流：set_parameters ✓ 0.8s → update ✓ 1.9s → measure ✓ 0.3s … │
└────────────────────────────────────────────────────────────────────────────┘
```

| 页面 | 内容 |
|---|---|
| 🛫 驾驶舱 | 如上布局，主要演示页面 |
| 🧩 模型中心 | 装配树、零件知识卡、参数语义化确认、爆炸视图 |
| 🔬 设计空间 | 参数扫描、帕累托前沿、方案切换 |
| 🕸️ 知识大脑 | 3D 图谱（推理时命中节点发光）、RAG 检索测试、案例库 |
| 🗂️ 档案馆 | 版本时间线、回滚、评审单下载、LangGraph 检查点回放 |
| ⚙️ 设置 | DeepSeek Key、模型、重试上限、人工确认开关、语音开关 |

---

## 8. 知识层

### 8.1 RAG 知识库

| 编号 | 素材 | 用途 |
|---|---|---|
| K1 | 翼肋 / 梁 / 蒙皮结构设计要点 | 参数区间 |
| K2 | 2024、7075 铝合金性能 | 质量与强度估算 |
| K3 | 数控加工工艺约束 | 可加工性规则 |
| K4 | 动力翼段零件知识卡（F0 自动生成） | 定位目标 |
| K5 | CATIA / PyCatia 操作与常见报错 | 解释执行失败 |
| K6 | GB 机械制图要点 | 出图 |

- 使用本地嵌入模型 `BAAI/bge-small-zh-v1.5`，加重排序；每个切片保留出处。
- 检索结果除了注入提示词，**同时解析成结构化区间交给规则层**，模型想绕也绕不过去。
- 属于课程经验值的条目会明确标注"经验值"，不冒充标准原文。

### 8.2 知识图谱

```mermaid
erDiagram
    Assembly ||--o{ Part : contains
    Part ||--o{ Feature : has
    Feature ||--o{ Parameter : drives
    Constraint }o--o{ Parameter : constrains
    Part }o--o{ Part : adjacent_to
    DesignCase }o--|| Part : modifies
    DesignCase ||--o{ ParamValue : uses
    DesignCase ||--|| Review : reviewed_by
    DesignCase ||--o{ FailureCase : failed_with
    FailureCase }o--|| RootCause : caused_by
```

- 默认使用 **Neo4j**（已有管理员权限，可安装 Desktop 版），自带 NetworkX 后备，保证没有 Neo4j 时也能运行。
- 失败案例同样入库并关联根因，这是"越用越准"的来源。
- 推理时命中的节点通过 WebSocket 推送给前端，在 3D 图谱中**发光**。

### 8.3 规则引擎与结构估算

```yaml
- id: RIB-T-01
  target: "*_rib.Web_Thickness"
  type: range
  min: {v: 1.5, unit: mm}
  source: "K1/翼肋最小腹板厚度(经验值)"
- id: RIB-H-02
  type: expr
  expr: "Hole_Edge_Distance >= 1.5 * Hole_Diameter"
  message: "减轻孔边距不足，易产生应力集中"
- id: STR-B-01
  type: estimate
  expr: "web_shear_buckling_margin(t, b, E, k_s) >= 1.5"
  message: "腹板剪切屈曲裕度不足"
```

规则不通过时，输出一条**可直接执行的修正建议**，包括违反的规则、当前值、允许区间和建议值。

---

## 9. CATIA MCP Server 工具清单（原设计）

当前工具名和参数以桌面端「MCP 工具箱」或 MCP 的 `tools/list` 返回值为准。下表为早期规划。

| 分组 | 工具 |
|---|---|
| 会话 | `connect` `open_document` `save_version` `rollback` `close` |
| 查询 | `get_product_tree` `list_features` `list_parameters` `get_parameter` |
| 修改 | `set_parameters`（批量写入 → Update → 回读核对，失败自动回滚）`create_user_parameter` `link_formula` |
| 测量 | `measure_part` `min_distance` `clash_check` `mass_properties_assembly` |
| 实体 | `new_part` `sketch_profile` `pad` `pocket` `shaft` `hole` `rect_pattern` `circ_pattern` `fillet` `chamfer` |
| 曲面 | `gsd_point` `gsd_spline` `gsd_loft` `gsd_extrude` `gsd_join` `gsd_split` `thick_surface` `close_surface` |
| 生成器 | `build_wing_box`（由上面的原子工具组合而成，逐步上报进度） |
| 装配 | `add_component` `set_position` `explode_data` |
| 出图 | `create_drawing` `add_views` `apply_gb_title_block` `fill_title_block` `export_pdf` |
| 导出 | `export_stl` `export_step` `capture_image` |

原则：一次调用只做一件事，参数全部显式给出，返回值包含对象标识和关键度量，所有调用都写入**可回放日志**。

---

## 10. 现场演示剧本（约 10 分钟）

| 幕 | 时长 | 内容 | 看点 |
|---|---|---|---|
| 第一幕 · 读懂机翼 | 1.5' | 导入动力翼段，AI 扫描 26 个零件，图谱从空白长出整架机翼，3D 爆炸视图展示 | 图谱生长动画 + 爆炸视图 |
| 第二幕 · 一句话改设计 | 1.5' | 语音："副翼翼肋减轻孔改成 5 个"，会审通过 → CATIA 重建 → 热力图 | 双屏联动、语音播报 |
| 第三幕 · AI 拒绝错误 | 1' | "齿轮舱翼肋板厚改成 0.5 mm"，工艺审查官拦截并给出建议值 | 工程可信 |
| 第四幕 · 目标调优 | 2' | "减重 10%"，第 1 轮被驳回 → 第 2、3 轮收敛，曲线实时绘制 | 重试回路动画、收敛曲线 |
| 第五幕 · 设计空间 | 1' | 参数扫描 → 帕累托前沿 → 点击一个点，CATIA 切换到该方案 | 数据驱动设计 |
| 第六幕 · 一句话造翼盒 | 2' | NACA 翼盒从点、线、面到体逐步生成，插入装配体 | 创成式全流程 |
| 第七幕 · 出图与归档 | 0.5' | A3 国标图纸 PDF 预览 + 设计评审单 | 落地交付 |
| 彩蛋 · MCP 开放性 | 0.5' | 在 Claude Desktop 或 Cursor 中直接调用同一个 CATIA MCP Server | 标准协议，跨平台 |

---

## 11. 工程目录（规划）

```
catia大作业/
├─ README.md
├─ catia_mcp/                   # 内置开源 MCP 底层、工具模块、许可证和接入说明
├─ 动力翼段catia文件/            # 原始模型（只读）
├─ catia工程图模板/              # GB 模板
├─ environment.yml / requirements.txt / .env.example
├─ config/  settings.yaml · param_map/ · rules/
├─ backend/
│  ├─ api/                      # FastAPI 路由 + WebSocket 事件流
│  ├─ agents/                   # state · graph · roles/(chief, librarian, modeler, process, structure, drafter, archivist)
│  ├─ prompts/                  # 提示词库（按角色 + 版本）
│  ├─ catia_mcp/                # server.py + tools/(session, query, modify, measure, part, gsd, wingbox, assembly, drawing, export)
│  ├─ engineering/              # 规则引擎、结构估算、NACA 几何
│  ├─ knowledge/                # docs/ · ingest · retriever
│  ├─ kg/                       # neo4j / networkx 双后端
│  ├─ voice/                    # asr(faster-whisper) · tts(edge-tts)
│  └─ report/                   # 评审单模板
├─ frontend/                    # Vue3 + Vite + three.js + ECharts + Vue Flow + 3d-force-graph
├─ scripts/  setup_env.ps1 · install_gb_template.ps1 · scan_model.py · build_kb.py · warmup.ps1 · run.ps1
├─ tests/                       # 规则单测、MCP 冒烟测试、端到端剧本测试
└─ workspace/                   # 工作副本、版本、导出、日志、检查点（运行期生成）
```

---

## 12. 实施计划

| 阶段 | 内容 | 验收 |
|---|---|---|
| M0 环境 | conda 环境、依赖、Neo4j、GB 模板安装、COM 连通 | 脚本读出任一零件的参数表 |
| M1 模型理解 | F0 扫描、STL/截图导出、零件知识卡 | 26 个零件全部扫描成功 |
| M2 MCP 工具层 | 查询、修改、测量、版本、导出 | 硬编码修改 → 重建 → 回滚全部通过 |
| M3 知识与规则 | RAG、图谱、规则引擎、结构估算 | 正反用例判定正确，检索带出处 |
| M4 多智能体 | LangGraph 7 角色、并行会审、人在回路、检查点 | 第二、三、四幕跑通 |
| M5 生成能力 | 实体特征库、GSD 曲面库、翼盒生成器、装配插入 | 第六幕跑通 |
| M6 出图与分析 | 工程图、干涉检查、帕累托探索 | 第五、七幕跑通 |
| M7 驾驶舱 | 前端各页面、3D 联动、热力图、语音、评审单 | 完整剧本彩排 3 次无故障 |

---

## 13. 风险与演示保障

| 风险 | 对策 |
|---|---|
| 模型参数没有语义 | F0 语义化 + 人工确认 + 白名单 |
| 修改 Loft 衍生零件后重建失败 | 白名单限制 + 执行后检查重建状态 + 自动回滚 + 失败入库 |
| COM 不稳定 | MCP Server 独立进程独占，带心跳、重连和超时 |
| 翼盒生成链长、容易失败 | 原子工具逐步校验；分级交付：蒙皮 → 加翼肋 → 加梁和减轻孔 |
| DeepSeek 输出不稳定或网络波动 | JSON 模式 + Pydantic 校验 + 自动重问；关键剧本有缓存 |
| 大模型编造数值 | 来源三元组 + 规则层兜底 + 知识出处 |
| **答辩现场翻车** | 🛡️ **演示保险丝**：① `warmup.ps1` 预热 CATIA 和模型；② **自动驾驶演示模式**，按剧本自动执行；③ 所有事件流**录制回放**，CATIA 或网络出问题时可无缝切换到回放模式 |

---

## 14. 待确认 / 需要配合

- [x] 允许开发时启动 CATIA 扫描模型（只读，使用工作副本）
- [x] 许可证：GSD、Drafting、DMU、GPS 均可用
- [x] 管理员权限：用于安装 GB 模板和 Neo4j
- [ ] DeepSeek API Key（M4 前提供，写入 `.env`，不提交到仓库）

---

*以上为原始方案 v0.2。桌面端已实现的功能与使用限制见本文开头。*
