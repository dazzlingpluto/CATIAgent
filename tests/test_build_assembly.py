"""Assembly integration with real PyCatia wrappers and an isolated COM test double."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pycatia.in_interfaces.position import Position

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.catia_mcp.catia_core import CatiaManager
from backend.catia_mcp.tools import build_assembly as builder
from backend.engineering.schemas import ComponentSpec


def test_position_rotation_order_and_translation():
    item = ComponentSpec(rotation_deg=(90, 90, 0), translation=(7, 8, 9))
    # Rx then Ry takes +X to -Z, +Y to +X and +Z to -Y.
    assert builder._position(item) == pytest.approx((0, 0, -1, 1, 0, 0, 0, -1, 0, 7, 8, 9))
    item.rotation_deg = (0, 0, 90)
    assert builder._position(item) == pytest.approx((0, 1, 0, -1, 0, 0, 0, 0, 1, 7, 8, 9))


@pytest.fixture
def scene(tmp_path, monkeypatch):
    mgr = CatiaManager.__new__(CatiaManager)
    for field in ("generated", "working_copy", "imported", "previews", "versions", "param_map"):
        path = tmp_path / field
        path.mkdir()
        setattr(mgr, f"{field}_dir", path)
    mgr.catalog_path = tmp_path / "catalog.json"
    mgr.catalog_path.write_text('{"parts": {}, "assembly_tree": {"part_number": "original"}}')
    mgr.assert_workspace_path = lambda path: path
    mgr.find_open_document = Mock(return_value=None)
    mgr.get_part_parameters = Mock(return_value=[])
    mgr.get_part_features = Mock(return_value={})
    mgr.measure_part = Mock(return_value={"volume_cm3": 2.5, "mass_g": 7, "estimated_density": True})
    mgr.capture_image = lambda doc, path: path.write_bytes(b"test preview")
    mgr._caa = Mock()
    mgr._caa.documents.count = 0
    docs = []
    instances = []

    def add_document(kind):
        doc = Mock()
        docs.append(doc)
        doc.SaveAs.side_effect = lambda path: Path(path).write_bytes(b"saved")
        if kind == "Product":
            children = doc.Product.Products

            def add_component(part):
                instance = Mock(ReferenceProduct=part.Product)
                instances.append(instance)
                children.Count = len(instances)
                return instance

            children.AddExternalComponent.side_effect = add_component
            children.Item.side_effect = lambda i: instances[i - 1]
        return SimpleNamespace(com_object=doc)

    mgr._caa.documents.add.side_effect = add_document
    monkeypatch.setattr(Position, "get_components", lambda p: p.com_object.SetComponents.call_args.args[0])
    geometry = {"features_created": [{"name": "base"}], "param_map": [], "unbound_parameters": []}
    monkeypatch.setattr(builder, "build_solid_geometry", Mock(return_value=geometry))
    base = {"op": "pad", "name": "base", "profile": {"kind": "circle", "diameter": 20}}
    spec = {
        "part_name": "pair",
        "components": [
            {"part_name": "ring", "steps": [base]},
            {"part_name": "cap", "steps": [base], "translation": [0, 0, 10], "rotation_deg": [0, 0, 90]},
        ],
    }
    return mgr, spec, docs


def test_create_assembly_without_overwriting_existing_files(scene):
    mgr, spec, docs = scene
    (mgr.generated_dir / "ring.CATPart").write_bytes(b"original part")
    (mgr.generated_dir / "pair.CATProduct").write_bytes(b"original product")
    (mgr.previews_dir / "cap.png").write_bytes(b"original preview")
    result = builder.build_assembly(mgr, spec)
    assert result["ok"], result.get("error")
    assert result["component_count"] == 2
    assert result["measure"] == {"volume_cm3": 5.0, "mass_g": 14, "estimated_density": True}
    assert result["components"][1]["translation"] == [0, 0, 10]
    assert result["components"][0]["features_created"] == [{"name": "base"}]
    assert result["part_name"] == "pair_2"
    metadata = json.loads(Path(result["file_path"]).with_suffix(".build.json").read_text(encoding="utf-8"))
    assert [x["part_name"] for x in metadata["components"]] == ["ring_2", "cap_2"]
    catalog = json.loads(mgr.catalog_path.read_text(encoding="utf-8"))
    assert set(catalog["parts"]) == {"ring_2", "cap_2"}
    assert "pair_2" in catalog["assemblies"]
    assert catalog["assembly_tree"] == {"part_number": "original"}
    assert (mgr.generated_dir / "ring.CATPart").read_bytes() == b"original part"
    assert (mgr.generated_dir / "pair.CATProduct").read_bytes() == b"original product"
    assert (mgr.previews_dir / "cap.png").read_bytes() == b"original preview"
    assert all(not doc.Close.called for doc in docs)


def test_position_mismatch_prevents_registration_and_preserves_open_documents(scene, monkeypatch):
    mgr, spec, docs = scene
    old = Mock()
    mgr.find_open_document.side_effect = lambda path: old if path.stem == "cap" else None
    monkeypatch.setattr(Position, "get_components", lambda p: (0.0,) * 12)
    result = builder.build_assembly(mgr, spec)
    assert not result["ok"] and "定位校验失败" in result["error"]
    old.close.assert_not_called()
    assert len(docs) == 3 and all(doc.Close.called for doc in docs)
    assert not list(mgr.generated_dir.iterdir())
    assert not json.loads(mgr.catalog_path.read_text())["parts"]


def test_failed_product_save_never_registers_parts(scene, monkeypatch):
    mgr, spec, docs = scene
    save = builder._save

    def fail_save(doc, path, spec, files):
        if path.suffix == ".CATProduct":
            raise OSError("product save failed")
        save(doc, path, spec, files)

    monkeypatch.setattr(builder, "_save", fail_save)
    result = builder.build_assembly(mgr, spec)
    assert not result["ok"] and not result["retryable"] and "product save failed" in result["error"]
    assert not list(mgr.generated_dir.iterdir())
    assert not list(mgr.versions_dir.iterdir())
    assert not list(mgr.param_map_dir.iterdir())
    assert all(doc.Close.called for doc in docs)


def test_invalid_component_rejected_before_opening_catia(scene):
    mgr, spec, docs = scene
    spec["components"][1]["steps"] = []
    result = builder.build_assembly(mgr, spec)
    assert not result["ok"] and "cap" in result["error"]
    assert not docs


def test_failed_second_component_allows_replanning_before_any_persistence(scene):
    mgr, spec, docs = scene
    builder.build_solid_geometry.side_effect = [
        builder.build_solid_geometry.return_value, ValueError("invalid edge"),
    ]
    result = builder.build_assembly(mgr, spec)
    assert not result["ok"] and result["retryable"]
    assert "cap" in result["error"] and "invalid edge" in result["error"]
    assert len(docs) == 2 and all(doc.Close.called for doc in docs)
    assert not list(mgr.generated_dir.iterdir())


def test_catalog_published_only_after_all_parts_registered(scene):
    mgr, spec, docs = scene
    original = mgr.catalog_path.read_bytes()
    mgr.get_part_features.side_effect = [{}, OSError("registration error")]
    result = builder.build_assembly(mgr, spec)
    assert not result["ok"] and not result["retryable"]
    assert "registration error" in result["error"]
    assert Path(result["file_path"]).exists()
    assert mgr.catalog_path.read_bytes() == original
    assert not result["components"]
