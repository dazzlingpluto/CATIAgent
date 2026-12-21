from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from backend.config import load_settings, resolve_path
from backend.engineering.rule_checker import RuleChecker


class ModelsTab(QWidget):
    param_map_saved = Signal()
    import_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.checker = RuleChecker()
        self.catalog: dict[str, Any] = {}
        self.current_part: str = ""
        self.current_assembly: str = ""
        self.current_pmap: dict[str, Any] = {}
        self._build_ui()
        self.reload_catalog()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        split = QSplitter(Qt.Orientation.Horizontal)

        # Left list of workspace parts
        left_w = QWidget()
        left_lay = QVBoxLayout(left_w)
        left_lay.setContentsMargins(0, 0, 0, 0)
        self.parts_header = QLabel("🧩 工作区零件库 (0)")
        self.parts_header.setStyleSheet("font-weight:700;padding:4px;")
        self.btn_import_side = QPushButton("📂 导入外部 CATPart")
        self.btn_import_side.setObjectName("PrimaryBtn")
        self.btn_import_side.clicked.connect(self.import_requested.emit)
        self.parts_list = QListWidget()
        self.parts_list.currentItemChanged.connect(self._on_part_selected)
        left_lay.addWidget(self.parts_header)
        left_lay.addWidget(self.btn_import_side)
        left_lay.addWidget(self.parts_list, 1)
        split.addWidget(left_w)

        # Right details & editable whitelist
        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.setContentsMargins(8, 0, 0, 0)

        top_info = QHBoxLayout()
        self.part_preview = QLabel("无预览")
        self.part_preview.setFixedSize(220, 140)
        self.part_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.part_preview.setStyleSheet("background:#090e1a;border:1px solid #253659;border-radius:6px;")
        self.part_meta_lbl = QLabel("请从左侧选择一个零件")
        self.part_meta_lbl.setWordWrap(True)
        self.part_meta_lbl.setStyleSheet("line-height:1.6;")
        top_info.addWidget(self.part_preview)
        top_info.addWidget(self.part_meta_lbl, 1)
        right_lay.addLayout(top_info)

        toolbar = QHBoxLayout()
        self.table_title = QLabel("<b>白名单参数映射表</b>")
        toolbar.addWidget(self.table_title)
        toolbar.addStretch(1)
        self.btn_open_folder = QPushButton("打开装配文件夹")
        self.btn_open_folder.clicked.connect(self._open_assembly_folder)
        self.btn_open_folder.hide()
        toolbar.addWidget(self.btn_open_folder)
        self.chk_show_raw = QCheckBox("显示全部扫描数值参数")
        self.chk_show_raw.toggled.connect(self._toggle_raw_table)
        self.btn_save = QPushButton("💾 保存白名单配置")
        self.btn_save.setObjectName("PrimaryBtn")
        self.btn_save.clicked.connect(self._save_current_map)
        toolbar.addWidget(self.chk_show_raw)
        toolbar.addWidget(self.btn_save)
        right_lay.addLayout(toolbar)

        self.wl_table = QTableWidget(0, 8)
        self.wl_table.setHorizontalHeaderLabels(
            ["开放", "中文名", "语义键名", "CATIA 参数路径", "默认值", "下限", "上限", "单位"]
        )
        self.wl_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.wl_table.verticalHeader().setVisible(False)
        right_lay.addWidget(self.wl_table, 2)

        self.raw_table = QTableWidget(0, 5)
        self.raw_table.setHorizontalHeaderLabels(["CATIA 短路径", "当前值", "单位", "公式关联", "操作"])
        self.raw_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.raw_table.verticalHeader().setVisible(False)
        self.raw_table.setVisible(False)
        right_lay.addWidget(self.raw_table, 1)

        self.component_table = QTableWidget(0, 4)
        self.component_table.setHorizontalHeaderLabels(["组件", "平移 XYZ (mm)", "旋转 XYZ (°)", "体积 (cm³)"])
        self.component_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.component_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.component_table.verticalHeader().setVisible(False)
        self.component_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.component_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.component_table.cellDoubleClicked.connect(self._select_component)
        self.component_table.hide()
        right_lay.addWidget(self.component_table, 2)

        split.addWidget(right_w)
        split.setSizes([260, 820])
        root.addWidget(split)

    def reload_catalog(self) -> None:
        settings = load_settings()
        cpath = resolve_path(settings["paths"]["catalog_path"])
        if not cpath.exists():
            return
        previous = self.current_assembly or self.current_part
        known_assemblies = self.catalog.get("assemblies", {})
        self.catalog = json.loads(cpath.read_text(encoding="utf-8"))
        parts = self.catalog.get("parts", {})
        assemblies = self.catalog.get("assemblies", {})
        maps = self.checker.load_all_param_maps()

        self.parts_list.clear()
        self.parts_header.setText(f"🧩 工作区 · 零件 {len(parts)} · 装配 {len(assemblies)}")
        newest = next((key for key in reversed(assemblies) if key not in known_assemblies), "")
        preferred = newest or previous or "gear_rib"
        for name, info in reversed(assemblies.items()):
            count = len(info.get("components", []))
            title = info.get("display_name") or name
            item = QListWidgetItem(f"[装配] {title}\n{name}.CATProduct · {count} 个组件")
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setData(Qt.ItemDataRole.UserRole + 1, "assembly")
            item.setToolTip(info.get("file_path", ""))
            self.parts_list.addItem(item)
            if name == preferred:
                self.parts_list.setCurrentItem(item)
        tag_labels = {"generated": "AI生成", "imported": "外部导入", "example": "示例:翼段"}
        for pname, info in parts.items():
            pm = maps.get(pname, {})
            ed_cnt = len([x for x in pm.get("parameters", []) if x.get("editable")])
            disp = pm.get("display_name", pname)
            vol = info.get("measure", {}).get("volume_cm3", 0)
            src_tag = tag_labels.get(info.get("source_group", pm.get("source_group", "example")), "示例:翼段")
            item = QListWidgetItem(f"[{src_tag}] {disp} ({pname})\n可调 {ed_cnt} · {vol} cm³")
            item.setData(Qt.ItemDataRole.UserRole, pname)
            self.parts_list.addItem(item)
            if pname == preferred and self.parts_list.currentRow() < 0:
                self.parts_list.setCurrentItem(item)

        if self.parts_list.currentRow() < 0 and self.parts_list.count() > 0:
            self.parts_list.setCurrentRow(0)

    def _on_part_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            self.current_part = self.current_assembly = ""
            self.current_pmap = {}
            self.btn_save.setEnabled(False)
            self.btn_open_folder.setEnabled(False)
            self.part_preview.setText("无预览")
            self.part_meta_lbl.setText("请从左侧选择零件或装配体")
            for table in (self.wl_table, self.raw_table, self.component_table):
                table.setRowCount(0)
            return
        pname = current.data(Qt.ItemDataRole.UserRole)
        if not pname:
            return
        assembly = current.data(Qt.ItemDataRole.UserRole + 1) == "assembly"
        self.current_part = "" if assembly else pname
        self.current_assembly = pname if assembly else ""
        self.btn_save.setEnabled(not assembly)
        self.btn_save.setVisible(not assembly)
        self.chk_show_raw.setVisible(not assembly)
        self.wl_table.setVisible(not assembly)
        self.raw_table.setVisible(not assembly and self.chk_show_raw.isChecked())
        self.component_table.setVisible(assembly)
        self.btn_open_folder.setVisible(assembly)
        info = self.catalog.get("assemblies" if assembly else "parts", {}).get(pname, {})
        self._set_preview(info)
        if assembly:
            self.current_pmap = {}
            self._show_assembly(pname, info)
            return
        self.table_title.setText("<b>白名单参数映射表</b>")
        self.current_pmap = self.checker.load_param_map(pname) or {
            "part_name": pname,
            "display_name": pname,
            "category": "未分类",
            "description": "",
            "parameters": [],
        }

        meas = info.get("measure", {})
        self.part_meta_lbl.setText(
            f"<b>{self.current_pmap.get('display_name', pname)}</b> (`{pname}`) &nbsp;|&nbsp; "
            f"分类：{self.current_pmap.get('category', '-')}<br>"
            f"体积：<b>{meas.get('volume_cm3', 0)} cm³</b> &nbsp;|&nbsp; "
            + ("未加厚曲面，质量待定 &nbsp;|&nbsp; " if meas.get("surface_only") else
               f"估算质量(7075)：<b>{meas.get('mass_g', 0)} g</b> &nbsp;|&nbsp; ")
            +
            f"表面积：{meas.get('area_cm2', 0)} cm²<br>"
            f"说明：{self.current_pmap.get('description', '')}"
        )

        self._populate_wl_table()
        self._populate_raw_table(info)

    def _set_preview(self, info: dict[str, Any]) -> None:
        rel = (info.get("preview_url") or "").lstrip("/")
        pixmap = QPixmap(str(resolve_path(rel))) if rel else QPixmap()
        if pixmap.isNull():
            self.part_preview.setText("无预览")
            return
        self.part_preview.setPixmap(
            pixmap.scaled(216, 136, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )

    def _show_assembly(self, name: str, info: dict[str, Any]) -> None:
        components = info.get("components", [])
        measure = info.get("measure", {})
        title = escape(info.get("display_name") or name)
        self.part_meta_lbl.setText(
            f"<b>{title}</b> &nbsp;·&nbsp; {len(components)} 个组件<br>"
            f"{escape(name)}.CATProduct<br>"
            f"组件体积合计 <b>{measure.get('volume_cm3', '—')} cm³</b> &nbsp;·&nbsp; "
            f"估算质量 <b>{measure.get('mass_g', '—')} g</b>"
        )
        self.table_title.setText("<b>装配组件</b>　双击查看对应零件")
        self.btn_open_folder.setEnabled(bool(info.get("file_path")))
        self.btn_open_folder.setToolTip(info.get("file_path", ""))
        self.component_table.setRowCount(len(components))
        for row, component in enumerate(components):
            stem = component["part_name"]
            part = self.catalog.get("parts", {}).get(stem, {})
            values = [f"{stem}.CATPart"]
            for field in ("translation", "rotation_deg"):
                values.append(", ".join(f"{x:g}" for x in component.get(field, (0, 0, 0))))
            values.append(str(part.get("measure", {}).get("volume_cm3", "—")))
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setData(Qt.ItemDataRole.UserRole, stem)
                self.component_table.setItem(row, col, item)

    def _select_component(self, row: int, column: int) -> None:
        selected = self.component_table.item(row, column)
        if not self.current_assembly or selected is None:
            return
        key = selected.data(Qt.ItemDataRole.UserRole)
        for i in range(self.parts_list.count()):
            item = self.parts_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == key and item.data(Qt.ItemDataRole.UserRole + 1) != "assembly":
                self.parts_list.setCurrentItem(item)
                return
        QMessageBox.warning(self, "组件不可用", f"零件库中没有找到 {key}.CATPart。")

    def _open_assembly_folder(self) -> None:
        info = self.catalog.get("assemblies", {}).get(self.current_assembly, {})
        if not info.get("file_path"):
            return
        path = resolve_path(info["file_path"]).resolve()
        base = resolve_path(load_settings()["paths"].get("generated_dir", "workspace/generated")).resolve()
        if path.suffix.lower() != ".catproduct" or not path.is_relative_to(base) or not path.parent.is_dir():
            QMessageBox.warning(self, "文件夹不可用", "找不到工作区中的装配文件夹。")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            QMessageBox.warning(self, "无法打开文件夹", str(path.parent))

    def _populate_wl_table(self) -> None:
        params = self.current_pmap.get("parameters", [])
        self.wl_table.setRowCount(len(params))
        for r, p in enumerate(params):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Checked if p.get("editable") else Qt.CheckState.Unchecked)
            self.wl_table.setItem(r, 0, chk)
            self.wl_table.setItem(r, 1, QTableWidgetItem(str(p.get("display_name", ""))))
            self.wl_table.setItem(r, 2, QTableWidgetItem(str(p.get("semantic_name", ""))))
            c_it = QTableWidgetItem(str(p.get("catia_name", "")))
            c_it.setFlags(c_it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.wl_table.setItem(r, 3, c_it)
            d_it = QTableWidgetItem(str(p.get("default_value", "")))
            d_it.setFlags(d_it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.wl_table.setItem(r, 4, d_it)
            self.wl_table.setItem(r, 5, QTableWidgetItem(str(p.get("min_val", ""))))
            self.wl_table.setItem(r, 6, QTableWidgetItem(str(p.get("max_val", ""))))
            u_it = QTableWidgetItem(str(p.get("unit", "")))
            u_it.setFlags(u_it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.wl_table.setItem(r, 7, u_it)

    def _populate_raw_table(self, info: dict[str, Any]) -> None:
        raws = [p for p in info.get("parameters", []) if p.get("is_numeric") and not p.get("read_only")]
        self.raw_table.setRowCount(len(raws))
        for r, rp in enumerate(raws):
            self.raw_table.setItem(r, 0, QTableWidgetItem(rp.get("short_name", "")))
            self.raw_table.setItem(r, 1, QTableWidgetItem(str(rp.get("value", ""))))
            self.raw_table.setItem(r, 2, QTableWidgetItem(str(rp.get("unit", ""))))
            self.raw_table.setItem(r, 3, QTableWidgetItem("是" if rp.get("has_relation") else "否"))
            btn = QPushButton("+ 加入白名单")
            btn.clicked.connect(lambda _=False, param=rp: self._add_raw_param(param))
            self.raw_table.setCellWidget(r, 4, btn)

    def _toggle_raw_table(self, checked: bool) -> None:
        self.raw_table.setVisible(checked and bool(self.current_part))

    def _add_raw_param(self, rp: dict[str, Any]) -> None:
        if not self.current_part:
            return
        plist = self.current_pmap.setdefault("parameters", [])
        if any(x.get("catia_name") == rp.get("short_name") for x in plist):
            return
        val = float(rp.get("value") or 0.0)
        sn = rp.get("short_name", "")
        plist.append(
            {
                "semantic_name": f"Param_{len(plist) + 1}",
                "display_name": "_".join(sn.split("\\")[-2:]) if "\\" in sn else sn,
                "catia_name": sn,
                "value_type": "int" if isinstance(rp.get("value"), int) and rp.get("unit") == "-" else "float",
                "unit": rp.get("unit", "mm"),
                "default_value": rp.get("value"),
                "min_val": round(val * 0.5, 2),
                "max_val": round(val * 1.5, 2),
                "editable": True,
                "aliases": [],
            }
        )
        self._populate_wl_table()

    def _save_current_map(self) -> None:
        if not self.current_part:
            return
        params = self.current_pmap.get("parameters", [])
        for r, p in enumerate(params):
            if r >= self.wl_table.rowCount():
                break
            p["editable"] = self.wl_table.item(r, 0).checkState() == Qt.CheckState.Checked
            p["display_name"] = self.wl_table.item(r, 1).text().strip()
            p["semantic_name"] = self.wl_table.item(r, 2).text().strip()
            try:
                p["min_val"] = float(self.wl_table.item(r, 5).text())
            except ValueError:
                pass
            try:
                p["max_val"] = float(self.wl_table.item(r, 6).text())
            except ValueError:
                pass
        self.checker.save_param_map(self.current_part, self.current_pmap)
        self.param_map_saved.emit()
        QMessageBox.information(self, "保存成功", f"已保存 {self.current_part} 的白名单配置。")
