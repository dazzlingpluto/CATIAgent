"""Turn a chat request into calls to tools advertised by the external CATIA server."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

from jsonschema import ValidationError, validate

from backend import config

OUTPUTS = {"catia_export", "catia_screenshot", "catia_save_document"}
NEW_DOCS = {"catia_new_part", "catia_new_product", "catia_new_drawing", "catia_open_document"}
EXTENSIONS = {".catpart", ".catproduct", ".catdrawing", ".step", ".stp", ".igs", ".iges", ".stl"}
FORMATS = {"step": "stp", "stp": "stp", "iges": "igs", "igs": "igs", "stl": "stl",
           "pdf": "pdf", "3dxml": "3dxml", "vrml": "wrl", "wrl": "wrl", "cgr": "cgr"}
VIEWS = {"正视图": "front", "主视图": "front", "俯视图": "top", "仰视图": "bottom",
         "左视图": "left", "右视图": "right", "后视图": "back", "轴测": "isometric"}
LABELS = {
    "new_part": "新建零件", "new_product": "新建装配", "open_document": "打开文档",
    "save_document": "另存文档", "get_active_document_info": "查看当前文档",
    "create_sketch": "新建草图", "close_sketch": "退出草图", "sketch_circle": "绘制圆",
    "sketch_centered_rectangle": "绘制矩形", "pad": "拉伸", "pocket": "切除",
    "set_parameter": "修改参数", "get_parameters": "读取参数", "list_features": "查看特征",
    "update_part": "更新零件", "get_inertia": "测量体积、质量和重心",
    "set_view": "调整视图", "fit_all": "适应窗口", "export": "导出文件",
    "screenshot": "保存截图", "new_drawing": "新建工程图", "drawing_add_view": "生成主视图",
    "drawing_projection_view": "添加投影视图", "get_bounding_box": "测量包围盒",
    "list_documents": "列出文档", "list_components": "查看装配组件", "list_constraints": "查看约束",
    "gsd_create_geoset": "新建几何图形集", "gsd_plane_offset": "创建偏移平面",
    "gsd_circle": "绘制截面圆", "gsd_multi_section_surface": "生成多截面曲面",
    "gsd_thick_surface": "加厚曲面", "add_component": "插入已有组件",
}


def validate_arguments(tool: dict, args: dict) -> None:
    if not isinstance(args, dict):
        raise ValueError("参数必须是 JSON 对象。")
    json.dumps(args, allow_nan=False)
    schema = tool["inputSchema"]
    unknown = args.keys() - schema.get("properties", {}).keys()
    if unknown and "properties" in schema and not schema.get("additionalProperties"):
        raise ValueError("未知参数 " + "、".join(sorted(unknown)))
    try:
        validate(args, schema)
    except ValidationError as exc:
        raise ValueError(f"{tool['name']} 参数错误。{exc.message}") from exc


def step(tool: str, **kwargs) -> dict:
    return {"tool": "catia_" + tool, "arguments": kwargs}


def _dimension(query: str, label: str, default: float) -> float:
    m = re.search(r"(?:" + label + r")\s*(?:是|为|=|约|[:：])?\s*(-?\d+(?:\.\d+)?)\s*(cm|厘米|米|m\b)?", query, re.I)
    if not m:
        return default
    factor = {"cm": 10, "厘米": 10, "米": 1000, "m": 1000}.get((m[2] or "").lower(), 1)
    value = float(m[1]) * factor
    if not 0 < value < 1e7:
        raise ValueError("请输入有效的正数尺寸。")
    return value


def _solid(query: str) -> list[dict]:
    steps = [step("new_part"), step("create_sketch", plane="xy")]
    height = _dimension(query, "厚度?|高度?", 15)
    if re.search("长方体|方块|板材|矩形板|立方体|方板", query):
        dims = re.search(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)", query)
        if dims:
            width, depth, height = map(float, dims.groups())
        else:
            width = _dimension(query, "长度?|边长", 80)
            depth = _dimension(query, "宽度?", width if "立方体" in query else 50)
            if "立方体" in query:
                height = width
        if min(width, depth, height) <= 0 or not all(map(math.isfinite, [width, depth, height])):
            raise ValueError("长、宽和高都应为正数。")
        steps.append(step("sketch_centered_rectangle", width=width, height=depth))
    elif re.search("圆柱|法兰|圆盘|圆环|垫圈|圆筒|套筒|圆管", query):
        height = _dimension(query, "厚度?|高度?|长度?", 15)
        flange = "法兰" in query
        default_radius = 60 if flange else 25
        if "外径" in query:
            radius = _dimension(query, "外径", 2 * default_radius) / 2
        else:
            radius = _dimension(query, r"(?<!孔)直径|[ΦφØ]", 2 * _dimension(query, "半径", default_radius)) / 2
        inner = _dimension(query, "中心孔(?:直径|径)?|内径|通孔(?:直径)?", 40 if flange else 0) / 2
        if not inner and re.search("圆环|垫圈|圆筒|套筒|圆管", query):
            raise ValueError("请补充内径，例如「外径 60，内径 40，高 20 的圆筒」。")
        if inner >= radius:
            raise ValueError("内径必须小于外径。")
        steps.append(step("sketch_circle", radius=radius))
        if inner:
            steps.append(step("sketch_circle", radius=inner))
        if re.search("螺栓孔|均布|分度圆", query):
            count = re.search(r"(\d+)\s*(?:个|孔)", query)
            pitch = _dimension(query, "分度圆(?:直径)?", 0) / 2
            hole = _dimension(query, r"螺栓孔(?:直径|径)?|孔径|直径(?=\s*\d+(?:\.\d+)?\s*(?:mm|毫米)?\s*的?螺栓孔)", 0) / 2
            n = int(count[1]) if count else 0
            if not (2 <= n <= 40 and hole > 0 and inner + hole < pitch < radius - hole
                    and hole < pitch * math.sin(math.pi / n)):
                raise ValueError("请检查分度圆、孔径和数量，确保各孔在端面内且互不相交。")
            for i in range(n):
                angle = i * 2 * math.pi / n
                steps.append(step("sketch_circle", cx=round(pitch*math.cos(angle), 6),
                                  cy=round(pitch*math.sin(angle), 6), radius=hole))
    else:
        raise ValueError("本地可创建圆柱、长方体、法兰盘和圆筒。复杂建模可以切换到在线模式或打开 MCP 工具箱。")
    return [*steps, step("close_sketch"), step("pad", height=height), step("fit_all")]


def _transition(query: str) -> list[dict]:
    height = _dimension(query, "长度?|高度?", 200)
    start = _dimension(query, "入口半径", _dimension(query, "入口直径", 120) / 2)
    end = _dimension(query, "出口半径", _dimension(query, "出口直径", 80) / 2)
    steps = [
        step("new_part"), step("gsd_create_geoset", name="Sections"),
        step("gsd_plane_offset", base_plane="xy", offset=height, name="EndPlane"),
        step("gsd_circle", center=[0, 0, 0], support_plane="xy", radius=start, name="Inlet"),
        step("gsd_circle", center=[0, 0, height], support_plane="EndPlane", radius=end, name="Outlet"),
        step("gsd_multi_section_surface", sections=["Inlet", "Outlet"], name="Transition"),
    ]
    thickness = _dimension(query, "加厚|壁厚", 0)
    if thickness:
        if thickness >= min(start, end):
            raise ValueError("请检查加厚尺寸与截面半径。")
        steps.append(step("gsd_thick_surface", surface="Transition", thickness1=thickness))
    return [*steps, step("fit_all")]


def offline(query: str, attached: bool = False) -> dict:
    q = query.strip()
    if re.search(r"怎么|如何|为什么|教程|常见原因|怎样|失败|什么是", q):
        return {"answer": help_text(q)}
    if re.search("删除|关闭文档|覆盖|撤销|回滚|清空", q):
        raise ValueError("请在 CATIA 中核对目标，或从 MCP 工具箱选择相应操作。")
    if re.search("不要|取消|先别|不用|不需要", q):
        return {"answer": "没有执行操作。请只写下要做的步骤，或在设置中启用在线对话。"}
    steps = []
    building = re.search("新建|创建|做一个|做个|生成|建模|画一个|设计一个|绘制", q)
    drawing = re.search("出图|三视图|投影视图|(?:创建|新建|生成|绘制|制作|出一张).*工程图", q)
    if re.search("插入组件|添加组件|插入.*装配|加入.*装配", q):
        if not attached:
            raise ValueError("请用加号选择要插入的组件文件。")
        if re.search("新建装配|新装配", q):
            steps.append(step("new_product"))
        steps.append(step("add_component", file_path="attachment"))
    elif building and not (drawing and not re.search("圆柱|长方体|法兰|圆筒", q)):
        if re.search("空白零件|新建零件$|新建一个零件$", q):
            steps.append(step("new_part"))
        elif re.search("空白装配|新建装配体?$", q):
            steps.append(step("new_product"))
        elif re.search("变截面.*管|异径管|圆锥管", q):
            steps.extend(_transition(q))
        else:
            steps.extend(_solid(q))
    if re.search("改为|改成|设为|调整为|修改", q):
        change = re.search(r"""[「“\'"](.+?)[」”\'"]\s*(?:改成|改为|设为|调整为)\s*(-?\d+(?:\.\d+)?)\s*(?:mm|毫米)?[。]?$""", q)
        if not change:
            raise ValueError("请先查看参数，再使用完整名称，例如「长度」改为 30。")
        steps.extend([step("set_parameter", name=change[1], value=float(change[2])), step("update_part")])
    else:
        for pattern, tool in (
            ("所有文档|打开的文档|文档列表|已打开", "list_documents"),
            ("查看当前文档|当前文档信息|文档详情|当前模型信息", "get_active_document_info"),
            ("参数", "get_parameters"), ("特征树|特征列表|列出特征", "list_features"),
            ("装配树|装配结构|组件列表", "list_components"), ("装配约束", "list_constraints"),
            ("包围盒|外接框", "get_bounding_box"), ("适应窗口", "fit_all"),
            ("公式关系", "list_relations"), ("曲面元素", "gsd_list_elements"),
            ("诊断", "diagnose"),
        ):
            if re.search(pattern, q):
                steps.append(step(tool))
    if "距离" in q:
        names = re.findall(r"(?:Face|Edge|Pad|Point|Plane)\.\d+", q, re.I)
        if len(names) != 2:
            raise ValueError("请给出两个元素名，例如 Face.1 和 Face.2。")
        steps.append(step("measure_distance", element1=names[0], element2=names[1]))
    if re.search("体积|质量|重量|惯量|重心|表面积|多重", q) or ("测量" in q and not steps):
        steps.append(step("get_inertia"))
    if not drawing:
        for label, view in VIEWS.items():
            if label in q:
                steps.append(step("set_view", view=view))
                break
    if re.search("截图|截屏", q):
        steps.append(step("screenshot", file_path="view.jpg"))
    formats = []
    if re.search("导出|另存为|export", q, re.I):
        requested = re.findall(r"\b(" + "|".join(FORMATS) + r")\b", q.lower(), re.ASCII)
        formats = list(dict.fromkeys(FORMATS[fmt] for fmt in requested))
        if not formats:
            raise ValueError("请指定一种导出格式，例如 STEP、STL 或 PDF。")
    if drawing:
        # A new drawing changes the active document. Export the model while it is still active.
        steps.extend(step("export", file_path="model." + ext) for ext in formats if ext != "pdf")
        formats = [ext for ext in formats if ext == "pdf"]
        steps.extend([step("new_drawing"), step("drawing_add_view", name="Front", plane="xy", x=120, y=140)])
        for label, direction in (("俯视图", "top"), ("左视图", "left"), ("右视图", "right")):
            if label in q or ("三视图" in q and direction in ("top", "left")):
                steps.append(step("drawing_projection_view", parent_view="Front", direction=direction))
    if formats:
        steps.extend(step("export", file_path="model." + ext) for ext in formats)
    elif "保存" in q and "截图" not in q:
        ext = "CATDrawing" if drawing else "CATProduct" if "装配" in q else "CATPart"
        steps.append(step("save_document", file_path="model." + ext))
    if not steps and not attached:
        return {"answer": help_text(q)}
    return {"steps": steps}


def help_text(query: str) -> str:
    topics = config.resolve_path("backend/knowledge/docs").glob("*.md")
    hits = []
    for path in topics:
        for section in path.read_text(encoding="utf-8").split("## "):
            title, _, text = section.partition("\n")
            if not text.strip():
                continue
            score = sum(len(word) for word in title.split("、") if word and word.lower() in query.lower())
            if score:
                hits.append((score, text.strip()))
    return max(hits)[1] if hits else (
        "可以直接告诉我尺寸，比如「创建一个直径 50 mm、高 20 mm 的圆柱」，"
        "也可以让我查看参数、测量体积或导出 STEP。更复杂的需求可以在设置中开启在线模式。"
    )


def online(query: str, tools: list[dict], context: list[dict], attachment: str, settings: dict) -> dict:
    from openai import OpenAI

    if not settings["api_key"]:
        raise ValueError("请在设置中填写 API Key，或切换到本地模式。")
    prompt = config.resolve_path("backend/agents/instructions.md").read_text(encoding="utf-8")
    payload = {"history": context[-8:], "question": query, "attachment": Path(attachment).name,
               "tools": [{k: item.get(k) for k in ("name", "description", "inputSchema")} for item in tools]}
    with OpenAI(api_key=settings["api_key"], base_url=settings["base_url"], timeout=60, max_retries=0) as client:
        reply = client.chat.completions.create(
            model=settings["model"], response_format={"type": "json_object"},
            messages=[{"role": "system", "content": prompt},
                      {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        )
    return json.loads(reply.choices[0].message.content or "{}")


def prepare(raw: dict, tools: list[dict], attachment: str = "") -> dict:
    if not isinstance(raw, dict):
        raise ValueError("没有收到有效的方案。")
    calls = raw.get("steps", [])
    if not isinstance(calls, list) or len(calls) > 80:
        raise ValueError("请将任务拆成较短的操作。")
    if not calls and raw.get("answer"):
        return {"answer": str(raw["answer"])}
    inserting = False
    if attachment:
        path = Path(attachment)
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            raise ValueError("请选择可用的 CATIA 或交换格式文件。")
        inserting = any(isinstance(c, dict) and c.get("tool") == "catia_add_component" for c in calls)
        if not inserting:
            calls = [step("open_document", file_path=str(path.resolve())), *calls]
    if not calls:
        raise ValueError("没有收到可执行操作，请补充说明。")
    schemas = {item["name"]: item for item in tools if item["name"].startswith("catia_")}
    result = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    for index, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ValueError("步骤格式错误。")
        name = call.get("tool")
        if not isinstance(name, str) or name not in schemas:
            raise ValueError(f"外部服务未提供 {name}，未执行任何操作。")
        if name in {"catia_disconnect", "catia_connect", "catia_close_document"}:
            raise ValueError("请通过连接按钮或 MCP 工具箱管理会话和关闭文档。")
        if not isinstance(call.get("arguments", {}), dict):
            raise ValueError("工具参数须为对象。")
        args = dict(call.get("arguments", {}))
        if name in OUTPUTS:
            suffix = Path(str(args.get("file_path", ""))).suffix.lower()
            if name == "catia_save_document":
                valid = {".catpart", ".catproduct", ".catdrawing"}
            elif name == "catia_screenshot":
                valid = {".jpg", ".bmp", ".tif"}
            else:
                valid = {"." + ext for ext in FORMATS}
            if suffix not in valid:
                raise ValueError(f"{name} 需要有效的输出扩展名。")
            directory = "generated" if name == "catia_save_document" else "exports"
            args["file_path"] = str(config.folder(directory) / f"CATIA_{stamp}_{index+1}{suffix}")
        elif name == "catia_add_component":
            if not attachment:
                raise ValueError("请用加号选择要插入的组件文件。")
            args["file_path"] = str(Path(attachment).resolve())
        elif name == "catia_open_document" and not (attachment and index == 0 and not inserting):
            raise ValueError("请点击输入框的加号选择要打开的文件。")
        elif "file_path" in args and name != "catia_open_document":
            raise ValueError("引用外部文件请在工具箱中手动选择并确认。")
        validate_arguments(schemas[name], args)
        result.append({"tool": name, "arguments": args, "label": LABELS.get(name[6:], name)})
    return {"steps": result}
