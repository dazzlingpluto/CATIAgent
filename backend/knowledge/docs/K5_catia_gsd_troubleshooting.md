# K5 CATIA / PyCatia 实体与创成式曲面（GSD）故障排查手册

## K5-01 创成式曲面（GSD）五层对象链与三层容差规范
CATIA GSD 曲面建模必须严格遵循“**五层对象链**”：
1. **空间点层**：`AddNewPointCoord` 生成有序截面控制点（NACA 4 位翼型等截面建议每段 ≥ 21 点，最少不少于 7 点）；
2. **空间曲线层**：`AddNewSpline` 构造光顺样条，各截面点序与 `closed` 闭合标志必须一致，防止放样扭曲；
3. **基础曲面层**：`AddNewLoft`（多截面放样，至少 2 个展向间距 ≥ 5.0 mm 的截面）、`AddNewExtrude` 或 `AddNewRevol`；
4. **曲面操作层**：`AddNewAssemble` 接合缝合，推荐缝合容差 `join_tolerance` 控制在 **[0.005, 0.2] mm**（默认 0.05 mm），确保未接合边数为 0；
5. **实体化层**：`AddNewThickSurface`（曲面加厚，安全区间 **[1.0, 30.0] mm**）或 `AddNewCloseSurface`（封闭实体）。

## K5-02 ThickSurface 加厚失败根因表与自动修正策略
当 CATIA GSD `AddNewThickSurface` 报几何异常、自交（self-intersection）或局部偏置失败时，按以下根因表诊断：
1. **根因 A — 加厚厚度超过局部最小曲率半径（最常见）**：翼型前缘鼻尖或后缘锐角处曲率半径较小，若加厚厚度过大（例如 NACA 2412 翼型弦长 300mm 时加厚 ≥ 5~8mm），内偏置面会发生自交。**修正对策**：减小 `thickness` 至 `1.0~2.0 mm`，或改用 `CloseSurface` 封闭成实心体，或增大截面弦长。
2. **根因 B — 放样截面扭转或参数化方向反向**：各截面起点/方向不一致导致曲面自扭。**修正对策**：统一各截面 `num_points` 与 `closed=True`，保持同一顺/逆时针采样方向。
3. **根因 C — 缝合容差过大或过小**：间隙大于 `join_tolerance` 导致开放边无法加厚。**修正对策**：将 `join_tolerance` 调整为 `0.05 mm` 并检查截面间距。

## K5-03 既有 Loft 衍生零件的参数白名单安全边界
动力翼段原始 `.CATPart`（如 `aileron_rib`、`gear_rib`）包含多截面 `Loft`、`Split`、`EdgeFillet` 与 `RectPattern` 的拓扑父子依赖。
- **禁止直接修改非白名单底层特征尺寸**（例如未经确认的 Boss_Height 或主基准平面），否则极易引起下游裁剪或倒圆角特征拓扑丢失（Update 报错）。
- 所有修改必须经 `RuleChecker` 白名单与区间校验，并在 MCP Server 执行 `set_parameters` 后立即 `Update` 并回读核对；一旦重建异常，立即触发自动回滚至修改前版本。
