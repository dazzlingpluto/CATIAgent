"""Build independently editable CATParts and a positioned CATProduct on the CATIA STA."""
from __future__ import annotations

import json
import math
from copy import copy
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pycatia.mec_mod_interfaces.part_document import PartDocument
from pycatia.product_structure_interfaces.product_document import ProductDocument

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.registry import WingMindTools
from backend.catia_mcp.tools.build_solid import _new_path, build_solid_geometry
from backend.engineering.schemas import ComponentSpec, SolidBuildSpec
from backend.engineering.solid_review import review_solid


def _position(component: ComponentSpec) -> tuple[float, ...]:
    """CATIA stores the columns of Rz @ Ry @ Rx followed by the origin in mm."""
    x, y, z = map(math.radians, component.rotation_deg)
    cx, cy, cz = map(math.cos, (x, y, z))
    sx, sy, sz = map(math.sin, (x, y, z))
    return (
        cz * cy, sz * cy, -sy,
        cz * sy * sx - sz * cx, sz * sy * sx + cz * cx, cy * sx,
        cz * sy * cx + sz * sx, sz * sy * cx - cz * sx, cy * cx,
        *component.translation,
    )


def _target(mgr: CatiaManager, name: str, reserved: set[str]) -> Path:
    """Reserve stems across both document types, including not-yet-saved siblings."""
    trial = name
    index = 1
    while True:
        path = _new_path(mgr, trial)
        product = path.with_suffix(".CATProduct")
        key = path.stem.casefold()
        if (
            key not in reserved and not path.is_reserved() and not product.exists() and not mgr.find_open_document(product)
            and not (mgr.previews_dir / f"{path.stem}.png").exists()
        ):
            reserved.add(key)
            return path
        index += 1
        trial = f"{name}_{index}"


def _catalog(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"parts": {}, "assembly_tree": {}}


def _model_names(catalog: dict[str, Any]) -> set[str]:
    return {key.casefold() for group in ("parts", "assemblies") for key in catalog.get(group, {})}


@dataclass
class _Component:
    spec: ComponentSpec
    doc: PartDocument
    path: Path
    geometry: dict[str, Any]
    measure: dict[str, Any]


def _place(assembly: ProductDocument, parts: list[_Component]) -> None:
    root = assembly.product
    children = root.products
    for item in parts:
        instance = children.add_external_component(item.doc)
        instance.position.set_components(_position(item.spec))
    root.update()
    if children.count != len(parts):
        raise ValueError(f"应有 {len(parts)} 个组件，实际得到 {children.count} 个")
    for i, item in enumerate(parts, 1):
        instance = children.item(i)
        if instance.reference_product.part_number != item.path.stem:
            raise ValueError(f"组件 {i} 未引用预期的零件 {item.path.name}")
        actual = instance.position.get_components()
        expected = _position(item.spec)
        if len(actual) != 12 or not all(
            math.isclose(a, b, abs_tol=1e-6, rel_tol=0.0) for a, b in zip(actual, expected)
        ):
            raise ValueError(f"组件 {item.path.stem} 定位校验失败，期望 {expected}，实际 {actual}")


def _save(doc: Any, path: Path, spec: SolidBuildSpec, files: list[Path]) -> None:
    if path.exists():
        raise FileExistsError(f"文件已存在，拒绝覆盖 {path.name}")
    doc.com_object.SaveAs(str(path))
    files.append(path)
    if not path.is_file() or not path.stat().st_size:
        raise OSError(f"CATIA 未生成有效文件 {path.name}")
    metadata = path.with_suffix(".build.json")
    with metadata.open("x", encoding="utf-8") as output:
        files.append(metadata)
        output.write(spec.model_dump_json(indent=2))


def _register(
    mgr: CatiaManager, parts: list[_Component], path: Path, spec: SolidBuildSpec, result: dict[str, Any],
) -> None:
    """Publish all catalog entries in one replace after saving the linked documents."""
    catalog_path = mgr.catalog_path
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=catalog_path.parent, prefix=".assembly-") as tmp:
        # Use the standard part registry without changing the manager shared by other tools.
        staged = copy(mgr)
        staged.catalog_path = Path(tmp) / catalog_path.name
        components = []
        for item in parts:
            reg = staged.register_part_in_catalog(
                doc=item.doc, file_path=item.path, source_group="generated",
                display_name=item.spec.display_name, category=item.spec.category,
                description=item.spec.description or item.spec.rationale,
                param_map_entries=item.geometry["param_map"],
            )
            components.append({
                **reg, **item.geometry, "measure": item.measure,
                "translation": list(item.spec.translation), "rotation_deg": list(item.spec.rotation_deg),
            })
        # Read the live catalog only at publication, preserving entries made during modelling.
        published = _catalog(staged.catalog_path)["parts"]
        if set(published) != {p.path.stem for p in parts}:
            raise ValueError("组件归档数量或名称与装配不一致")
        catalog = _catalog(catalog_path)
        current = _model_names(catalog)
        if any(name.casefold() in current for name in (path.stem, *published)):
            raise FileExistsError("归档时发现同名模型，已保留原目录记录")
        catalog.setdefault("parts", {}).update(published)
        catalog["part_count"] = len(catalog["parts"])
        catalog.setdefault("assemblies", {})[path.stem] = {
            "part_name": path.stem, "display_name": spec.display_name, "file_path": str(path),
            "preview_url": f"/workspace/previews/{path.stem}.png" if result["screenshot_path"] else "",
            "measure": result["measure"],
            "components": [
                {"part_name": item.path.stem, "translation": item.spec.translation,
                 "rotation_deg": item.spec.rotation_deg} for item in parts
            ],
        }
        staged.catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.catalog_path.replace(catalog_path)
        result["components"] = components


