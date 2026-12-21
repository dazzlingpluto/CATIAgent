from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import load_settings, resolve_path  # noqa: E402

PART_META: dict[str, tuple[str, str, str]] = {
    "aileron_rib": ("副翼翼肋", "翼肋", "副翼段翼肋，包含多截面裁剪、减轻孔与切槽阵列特征。"),
    "gear_rib": ("起落架舱翼肋", "翼肋", "起落架舱主承力翼肋，包含壳体抽壳与加强凸台特征。"),
    "bomb_rib": ("弹舱翼肋", "翼肋", "弹舱区域翼肋，包含壳体抽壳、凸台与边缘倒圆特征。"),
    "hydra_rib": ("液压舱翼肋", "翼肋", "液压作动系统安装翼肋，包含壳体抽壳与安装凸台。"),
    "aileron_pin": ("副翼铰链销钉", "标准件/销钉", "副翼连接销钉，由圆柱草图与凸台拉伸构成。"),
    "gear_pin": ("起落架销钉", "标准件/销钉", "起落架连接销钉，由圆柱草图与凸台拉伸构成。"),
    "aileron_skin": ("副翼蒙皮", "蒙皮", "副翼气动蒙皮，包含包络曲面与壳体内部厚度。"),
    "tank_skin": ("油箱蒙皮", "蒙皮", "机身油箱段蒙皮。"),
    "LE": ("机翼前缘", "前缘/后缘", "机翼前缘结构件。"),
    "TE": ("机翼后缘", "前缘/后缘", "机翼后缘结构件。"),
    "rib_beams": ("主翼肋梁", "翼梁", "动力翼段主梁结构，带多个前/后缘减轻槽阵列。"),
    "beams_aileron": ("副翼翼梁", "翼梁", "副翼段翼梁结构。"),
    "wing_loft_taper": ("主翼气动放样基准", "气动外形", "全翼段多截面放样外形基准实体。"),
    "gear_door": ("起落架舱门", "起落架", "起落架舱门结构件。"),
    "wheel": ("机轮", "起落架", "起落架机轮旋转体零件。"),
    "oleo_strut": ("油气减震支柱", "起落架", "起落架油气减震支柱。"),
    "oleo_hinge": ("减震支柱铰链", "起落架", "起落架减震支柱铰链座。"),
    "hydra_strut": ("液压作动筒支柱", "液压作动", "液压作动筒连接支柱。"),
    "hydra_hinge": ("液压作动铰链", "液压作动", "液压作动筒安装铰链。"),
    "bomb": ("外挂弹体", "外挂/武器", "机翼外挂物模型，含旋转体与尾翼圆周阵列。"),
    "gun": ("航炮身管", "外挂/武器", "航炮主体及安装座。"),
    "gun_fastener": ("航炮紧固件", "外挂/武器", "航炮固定支架紧固件。"),
}

