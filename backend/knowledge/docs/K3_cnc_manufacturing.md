# K3 数控加工与可制造性工艺约束（DFM）

## K3-01 翼肋与腔体数控铣削最小刀具圆角半径（经验值）
<!-- constraint: param=Fillet_Radius, min=1.0, max=8.0, unit=mm, rule=RIB-FILLET-01 -->
翼肋减轻孔边缘、加强筋根部及腔体侧壁转角圆角半径 `Fillet_Radius` 须保持在 **[1.0, 8.0] mm** 之间。
- 小于 1.0 mm 需要使用 Φ2 mm 以下微径立铣刀，刀具刚度极差、易折断且深腔不可达；
- 大于 8.0 mm 会过度侵占筋条与蒙皮贴合面。
- 行业推荐：腔槽内角圆角 $R \ge 1.1 \times R_{tool}$ 以避免刀具在拐角处全包角切削引起颤振。

## K3-02 法兰盘与多孔零件螺栓孔边距工艺规范（经验值）
对于新建法兰盘（`ring` + `circular_holes`）或连接耳片，螺栓孔分布与壁厚须满足：
1. 螺栓孔外边缘到零件外圆周的安全壁厚余量 **≥ 2.0 mm**（即 `bolt_circle_diameter + hole_diameter < outer_diameter - 2.0`）；
2. 螺栓孔内边缘到中心通孔的安全壁厚余量 **≥ 2.0 mm**（即 `bolt_circle_diameter - hole_diameter > inner_diameter + 2.0`）；
3. 环壁总宽度 `(outer_diameter - inner_diameter) / 2 ≥ 1.5 mm`；
4. 法兰基体厚度不得低于 **1.5 mm**。

## K3-03 深槽与通孔深径比工艺约束（经验值）
机械加工通孔与盲槽建议控制深径比 $L / D \le 5.0$（标准麻花钻/立铣刀可达性要求）；深孔（$L/D > 5$）需要加注内冷深孔钻工艺说明并留出充分退刀空间。两端倒角建议取 **0.5~2.0 mm × 45°**（装配销钉常用 1 mm 倒角以便导入铰链孔）。