def build_assembly(mgr: CatiaManager, spec_dict: dict[str, Any]) -> dict[str, Any]:
    result = {
        "ok": False, "builder": "assembly", "part_name": spec_dict.get("part_name", ""),
        "file_path": "", "screenshot_path": "", "components": [], "measure": {},
    }
    docs: list[Any] = []
    files: list[Path] = []
    stage = "装配方案校验"
    try:
        spec = SolidBuildSpec.model_validate(spec_dict)
        if not spec.components:
            raise ValueError("请在 components 中指定至少两个组件")
        review = review_solid(spec)
        if not review.passed:
            result["review"] = review.model_dump()
            raise ValueError(" / ".join(issue.message for issue in review.issues))
        reserved = _model_names(_catalog(mgr.catalog_path))
        for folder in (mgr.working_copy_dir, mgr.imported_dir):
            reserved.update(p.stem.casefold() for p in folder.glob("*.CATProduct"))
        path = _target(mgr, spec.part_name, reserved).with_suffix(".CATProduct")
        result["part_name"] = spec.part_name = path.stem
        parts = []
        for component in spec.components:
            stage = f"创建组件 {component.part_name}"
            target = _target(mgr, component.part_name, reserved)
            component.part_name = target.stem
            doc = PartDocument(mgr.caa.documents.add("Part").com_object)
            docs.append(doc)
            doc.product.part_number = target.stem
            stage = f"组件重建 {target.stem}"
            geometry = build_solid_geometry(mgr, doc, component.as_part())
            if component.color_rgb is not None:
                selected = doc.com_object.Selection
                selected.Clear()
                try:
                    selected.Add(doc.part.main_body.com_object)
                    selected.VisProperties.SetRealColor(*component.color_rgb, 1)
                finally:
                    selected.Clear()
            stage = f"测量组件 {target.stem}"
            measure = mgr.measure_part(doc)
            for key in ("volume_cm3", "mass_g"):
                if not math.isfinite(measure[key]) or measure[key] <= 0:
                    raise ValueError(f"组件测量结果无效，{key}={measure[key]}")
            parts.append(_Component(component, doc, target, geometry, measure))

        # No files or catalog entries if even the last component failed to rebuild.
        for item in parts:
            stage = f"保存组件 {item.path.name}"
            _save(item.doc, item.path, item.spec.as_part(), files)
        stage = "装配定位"
        assembly = ProductDocument(mgr.caa.documents.add("Product").com_object)
        docs.append(assembly)
        assembly.product.part_number = path.stem
        _place(assembly, parts)
        stage = "保存装配体"
        _save(assembly, path, spec, files)
        result.update({
            "file_path": str(path), "component_count": len(parts),
            "measure": {
                "volume_cm3": round(math.fsum(p.measure["volume_cm3"] for p in parts), 4),
                "mass_g": round(math.fsum(p.measure["mass_g"] for p in parts), 3),
                "estimated_density": any(p.measure.get("estimated_density") for p in parts),
            },
        })
        try:
            png = mgr.previews_dir / f"{path.stem}.png"
            mgr.capture_image(assembly, png)
            if not png.is_file():
                raise OSError("未生成装配截图")
            result["screenshot_path"] = str(png)
        except Exception as exc:
            result["warning"] = f"装配截图失败，{exc}"
        stage = "装配归档"
        _register(mgr, parts, path, spec, result)
        result["ok"] = True
        try:
            assembly.activate()
        except Exception as exc:
            result["warning"] = f"装配体已保存，激活窗口失败，{exc}"
    except Exception as exc:
        problems = [f"CATIA {stage}失败，{exc}"]
        for doc in reversed(docs):
            try:
                doc.close()
            except Exception as close_error:
                problems.append(f"关闭新建文档失败，{close_error}")
        if not result["file_path"] and len(problems) == 1:
            # Only unpublished files exclusively created by this invocation.
            for file in reversed(files):
                try:
                    mgr.assert_workspace_path(file).unlink(missing_ok=True)
                except Exception as cleanup_error:
                    problems.append(f"清理 {file.name} 失败，{cleanup_error}")
        result["retryable"] = stage.startswith("组件重建 ") and len(problems) == 1 and not files
        result["error"] = "。".join(problems)
    return result


def register_build_assembly_tools(mcp: WingMindTools, mgr: CatiaManager) -> None:
    @mcp.tool(spec=SolidBuildSpec)
    def create_solid_assembly(spec: dict[str, Any]) -> dict[str, Any]:
        """Build linked CATParts and verify every instance placement in a new CATProduct."""
        return build_assembly(mgr, spec)
