# 翼智内置的 CATIA V5 MCP

本目录以 [daiemon12/catia-v5-mcp-server](https://github.com/daiemon12/catia-v5-mcp-server) 的本地 0.2.2 源码快照为基础。原快照没有 Git 提交元数据。保留原作者的 [MIT 许可与版权声明](LICENSE)。项目直接包含运行源码，安装依赖和启动时均无需联网拉取上游项目。

## 使用统一服务

桌面端自动使用当前 Python 启动 `python -m backend.catia_mcp.server`。其他本机 MCP 客户端也可用 stdio 调用它。将命令设置为项目内 `.venv/Scripts/python.exe` 的绝对路径，将参数设为项目内 `backend/catia_mcp/server.py` 的绝对路径。只需要查询时可再传入 `--read-only`，或设置环境变量 `CATIA_MCP_READ_ONLY=1`。推荐一次只启动一个连接该 CATIA 实例的服务。

| 工具类别 | 常用入口 |
| --- | --- |
| 连接和诊断 | `get_status`、`catia_connect`、`catia_diagnose`、`catia_list_documents` |
| 草图和实体 | `catia_create_sketch`、`catia_sketch_circle`、`catia_pad`、`catia_groove`、`catia_boolean_remove` |
| 曲面 | `catia_gsd_spline`、`catia_gsd_sweep`、`catia_gsd_multi_section_surface`、`catia_gsd_thick_surface` |
| 装配和运动 | `catia_add_component`、`catia_coincidence_constraint`、`catia_kin_create_revolute_joint` |
| 参数与测量 | `catia_create_parameter`、`catia_set_formula`、`catia_get_inertia`、`catia_measure_distance` |
| 出图与导出 | `catia_new_drawing`、`catia_drawing_add_view`、`catia_export` |
| 翼智建模 | `create_solid_part`、`create_solid_assembly`、`create_gsd_surface_part` |
| 翼智工作区 | `list_parts`、`open_part`、`measure_part`、`set_parameters`、`rollback_version` |

在桌面端「MCP 工具箱」中按顺序运行下面的原生工具，即可建一个半径 25 mm、高 10 mm 的圆柱。每次操作前核对目标文档。新文档首次保存需要指定不存在的文件名。

<img src="../examples/mcp_toolbox.png" width="720" alt="MCP 工具箱中的旋转切槽参数和确认入口">

| 步骤 | 工具 | JSON 参数 |
| --- | --- | --- |
| 1 | `catia_connect` | `{}` |
| 2 | `catia_new_part` | `{"name":"Cylinder"}` |
| 3 | `catia_create_sketch` | `{"plane":"xy"}` |
| 4 | `catia_sketch_circle` | `{"radius":25}` |
| 5 | `catia_close_sketch` | `{}` |
| 6 | `catia_pad` | `{"height":10}` |
| 7 | `catia_get_inertia` | `{}` |
| 8 | `catia_save_document` | `{"file_path":"workspace/generated/cylinder.CATPart"}` |

圆柱的体积应约为 19.635 cm³。要通过第三方客户端重建[双槽皮带轮](../examples/double_groove_pulley.build.json)，读取 JSON 文件，将整个对象作为 `create_solid_part` 的 `spec` 参数。所有长度均用 mm，角度用度。原生工具的输入和返回格式随工具变化，调用前请查阅 `tools/list`。

## 使用范围

- 翼智的统一入口仅监听 stdio。相对文件路径从项目根目录解析。原生工具的文件路径限制在 `workspace/` 内。操作已有模型时先在桌面端导入副本。统一入口允许编辑本次会话新建的文档或工作区内的文档，禁止直接改写版本备份。原生另存为、截图和导出请指定新文件名。
- 工具箱对写入操作逐次确认。第三方客户端直接通过 MCP 发起调用时不会弹出翼智确认框，需在对应客户端设置权限。只读模式只提供查询、测量和连接所需操作，包括打开模型。原生工具不自动同步翼智模型目录、版本或工艺审查。
- 上游独立入口 `python -m catia_mcp` 仅供维护和兼容测试，只加载上游工具，不包含翼智工作区保护。翼智桌面端不会启动这个入口或打开 HTTP 端口。
- 工具可用性受 CATIA 版本、许可证、当前文档类型和拓扑影响。测量按原生工具标注的单位读取。未赋材料时翼智用配置密度估算质量，与 CATIA 默认材料返回值可能不同。

## 维护

- [server.py](server.py) 保留上游的工具模块、JSON Schema 校验、串行 STA 线程及错误结果，增加模块注册接口并适配 MCP Python SDK 1.x 和 2.x。日志只写到标准错误。连接支持仅探测已启动的 CATIA。
- [翼智服务](../backend/catia_mcp/server.py) 继承上游服务。[注册器](../backend/catia_mcp/registry.py) 将翼智工具加入同一个路由，PyCatia 包装同一 COM 对象。桌面端的写操作若遇通信中断不会自动重发。
- [实体](tools/part_design.py)和[曲面](tools/gsd.py)提供共享构造方法。翼智按指定零件、实体和草图调用，保留命名参数、逐步验收和失败诊断。新增自然语言特征还需同步更新规划协议、提示词、预审和执行测试。
- 升级上游时注意保留 [policy.py](policy.py) 的只读清单、文档命名兼容、草图生命周期和特征类型识别等本地改动。运行 [集成测试](../tests/test_bundled_mcp.py) 检查工具注册、只读权限、工作区、线程和断线行为。真机验证方法见[项目说明](../README.md)。
- `config/param_map/` 中仅随附模型的映射默认纳入 Git。新增需共享的示例模板时，将其映射文件加入仓库根目录的 `.gitignore` 例外清单。
