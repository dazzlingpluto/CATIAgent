from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pycatia.in_interfaces.application import Application
from pycatia.knowledge_interfaces.parameter import Parameter
from pycatia.mec_mod_interfaces.part_document import PartDocument
from pycatia.product_structure_interfaces.product_document import ProductDocument

from catia_mcp.connection import CATIAConnection
from catia_mcp.tools.measurement import _bound_measurable, read_measurable_array
from backend.config import PROJECT_ROOT, load_settings, resolve_path


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_stderr(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    sys.stderr.write(f"[catia_core {ts}] {msg}\n")
    sys.stderr.flush()


class CatiaWorkspaceError(RuntimeError):
    """Raised when a path escapes the protected workspace or CATIA fails."""


class CatiaManager:
    """PyCatia workspace operations on the upstream server’s single COM worker."""

    def __init__(self, connection: CATIAConnection | None = None) -> None:
        self.connection = connection or CATIAConnection()
        self.settings = load_settings()
        self.working_copy_dir = resolve_path(self.settings["paths"]["working_copy_dir"])
        self.generated_dir = _ensure_dir(resolve_path(self.settings["paths"].get("generated_dir", "workspace/generated")))
        self.imported_dir = _ensure_dir(resolve_path(self.settings["paths"].get("imported_dir", "workspace/imported")))
        self.versions_dir = _ensure_dir(resolve_path(self.settings["paths"]["versions_dir"]))
        self.previews_dir = _ensure_dir(resolve_path(self.settings["paths"]["previews_dir"]))
        self.catalog_path = resolve_path(self.settings["paths"]["catalog_path"])
        self.param_map_dir = _ensure_dir(resolve_path(self.settings["paths"]["param_map_dir"]))
        self.source_dir = resolve_path(self.settings["paths"]["source_models_dir"])
        self.default_density_kg_m3 = float(
            self.settings.get("material_default", {}).get("density_kg_m3", 2810.0)
        )
        self._caa: Application | None = None

    def assert_workspace_path(self, path: Path) -> Path:
        resolved = path.resolve()
        ws_root = (PROJECT_ROOT / "workspace").resolve()
        try:
            resolved.relative_to(ws_root)
        except ValueError as exc:
            raise CatiaWorkspaceError(
                f"Refused to access path outside workspace/: {resolved}"
            ) from exc
        if self.source_dir.resolve() in (resolved, *resolved.parents):
            raise CatiaWorkspaceError(
                f"Refused to touch read-only source directory: {resolved}"
            )
        return resolved

    def _workspace_part_roots(self) -> list[tuple[str, Path]]:
        return [
            ("generated", self.generated_dir),
            ("imported", self.imported_dir),
            ("example", self.working_copy_dir),
        ]

    def resolve_part_path(self, part_name: str) -> Path:
        clean = part_name.strip()
        if not clean or Path(clean).name != clean or clean in {".", ".."}:
            raise CatiaWorkspaceError("请指定工作区内的零件或装配名称。")
        target_stem = Path(clean).stem.lower()
        for _group, root_dir in self._workspace_part_roots():
            if not root_dir.exists():
                continue
            if clean.lower().endswith(".catpart") or clean.lower().endswith(".catproduct"):
                candidate = root_dir / clean
            else:
                candidate = root_dir / f"{clean}.CATPart"
            if candidate.exists():
                return self.assert_workspace_path(candidate)
            for p in root_dir.iterdir():
                if p.stem.lower() == target_stem and p.suffix.lower() in (".catpart", ".catproduct"):
                    return self.assert_workspace_path(p)
        raise FileNotFoundError(f"Part not found in protected workspace directories: {part_name}")

    def _is_app_alive(self) -> bool:
        if self._caa is None:
            return False
        if hasattr(self, "connection") and self.connection.app is not self._caa.com_object:
            self._caa = None
            return False
        try:
            _ = self._caa.documents.count
            return True
        except Exception:
            self._caa = None
            return False

    def connect(self, ensure_visible: bool = True) -> dict[str, Any]:
        self.connection.connect(visible=ensure_visible)
        self._caa = Application(self.connection.app)
        if ensure_visible:
            self._caa.visible = True
        return {
            "ok": True,
            "connected": True,
            "engine": "pycatia",
            "caption": str(self._caa.caption),
            "docs_open": self._safe_doc_count(),
        }

    def _safe_doc_count(self) -> int:
        if self._caa is None:
            return 0
        try:
            return int(self._caa.documents.count)
        except Exception:
            return 0

    @property
    def caa(self) -> Application:
        if not self._is_app_alive():
            self.connect()
        assert self._caa is not None
        return self._caa

    def get_status(self) -> dict[str, Any]:
        try:
            self.connection.connect(launch=False)
            self._caa = Application(self.connection.app)
            return {
                "connected": True,
                "engine": "pycatia",
                "caption": str(getattr(self._caa, "caption", "CATIA V5")),
                "docs_open": int(self._caa.documents.count),
                "active_doc": self._safe_active_doc_name(),
                "active_doc_path": self._safe_active_doc_path(),
            }
        except Exception as exc:
            return {
                "connected": False,
                "engine": "pycatia",
                "caption": "",
                "docs_open": 0,
                "active_doc": None,
                "error": str(exc),
            }

    def _safe_active_doc_name(self) -> str | None:
        try:
            return str(self.caa.active_document.name)
        except Exception:
            return None

    def _safe_active_doc_path(self) -> str | None:
        try:
            return str(self.caa.active_document.full_name)
        except Exception:
            return None

    def _wrap_document(self, raw_doc: Any, file_path: Path) -> PartDocument | ProductDocument:
        com_obj = getattr(raw_doc, "com_object", raw_doc)
        if file_path.suffix.lower() == ".catproduct":
            return ProductDocument(com_obj)
        return PartDocument(com_obj)

    def find_open_document(self, file_path: Path) -> PartDocument | ProductDocument | None:
        docs = self.caa.documents
        target_full = str(file_path.resolve()).lower()
        for i in range(1, docs.count + 1):
            doc = docs.item(i)
            try:
                full = str(doc.full_name).lower()
                if full == target_full or (not file_path.exists() and str(doc.name).lower() == file_path.name.lower()):
                    return self._wrap_document(doc, file_path)
            except Exception:
                continue
        return None

    def open_document(
        self, part_or_product_name: str, activate: bool = True
    ) -> tuple[PartDocument | ProductDocument, Path, bool]:
        file_path = self.resolve_part_path(part_or_product_name)
        existing = self.find_open_document(file_path)
        already_open = existing is not None
        if existing is not None:
            doc = existing
        else:
            raw_doc = self.caa.documents.open(file_path)
            doc = self._wrap_document(raw_doc, file_path)
            if Path(str(doc.full_name)).resolve() != file_path.resolve():
                raise CatiaWorkspaceError("CATIA 返回了其他目录中的同名文档，已停止操作。")
        if activate:
            try:
                doc.activate()
            except Exception:
                pass
        return doc, file_path, already_open

    def close_document(self, part_or_product_name: str, save: bool = False) -> bool:
        file_path = self.resolve_part_path(part_or_product_name)
        doc = self.find_open_document(file_path)
        if doc is None:
            return False
        if save:
            doc.com_object.Save()
        doc.close()
        return True

    def list_part_files(self) -> list[Path]:
        seen: set[str] = set()
        results: list[Path] = []
        for _group, root_dir in self._workspace_part_roots():
            if not root_dir.exists():
                continue
            for p in sorted(root_dir.iterdir(), key=lambda x: x.name.lower()):
                if p.suffix.lower() == ".catpart" and p.stem.lower() not in seen:
                    seen.add(p.stem.lower())
                    results.append(p)
        return results

    def list_part_files_with_groups(self) -> list[dict[str, str]]:
        seen: set[str] = set()
        results: list[dict[str, str]] = []
        for group, root_dir in self._workspace_part_roots():
            if not root_dir.exists():
                continue
            for p in sorted(root_dir.iterdir(), key=lambda x: x.name.lower()):
                if p.suffix.lower() == ".catpart" and p.stem.lower() not in seen:
                    seen.add(p.stem.lower())
                    results.append({"part_name": p.stem, "file_name": p.name, "source_group": group})
        return results

    def get_part_features(self, doc: PartDocument) -> dict[str, Any]:
        part = doc.part
        bodies: list[dict[str, Any]] = []
        try:
            part_bodies = part.bodies
            for i in range(1, part_bodies.count + 1):
                body = part_bodies.item(i)
                shapes = []
                try:
                    b_shapes = body.shapes
                    for j in range(1, b_shapes.count + 1):
                        s = b_shapes.item(j)
                        shapes.append({"name": str(s.name), "type": _com_type_name(s.com_object)})
                except Exception:
                    pass
                bodies.append({"name": str(body.name), "shapes": shapes})
        except Exception:
            pass

        hybrid_bodies: list[dict[str, Any]] = []
        try:
            hbs = part.hybrid_bodies
            for i in range(1, hbs.count + 1):
                hb = hbs.item(i)
                hshapes = []
                try:
                    hs_coll = hb.hybrid_shapes
                    for j in range(1, hs_coll.count + 1):
                        hs = hs_coll.item(j)
                        hshapes.append({"name": str(hs.name), "type": _com_type_name(hs.com_object)})
                except Exception:
                    pass
                hybrid_bodies.append({"name": str(hb.name), "hybrid_shapes": hshapes})
        except Exception:
            pass

        return {"bodies": bodies, "hybrid_bodies": hybrid_bodies}

    def get_part_parameters(self, doc: PartDocument) -> list[dict[str, Any]]:
        part = doc.part
        params = part.parameters
        raw_params = params.com_object
        part_prefix = f"{part.name}\\"
        results: list[dict[str, Any]] = []
        for i in range(1, params.count + 1):
            # Wrap via PyCatia Parameter directly to avoid 2000+ per-item VBScript vba_type_name calls
            p = Parameter(raw_params.Item(i))
            try:
                full_name = str(p.name)
            except Exception:
                continue
            short_name = full_name[len(part_prefix):] if full_name.startswith(part_prefix) else full_name
            com_obj = p.com_object
            com_type = _com_type_name(com_obj)
            val_str = ""
            try:
                val_str = str(p.value_as_string())
            except Exception:
                pass
            raw_val: Any = None
            try:
                raw_val = com_obj.Value
            except Exception:
                raw_val = val_str

            unit = _infer_unit(val_str, com_type)
            has_relation = False
            try:
                rel = p.optional_relation
                has_relation = rel is not None and bool(getattr(rel, "com_object", None))
            except Exception:
                has_relation = False

            read_only = False
            try:
                read_only = bool(p.read_only)
            except Exception:
                pass

            is_numeric = isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool)
            results.append(
                {
                    "full_name": full_name,
                    "short_name": short_name,
                    "com_type": com_type,
                    "value": round(float(raw_val), 6) if isinstance(raw_val, float) else raw_val,
                    "value_str": val_str,
                    "unit": unit,
                    "is_numeric": is_numeric,
                    "has_relation": has_relation,
                    "read_only": read_only,
                }
            )
        return results

    def find_parameter(self, doc: PartDocument, param_name: str) -> Parameter:
        part = doc.part
        params = part.parameters
        raw_params = params.com_object
        for candidate in (param_name, f"{part.name}\\{param_name}"):
            try:
                return Parameter(raw_params.Item(candidate))
            except Exception:
                pass
        target_lower = param_name.lower()
        for i in range(1, params.count + 1):
            p = Parameter(raw_params.Item(i))
            name = str(p.name)
            if name.lower() == target_lower or name.lower().endswith("\\" + target_lower):
                return p
        raise KeyError(f"Parameter '{param_name}' not found in {doc.name}")

    def measure_part(self, doc: PartDocument) -> dict[str, Any]:
        part = doc.part
        volume_mm3 = 0.0
        mass_kg = 0.0
        area_mm2 = 0.0
        cog = None

        try:
            analyze = doc.product.analyze
            # CATIA Product.Analyze returns Volume in mm^3, WetArea in mm^2, Mass in kg
            volume_mm3 = float(analyze.volume)
            mass_kg = float(analyze.mass)
            area_mm2 = float(analyze.wet_area)
            cog = [round(float(c), 3) for c in analyze.get_gravity_center()]
        except Exception:
            pass

        if volume_mm3 <= 0.0:
            try:
                spa = doc.com_object.GetWorkbench("SPAWorkbench")
                ref = part.create_reference_from_object(part.main_body).com_object
                meas = _bound_measurable(spa.GetMeasurable(ref))
                volume_mm3 = float(meas.Volume) * 1e9
                area_mm2 = float(meas.Area) * 1e6
                cog_vals = read_measurable_array(doc.com_object.Application, meas, "GetCOG", 3)
                cog = [round(c, 3) for c in cog_vals]
            except Exception:
                pass

        if volume_mm3 <= 0 and doc.name.startswith("Wing_Loft_Skin"):
            sidecar = Path(doc.com_object.FullName).with_suffix(".gsd.json")
            if sidecar.exists() and json.loads(sidecar.read_text(encoding="utf8")).get("solidify") == "none":
                return dict(volume_cm3=0.0, mass_g=None, area_cm2=round(area_mm2/100,4),
                            cog_mm=cog, density_kg_m3=None, estimated_density=False,
                            bbox_mm=None, surface_only=True)
        volume_m3 = volume_mm3 * 1e-9
        volume_cm3 = volume_mm3 / 1000.0
        area_cm2 = area_mm2 / 100.0

        used_default_density = False
        if volume_m3 > 0 and (mass_kg <= 0 or abs((mass_kg / volume_m3) - 1000.0) < 5.0):
            mass_kg = volume_m3 * self.default_density_kg_m3
            used_default_density = True

        return {
            "volume_cm3": round(volume_cm3, 4),
            "mass_g": round(mass_kg * 1000.0, 3),
            "area_cm2": round(area_cm2, 4),
            "cog_mm": cog,
            "density_kg_m3": self.default_density_kg_m3 if used_default_density else (
                round(mass_kg / volume_m3, 1) if volume_m3 > 0 else self.default_density_kg_m3
            ),
            "estimated_density": used_default_density,
            "bbox_mm": None,
        }

    def capture_image(
        self,
        doc: PartDocument | ProductDocument,
        out_path: Path,
        width: int = 1280,
        height: int = 800,
    ) -> str:
        out_path = self.assert_workspace_path(out_path)
        _ensure_dir(out_path.parent)
        try:
            doc.activate()
        except Exception:
            pass
        win = self.caa.active_window
        viewer = win.active_viewer
        from backend.catia_mcp.visual_review import _capture

        # Reframe after resizing. A minimized or narrow CATIA child window
        # otherwise exports a strip with most of the model off-screen.
        old_state = win.com_object.WindowState
        try:
            win.com_object.WindowState = 0
            viewer.reframe()
            if doc.name.startswith("Wing_Loft_Skin") and isinstance(doc, PartDocument):
                old_layout = win.com_object.Layout
                try:
                    win.com_object.Layout = 1
                    from pycatia.in_interfaces.viewpoint_3d import ViewPoint3D
                    v = viewer.com_object
                    vp = ViewPoint3D(v.Viewpoint3D)
                    vp.put_sight_direction((-0.93,-0.36,-0.34))
                    vp.put_up_direction((0.,0.,1.))
                    v.Viewpoint3D = vp.com_object
                    v.Reframe()
                    v.ZoomIn()
                    v.ZoomIn()
                    _capture(v, out_path)
                finally:
                    win.com_object.Layout = old_layout
            else:
                _capture(viewer.com_object, out_path)
        finally:
            win.com_object.WindowState = old_state
        return str(out_path)

    def get_assembly_tree(self, product_name: str = "wing_iyi.CATProduct") -> dict[str, Any]:
        doc, _, already_open = self.open_document(product_name, activate=True)
        root_prod = doc.product

        def _walk(prod: Any) -> dict[str, Any]:
            children = []
            try:
                prods = prod.products
                for i in range(1, prods.count + 1):
                    children.append(_walk(prods.item(i)))
            except Exception:
                pass
            ref_path = ""
            try:
                ref_path = str(prod.reference_product.parent.full_name)
            except Exception:
                pass
            return {
                "instance_name": str(getattr(prod, "name", "")),
                "part_number": str(getattr(prod, "part_number", "")),
                "file_name": Path(ref_path).name if ref_path else "",
                "children": children,
            }

        tree = _walk(root_prod)
        if not already_open:
            try:
                doc.close()
            except Exception:
                pass
        return tree

    def _part_versions_dir(self, part_stem: str) -> Path:
        return _ensure_dir(self.versions_dir / part_stem)

    def list_versions(self, part_name: str | None = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        dirs = (
            [self._part_versions_dir(Path(part_name).stem)]
            if part_name
            else sorted([d for d in self.versions_dir.iterdir() if d.is_dir()])
        )
        for pdir in dirs:
            for meta_file in sorted(pdir.glob("v*.json")):
                try:
                    results.append(json.loads(meta_file.read_text(encoding="utf-8")))
                except Exception:
                    continue
        results.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return results

    def _next_version_id(self, part_stem: str) -> str:
        pdir = self._part_versions_dir(part_stem)
        existing = []
        for f in pdir.glob("v*.json"):
            stem = f.stem
            if stem.startswith("v") and stem[1:].isdigit():
                existing.append(int(stem[1:]))
        next_num = (max(existing) + 1) if existing else 0
        return f"v{next_num:03d}"

    def ensure_baseline_version(self, doc: PartDocument, file_path: Path) -> str:
        part_stem = file_path.stem
        pdir = self._part_versions_dir(part_stem)
        v0_meta = pdir / "v000.json"
        if v0_meta.exists():
            return "v000"
        v0_part = pdir / "v000.CATPart"
        v0_png = pdir / "v000.png"
        shutil.copy2(file_path, v0_part)
        try:
            self.capture_image(doc, v0_png)
        except Exception:
            pass
        meas = self.measure_part(doc)
        meta = {
            "version_id": "v000",
            "part_name": part_stem,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "reason": "Initial baseline before modification",
            "changes": {},
            "measure_before": meas,
            "measure_after": meas,
            "mass_delta_g": 0.0,
            "file_path": str(v0_part),
            "screenshot_path": str(v0_png) if v0_png.exists() else "",
        }
        v0_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return "v000"

    def set_parameters_atomic(
        self,
        part_name: str,
        updates: dict[str, float | int],
        reason: str = "",
    ) -> dict[str, Any]:
        doc_raw, file_path, _ = self.open_document(part_name, activate=True)
        assert isinstance(doc_raw, PartDocument)
        doc = doc_raw
        part_stem = file_path.stem
        self.ensure_baseline_version(doc, file_path)

        before_meas = self.measure_part(doc)
        before_png_path = self.previews_dir / f"{part_stem}_latest_before.png"
        try:
            self.capture_image(doc, before_png_path)
        except Exception:
            pass

        originals: dict[str, Any] = {}
        param_objs: dict[str, Any] = {}
        for pname in updates:
            pobj = self.find_parameter(doc, pname)
            param_objs[pname] = pobj
            originals[pname] = pobj.com_object.Value

        try:
            for pname, new_val in updates.items():
                pobj = param_objs[pname]
                if isinstance(originals[pname], int) and not isinstance(originals[pname], bool):
                    pobj.com_object.Value = int(round(float(new_val)))
                else:
                    pobj.com_object.Value = float(new_val)
            doc.part.update()
        except Exception as exc:
            for pname, old_val in originals.items():
                try:
                    param_objs[pname].com_object.Value = old_val
                except Exception:
                    pass
            try:
                doc.part.update()
            except Exception:
                pass
            return {
                "ok": False,
                "part_name": part_stem,
                "rolled_back": True,
                "error": f"CATIA Update failed and rolled back automatically: {exc}",
                "before": originals,
            }

        after_vals: dict[str, Any] = {}
        for pname, pobj in param_objs.items():
            val = pobj.com_object.Value
            after_vals[pname] = round(float(val), 6) if isinstance(val, float) else val

        after_meas = self.measure_part(doc)
        doc.com_object.Save()

        version_id = self._next_version_id(part_stem)
        pdir = self._part_versions_dir(part_stem)
        ver_part = pdir / f"{version_id}.CATPart"
        ver_png = pdir / f"{version_id}.png"
        shutil.copy2(file_path, ver_part)
        try:
            self.capture_image(doc, ver_png)
        except Exception:
            pass

        changes = {
            k: {
                "before": round(float(originals[k]), 6) if isinstance(originals[k], float) else originals[k],
                "after": after_vals[k],
            }
            for k in updates
        }
        mass_delta_g = round(after_meas["mass_g"] - before_meas["mass_g"], 3)
        volume_delta_cm3 = round(after_meas["volume_cm3"] - before_meas["volume_cm3"], 4)

        meta = {
            "version_id": version_id,
            "part_name": part_stem,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "reason": reason,
            "changes": changes,
            "measure_before": before_meas,
            "measure_after": after_meas,
            "mass_delta_g": mass_delta_g,
            "volume_delta_cm3": volume_delta_cm3,
            "file_path": str(ver_part),
            "screenshot_path": str(ver_png) if ver_png.exists() else "",
            "before_screenshot_path": str(before_png_path) if before_png_path.exists() else "",
        }
        (pdir / f"{version_id}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if ver_png.exists():
            shutil.copy2(ver_png, self.previews_dir / f"{part_stem}.png")

        return {
            "ok": True,
            "part_name": part_stem,
            "version_id": version_id,
            "changes": changes,
            "measure_before": before_meas,
            "measure_after": after_meas,
            "mass_delta_g": mass_delta_g,
            "volume_delta_cm3": volume_delta_cm3,
            "screenshot_path": str(ver_png) if ver_png.exists() else "",
            "before_screenshot_path": str(before_png_path) if before_png_path.exists() else "",
        }

    def rollback_version(self, part_name: str, version_id: str | None = None) -> dict[str, Any]:
        file_path = self.resolve_part_path(part_name)
        part_stem = file_path.stem
        versions = self.list_versions(part_stem)
        if not versions:
            raise FileNotFoundError(f"No saved versions found for {part_stem}")

        if version_id is None:
            target_meta = versions[1] if len(versions) >= 2 else versions[0]
        else:
            matches = [v for v in versions if v["version_id"] == version_id]
            if not matches:
                raise FileNotFoundError(f"Version {version_id} not found for {part_stem}")
            target_meta = matches[0]

        src_part = Path(target_meta["file_path"])
        if not src_part.exists():
            raise FileNotFoundError(f"Backup CATPart missing: {src_part}")

        was_open = self.find_open_document(file_path) is not None
        if was_open:
            self.close_document(part_stem, save=False)

        shutil.copy2(src_part, file_path)
        doc_raw, _, _ = self.open_document(part_stem, activate=True)
        assert isinstance(doc_raw, PartDocument)
        meas = self.measure_part(doc_raw)
        preview_png = self.previews_dir / f"{part_stem}.png"
        try:
            self.capture_image(doc_raw, preview_png)
        except Exception:
            pass

        return {
            "ok": True,
            "part_name": part_stem,
            "rolled_back_to": target_meta["version_id"],
            "measure_after": meas,
            "screenshot_path": str(preview_png) if preview_png.exists() else "",
        }

    def register_part_in_catalog(
        self,
        doc: PartDocument,
        file_path: Path,
        source_group: str,
        display_name: str,
        category: str,
        description: str,
        param_map_entries: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        file_path = self.assert_workspace_path(file_path)
        part_stem = file_path.stem
        features = self.get_part_features(doc)
        params = self.get_part_parameters(doc)
        meas = self.measure_part(doc)
        png_path = self.previews_dir / f"{part_stem}.png"
        visual = {}
        try:
            if source_group == "generated" and file_path.with_suffix(".build.json").exists():
                from backend.catia_mcp.visual_review import capture_solid_views
                visual = capture_solid_views(self.caa, doc, png_path)
            else:
                self.capture_image(doc, png_path)
        except Exception as exc:
            visual = {"message": f"视图核对不可用（{type(exc).__name__}），请在 CATIA 中检查。"}
            if not png_path.exists():
                try:
                    self.capture_image(doc, png_path)
                except Exception:
                    visual["message"] = "预览导出失败，请在 CATIA 中检查外形。"

        numeric_params = [p for p in params if p["is_numeric"] and not p["read_only"]]
        entry = {
            "part_name": part_stem,
            "file_name": file_path.name,
            "file_path": str(file_path),
            "source_group": source_group,
            "preview_url": f"/workspace/previews/{part_stem}.png" if png_path.exists() else "",
            "visual_review": visual,
            "features": features,
            "measure": meas,
            "parameter_count": len(params),
            "numeric_parameter_count": len(numeric_params),
            "parameters": params,
        }

        _ensure_dir(self.catalog_path.parent)
        if self.catalog_path.exists():
            catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        else:
            catalog = {"parts": {}, "assembly_tree": {}}
        catalog.setdefault("parts", {})[part_stem] = entry
        catalog["part_count"] = len(catalog["parts"])
        self.catalog_path.write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Build auto param_map if caller didn't supply explicit curated entries
        if param_map_entries is None:
            param_map_entries = _auto_build_param_map(params)

        pmap_doc = {
            "part_name": part_stem,
            "display_name": display_name or part_stem,
            "category": category or source_group,
            "source_group": source_group,
            "description": description or "",
            "parameters": param_map_entries,
        }
        (self.param_map_dir / f"{part_stem}.yaml").write_text(
            yaml.safe_dump(pmap_doc, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )

        self.ensure_baseline_version(doc, file_path)
        return {
            "part_name": part_stem,
            "file_path": str(file_path),
            "source_group": source_group,
            "measure": meas,
            "screenshot_path": str(png_path) if png_path.exists() else "",
            "visual_review": visual,
            "parameter_count": len(params),
            "editable_count": len([p for p in param_map_entries if p.get("editable")]),
        }

    def import_external_part(self, source_file: str) -> dict[str, Any]:
        src = Path(source_file).expanduser().resolve()
        if not src.exists() or src.suffix.lower() != ".catpart":
            raise FileNotFoundError(f"Invalid .CATPart file: {source_file}")
        dest = self.assert_workspace_path(self.imported_dir / src.name)
        shutil.copy2(src, dest)

        doc_raw, file_path, was_open = self.open_document(dest.name, activate=True)
        assert isinstance(doc_raw, PartDocument)
        try:
            reg = self.register_part_in_catalog(
                doc=doc_raw,
                file_path=file_path,
                source_group="imported",
                display_name=file_path.stem,
                category="外部导入",
                description=f"从外部路径导入的零件副本：{src.name}",
                param_map_entries=None,
            )
            reg["ok"] = True
            return reg
        finally:
            if not was_open:
                try:
                    doc_raw.close()
                except Exception:
                    pass


def _auto_build_param_map(params: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for p in params:
        if not p.get("is_numeric") or p.get("read_only") or p.get("has_relation"):
            continue
        sn = p["short_name"]
        if any(skip in sn for skip in ("活动", "Activity", "厚薄 2", "第二限制\\深度", "第二限制\\长度")):
            continue
        if any(
            k in sn
            for k in (
                "第一限制\\长度",
                "第一限制\\深度",
                "内部厚度",
                "顶部偏移",
                "TopOffset",
                "半径",
                "长度",
                "直径",
                "目录数字 1",
                "Offset",
            )
        ):
            val = float(p["value"]) if isinstance(p["value"], (int, float)) else 0.0
            if val <= 0:
                continue
            is_int = isinstance(p["value"], int) and p.get("unit") == "-"
            leaf = "_".join(sn.split("\\")[-2:]) if "\\" in sn else sn
            entries.append(
                {
                    "semantic_name": f"Param_{len(entries) + 1}",
                    "display_name": leaf,
                    "catia_name": sn,
                    "value_type": "int" if is_int else "float",
                    "unit": p.get("unit", "mm"),
                    "default_value": p["value"],
                    "min_val": max(1, int(round(val * 0.5))) if is_int else round(max(1.0, val * 0.5), 2),
                    "max_val": int(round(val * 1.5)) + 2 if is_int else round(val * 1.5, 2),
                    "editable": len(entries) < 6,
                    "aliases": [leaf],
                }
            )
        if len(entries) >= 10:
            break
    return entries


def _com_type_name(com_obj: Any) -> str:
    try:
        return str(com_obj._oleobj_.GetTypeInfo().GetDocumentation(-1)[0])
    except Exception:
        return type(com_obj).__name__


def _infer_unit(val_str: str, com_type: str) -> str:
    s = val_str.strip()
    for suffix in ("mm", "deg", "rad", "cm", "m", "kg", "g", "in"):
        if s.endswith(suffix):
            return suffix
    if "Angle" in com_type:
        return "deg"
    if "Length" in com_type:
        return "mm"
    if "Int" in com_type:
        return "-"
    return "-"