CURATED_PARAMS: dict[str, list[dict[str, Any]]] = {
    "gear_rib": [
        {
            "semantic_name": "Web_Thickness",
            "display_name": "壳体壁厚",
            "catia_name": "零件几何体\\盒体.2\\内部厚度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 10.0,
            "min_val": 2.0,
            "max_val": 15.0,
            "editable": True,
            "aliases": ["壁厚", "腹板厚度", "壳体壁厚", "厚度", "板厚", "thickness"],
        },
        {
            "semantic_name": "Boss_Height",
            "display_name": "安装凸台高度",
            "catia_name": "零件几何体\\凸台.1\\第一限制\\长度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 20.0,
            "min_val": 10.0,
            "max_val": 35.0,
            "editable": False,
            "aliases": ["凸台高度", "凸台长度"],
        },
    ],
    "bomb_rib": [
        {
            "semantic_name": "Web_Thickness",
            "display_name": "壳体壁厚",
            "catia_name": "零件几何体\\盒体.2\\内部厚度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 9.0,
            "min_val": 2.0,
            "max_val": 15.0,
            "editable": True,
            "aliases": ["壁厚", "腹板厚度", "壳体壁厚", "厚度", "板厚", "thickness"],
        },
        {
            "semantic_name": "Fillet_Radius",
            "display_name": "边缘倒圆半径",
            "catia_name": "零件几何体\\倒圆角.1\\CstEdgeRibbon.1\\半径",
            "value_type": "float",
            "unit": "mm",
            "default_value": 3.5,
            "min_val": 1.0,
            "max_val": 8.0,
            "editable": True,
            "aliases": ["圆角", "倒圆", "倒圆半径", "圆角半径"],
        },
    ],
    "hydra_rib": [
        {
            "semantic_name": "Web_Thickness",
            "display_name": "壳体壁厚",
            "catia_name": "零件几何体\\盒体.2\\内部厚度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 10.0,
            "min_val": 2.0,
            "max_val": 15.0,
            "editable": True,
            "aliases": ["壁厚", "腹板厚度", "壳体壁厚", "厚度", "板厚", "thickness"],
        },
    ],
    "aileron_rib": [
        {
            "semantic_name": "Rib_Cut_Offset",
            "display_name": "翼肋截切偏移",
            "catia_name": "零件几何体\\平面.2\\偏移",
            "value_type": "float",
            "unit": "mm",
            "default_value": 12.0,
            "min_val": 6.0,
            "max_val": 20.0,
            "editable": True,
            "aliases": ["截切偏移", "偏移", "平面偏移", "厚度偏移", "offset"],
        },
        {
            "semantic_name": "Slot_Pattern_Count",
            "display_name": "翼肋切槽阵列数",
            "catia_name": "零件几何体\\矩形阵列.1\\目录数字 1",
            "value_type": "int",
            "unit": "-",
            "default_value": 9,
            "min_val": 5,
            "max_val": 10,
            "editable": True,
            "aliases": ["阵列数", "切槽数", "孔数", "减轻孔数", "数量"],
        },
    ],
    "aileron_skin": [
        {
            "semantic_name": "Skin_Thickness",
            "display_name": "蒙皮厚度",
            "catia_name": "零件几何体\\盒体.1\\内部厚度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 2.0,
            "min_val": 1.2,
            "max_val": 5.0,
            "editable": True,
            "aliases": ["厚度", "壁厚", "板厚", "蒙皮厚度", "蒙皮壁厚"],
        },
    ],
    "aileron_pin": [
        {
            "semantic_name": "Pin_Length",
            "display_name": "销钉长度",
            "catia_name": "零件几何体\\凸台.1\\第一限制\\长度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 454.0,
            "min_val": 300.0,
            "max_val": 500.0,
            "editable": True,
            "aliases": ["长度", "总长", "销长", "length"],
        },
        {
            "semantic_name": "Pin_Radius",
            "display_name": "销钉半径",
            "catia_name": "零件几何体\\凸台.1\\草图.1\\半径.1\\半径",
            "value_type": "float",
            "unit": "mm",
            "default_value": 4.96,
            "min_val": 3.0,
            "max_val": 8.0,
            "editable": True,
            "aliases": ["半径", "销半径", "radius"],
        },
    ],
    "gear_pin": [
        {
            "semantic_name": "Pin_Length",
            "display_name": "销钉长度",
            "catia_name": "零件几何体\\凸台.1\\第一限制\\长度",
            "value_type": "float",
            "unit": "mm",
            "default_value": 45.0,
            "min_val": 25.0,
            "max_val": 80.0,
            "editable": True,
            "aliases": ["长度", "总长", "销长", "length"],
        },
        {
            "semantic_name": "Pin_Radius",
            "display_name": "销钉半径",
            "catia_name": "零件几何体\\凸台.1\\草图.1\\半径.1\\半径",
            "value_type": "float",
            "unit": "mm",
            "default_value": 7.071,
            "min_val": 4.0,
            "max_val": 12.0,
            "editable": True,
            "aliases": ["半径", "销半径", "radius"],
        },
    ],
}


def build_draft_params(part_info: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for p in part_info.get("parameters", []):
        if not p.get("is_numeric") or p.get("read_only") or p.get("has_relation"):
            continue
        sn = p["short_name"]
        if any(skip in sn for skip in ("活动", "Activity", "多截面实体", "GeometryFromExcel", "厚薄 2", "第二限制\\深度")):
            continue
        if any(k in sn for k in ("第一限制\\长度", "第一限制\\深度", "内部厚度", "半径", "间距 1", "目录数字 1", "角编号")):
            val = float(p["value"]) if isinstance(p["value"], (int, float)) else 0.0
            if val <= 0:
                continue
            is_int = isinstance(p["value"], int) and p.get("unit") == "-"
            candidates.append(
                {
                    "semantic_name": f"Param_{len(candidates) + 1}",
                    "display_name": sn.split("\\")[-2] + "_" + sn.split("\\")[-1] if "\\" in sn else sn,
                    "catia_name": sn,
                    "value_type": "int" if is_int else "float",
                    "unit": p.get("unit", "mm"),
                    "default_value": p["value"],
                    "min_val": round(val * 0.5, 2),
                    "max_val": round(val * 1.5, 2),
                    "editable": False,
                    "aliases": [],
                }
            )
        if len(candidates) >= 6:
            break
    return candidates


def main() -> int:
    settings = load_settings()
    catalog_path = resolve_path(settings["paths"]["catalog_path"])
    param_map_dir = resolve_path(settings["paths"]["param_map_dir"])
    param_map_dir.mkdir(parents=True, exist_ok=True)

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    parts = catalog.get("parts", {})
    for part_name, info in parts.items():
        disp, cat, desc = PART_META.get(part_name, (part_name, "其他结构件", "动力翼段零件。"))
        params = CURATED_PARAMS.get(part_name) or build_draft_params(info)
        doc = {
            "part_name": part_name,
            "display_name": disp,
            "category": cat,
            "description": desc,
            "parameters": params,
        }
        out = param_map_dir / f"{part_name}.yaml"
        out.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"Generated {len(parts)} param_map YAML files in {param_map_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
