# K4 动力翼段装配结构布局与零件角色总览

## K4-01 动力翼段装配体（wing_iyi）层级与耦合关系
动力翼段装配体 `wing_iyi.CATProduct` 包含主翼气动外形基准与 20+ 核心结构及系统件：
- **气动外形基准**：`wing_loft_taper`（多截面 Loft + Pattern + Fillet），是蒙皮、前后缘与翼肋裁剪的共同上游基准。
- **四大翼肋（调参与优化核心）**：
  - `aileron_rib`（副翼翼肋）：与 `aileron_skin`、`beams_aileron`、`aileron_pin` 相邻；
  - `gear_rib`（起落架舱翼肋）：与 `rib_beams`、`gear_door`、`oleo_hinge`、`tank_skin` 相邻；
  - `bomb_rib`（弹舱翼肋）：与 `bomb`、`rib_beams`、`tank_skin` 相邻；
  - `hydra_rib`（液压舱翼肋）：与 `hydra_hinge`、`hydra_strut`、`rib_beams` 相邻。
- **翼梁与蒙皮**：`rib_beams`、`beams_aileron` 承担弯矩与剪力；`aileron_skin`、`tank_skin`、`LE`、`TE` 构成封闭气动扭矩盒。
- **起落架与外挂机构**：`oleo_strut`、`oleo_hinge`、`wheel`、`gear_door`、`gear_pin`、`hydra_strut`、`hydra_hinge`、`bomb`、`gun`、`gun_fastener`。
修改任一零件后，应沿知识图谱中的 `ADJACENT_TO` 相邻边对关联件进行间隙或干涉校核。
