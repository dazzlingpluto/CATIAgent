from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ValueWithSource(BaseModel):
    v: float | int
    unit: str = "mm"
    source: str = Field(..., min_length=1, description="Provenance of the value, e.g. user, rule:RIB-T-01")


class OperationItem(BaseModel):
    op: Literal["set_parameter", "rollback"]
    name: str
    value: ValueWithSource | None = None
    user_explicit: bool = False


class PlanJSON(BaseModel):
    intent: Literal["query", "modify", "rollback", "create_solid", "create_surface", "chat"]
    part: str = ""
    operations: list[OperationItem] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=lambda: ["rebuild_ok", "mass_delta"])
    rationale: str = ""


class ProfileSpec(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    kind: Literal[
        "circle",
        "ring",
        "rectangle",
        "centered_rectangle",
        "slot",
        "polygon",
        "polyline",
        "circular_holes",
        "linear_holes",
    ]
    diameter: float | None = None
    outer_diameter: float | None = None
    inner_diameter: float | None = None
    width: float | None = None
    height: float | None = None
    center_x: float = 0.0
    center_y: float = 0.0
    points: list[list[float]] = Field(default_factory=list)
    bolt_circle_diameter: float | None = None
    hole_diameter: float | None = None
    hole_count: int | None = None
    start_angle_deg: float = 0.0
    spacing: float | None = None
    sides: int = 6
    param_bindings: dict[str, str] = Field(default_factory=dict)


SKETCH_OPS = frozenset({"pad", "pocket", "shaft", "groove", "rib", "hole"})
REVOLVE_OPS = frozenset({"shaft", "groove"})
CUT_OPS = frozenset({"pocket", "hole", "groove"})
DETAIL_OPS = frozenset({"fillet", "chamfer", "shell", "rect_pattern", "circ_pattern", "mirror"})


class SolidStep(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    op: Literal[
        "pad", "pocket", "shaft", "groove", "rib", "hole",
        "fillet", "chamfer", "shell", "rect_pattern", "circ_pattern", "mirror",
    ]
    name: str = "Feature"
    plane: Literal["xy", "yz", "zx"] = "xy"
    plane_offset: float = 0.0
    plane_offset_param: str = ""
    profile: ProfileSpec | None = None
    face_index: int | None = Field(default=None, ge=1)
    direction: Literal["auto", "positive", "negative"] = "auto"
    user_explicit: bool = False
    height_or_depth: float = 10.0
    through_all: bool = False
    angle_deg: float = 360.0
    revolve_axis: Literal["x", "y"] = "y"
    param_name: str = ""
    edge_indices: list[int] = Field(default_factory=list)
    edge_selector: Literal["all", "top", "bottom", "vertical"] = "all"
    radius: float = 2.0
    distance: float = 1.0
    thickness: float = 2.0
    seed: str = ""
    count: int = 2
    count_y: int = 1
    spacing: float = 20.0
    spacing_y: float = 20.0
    axis: Literal["x", "y", "z"] = "z"

    @model_validator(mode="after")
    def check_inputs(self) -> "SolidStep":
        if self.op in SKETCH_OPS and self.profile is None:
            raise ValueError(f"{self.op} 缺少草图 profile")
        if self.op in DETAIL_OPS and self.profile is not None:
            raise ValueError(f"{self.op} 应引用已有实体特征，无需 profile")
        if self.face_index is not None and self.plane_offset != 0:
            raise ValueError("已有平面支撑不能同时设置 plane_offset")
        if self.through_all and self.op not in ("pocket", "hole"):
            raise ValueError("只有 pocket 和 hole 支持 through_all，旋转切槽请指定 angle_deg")
        return self


class UserParamSpec(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    name: str
    display_name: str
    value: float | int
    unit: str = "mm"
    min_val: float
    max_val: float
    aliases: list[str] = Field(default_factory=list)


class SolidPartSpec(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    part_name: str = "custom_part"
    display_name: str = "自定义实体零件"
    category: str = "AI生成实体"
    description: str = ""
    parameters: list[UserParamSpec] = Field(default_factory=list)
    steps: list[SolidStep] = Field(default_factory=list)
    rationale: str = ""

    @model_validator(mode="after")
    def migrate_legacy_diameters(self) -> "SolidPartSpec":
        # v1 sometimes put the bore or pitch diameter into the *depth* slot.
        # Move only unambiguous matches. Never feed these values to FirstLimit.
        params = {p.name: p.value for p in self.parameters}
        for s in self.steps:
            p = s.profile
            if not p or not s.param_name or "diameter" not in s.param_name.lower():
                continue
            value = params.get(s.param_name)
            if value is None:
                continue
            candidates = [key for key in ("diameter", "outer_diameter", "inner_diameter",
                                          "hole_diameter", "bolt_circle_diameter")
                          if getattr(p, key) == value]
            if len(candidates) == 1:
                key = candidates[0]
                if key != "bolt_circle_diameter":
                    p.param_bindings.setdefault(key, s.param_name)
                s.param_name = ""
        return self


class ComponentSpec(SolidPartSpec):
    color_rgb: tuple[int, int, int] | None = None
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def as_part(self) -> "SolidBuildSpec":
        return SolidBuildSpec.model_validate(self.model_dump(exclude={"translation", "rotation_deg", "color_rgb"}))


class SolidBuildSpec(SolidPartSpec):
    design_brief: dict[str, Any] = Field(default_factory=dict)
    case_sources: list[str] = Field(default_factory=list)
    components: list[ComponentSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_assembly(self) -> "SolidBuildSpec":
        if self.components:
            if self.steps or self.parameters:
                raise ValueError("装配时请将 steps 和 parameters 放入对应的 components 下")
            if len(self.components) < 2:
                raise ValueError("装配至少需要两个零件")
            names = [c.part_name.casefold() for c in self.components]
            if len(set(names)) != len(names):
                raise ValueError("各组件的 part_name 需要唯一")
        return self


class SurfaceSectionSpec(BaseModel):
    name: str = "Section"
    kind: Literal["naca4", "circle", "ellipse", "points"] = "naca4"
    naca_code: str = "2412"
    chord: float = 300.0
    radius: float = 50.0
    rx: float = 60.0
    ry: float = 40.0
    x_offset: float = 0.0
    y_offset: float = 0.0
    z_offset: float = 0.0
    twist_deg: float = 0.0
    num_points: int = 21
    points: list[list[float]] = Field(default_factory=list)
    closed: bool = True


class SurfaceBuildSpec(BaseModel):
    part_name: str = "custom_surface"
    display_name: str = "自定义创成式曲面零件"
    category: str = "AI生成曲面"
    description: str = ""
    surface_op: Literal["loft", "extrude", "revolve"] = "loft"
    sections: list[SurfaceSectionSpec] = Field(default_factory=list)
    extrude_direction: list[float] = Field(default_factory=lambda: [0.0, 0.0, 1.0])
    extrude_length: float = 200.0
    revolve_angle_deg: float = 360.0
    solidify: Literal["thick_surface", "close_surface", "none"] = "thick_surface"
    thickness: float = 2.0
    join_tolerance: float = 0.05
    rationale: str = ""


class ReviewIssue(BaseModel):
    rule_id: str
    parameter: str
    current: Any
    allowed: str
    message: str
    suggestion: Any = None
    user_explicit: bool = False


class ReviewResult(BaseModel):
    passed: bool
    passed_count: int
    total_count: int
    issues: list[ReviewIssue] = Field(default_factory=list)
