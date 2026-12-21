from __future__ import annotations

import math
from typing import Any

import networkx as nx
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from backend.kg import EngineeringKG
from backend.knowledge import EngineeringRAG

_NODE_STYLE: dict[str, tuple[str, int, str]] = {
    "Assembly": ("#38bdf8", 24, "装配体"),
    "Part": ("#2563eb", 16, "零件"),
    "Parameter": ("#10b981", 11, "参数"),
    "Constraint": ("#f59e0b", 13, "规则约束"),
    "Material": ("#a855f7", 15, "材料"),
    "DesignCase": ("#22c55e", 13, "设计案例"),
    "FailureCase": ("#ef4444", 13, "失败案例"),
    "RootCause": ("#f43f5e", 14, "根因"),
}


class _KGEdgeItem(QGraphicsLineItem):
    def __init__(self, src_item: _KGNodeItem, dst_item: _KGNodeItem, relation: str, hit: bool) -> None:
        super().__init__()
        self.src_item = src_item
        self.dst_item = dst_item
        self.relation = relation
        color = QColor("#facc15") if hit else QColor("#2a3f66")
        width = 2.0 if hit else 1.0
        pen = QPen(color, width)
        if relation == "ADJACENT_TO" and not hit:
            pen.setStyle(Qt.PenStyle.DashLine)
        self.setPen(pen)
        self.setZValue(1 if hit else 0)
        self.update_position()

    def update_position(self) -> None:
        p1 = self.src_item.scenePos()
        p2 = self.dst_item.scenePos()
        self.setLine(p1.x(), p1.y(), p2.x(), p2.y())


class _KGNodeItem(QGraphicsEllipseItem):
    def __init__(
        self,
        node_data: dict[str, Any],
        radius: int,
        color_hex: str,
        on_select: Any,
    ) -> None:
        super().__init__(-radius, -radius, radius * 2, radius * 2)
        self.node_data = node_data
        self.radius = radius
        self._on_select = on_select
        self.edges: list[_KGEdgeItem] = []

        is_hit = bool(node_data.get("hit"))
        kind = str(node_data.get("kind", "Part"))
        status = (node_data.get("meta") or {}).get("status", "")
        if kind == "DesignCase" and status in ("rejected", "failed"):
            color_hex = "#ef4444"

        self.setBrush(QBrush(QColor(color_hex)))
        if is_hit:
            self.setPen(QPen(QColor("#facc15"), 3.2))
            self.setZValue(10)
        else:
            self.setPen(QPen(QColor("#0b1222"), 1.6))
            self.setZValue(5)

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)

        raw_label = str(node_data.get("label", node_data.get("id", "")))
        short_lbl = raw_label if len(raw_label) <= 18 else raw_label[:16] + "…"
        self.setToolTip(f"[{kind}] {raw_label}\nID: {node_data.get('id')}")

        txt = QGraphicsSimpleTextItem(short_lbl, self)
        txt.setBrush(QBrush(QColor("#fde047" if is_hit else "#cbd5e1")))
        font = QFont("Microsoft YaHei UI", 8)
        if is_hit or kind == "Assembly":
            font.setBold(True)
        txt.setFont(font)
        rect = txt.boundingRect()
        txt.setPos(-rect.width() / 2.0, radius + 3)

        if is_hit:
            glow = QGraphicsEllipseItem(-(radius + 5), -(radius + 5), (radius + 5) * 2, (radius + 5) * 2, self)
            glow.setPen(QPen(QColor(250, 204, 21, 150), 2.0, Qt.PenStyle.DashLine))
            glow.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            glow.setZValue(-1)

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            for e in self.edges:
                e.update_position()
        return super().itemChange(change, value)

    def mousePressEvent(self, event: Any) -> None:
        if self._on_select is not None:
            self._on_select(self.node_data)
        super().mousePressEvent(event)


class KGCanvasWidget(QGraphicsView):
    """Interactive pan/zoom NetworkX layout graph viewer."""

    node_selected = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setStyleSheet("background-color: #070b14; border: 1px solid #253659; border-radius: 6px;")
        self._node_items: dict[str, _KGNodeItem] = {}

    def wheelEvent(self, event: Any) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        self.scale(factor, factor)

    def render_graph(self, view_data: dict[str, Any], seed: int = 42) -> None:
        self._scene.clear()
        self._node_items.clear()

        nodes = view_data.get("nodes", [])
        edges = view_data.get("edges", [])
        if not nodes:
            empty = self._scene.addSimpleText("暂无图谱节点")
            empty.setBrush(QBrush(QColor("#62789d")))
            return

        g_layout = nx.Graph()
        for n in nodes:
            g_layout.add_node(n["id"])
        for e in edges:
            g_layout.add_edge(e["source"], e["target"])

        # Place Assembly at origin if present
        pos_init = {}
        fixed = None
        if "Assembly:wing_iyi" in g_layout:
            pos_init["Assembly:wing_iyi"] = (0.0, 0.0)
            fixed = ["Assembly:wing_iyi"]

        k_val = 2.1 / max(1.0, math.sqrt(len(nodes)))
        pos = nx.spring_layout(
            g_layout,
            k=k_val,
            iterations=80,
            seed=seed,
            pos=pos_init or None,
            fixed=fixed,
        )

        scale_xy = max(340.0, math.sqrt(len(nodes)) * 88.0)

        for n in nodes:
            nid = n["id"]
            kind = str(n.get("kind", "Part"))
            color_hex, radius, _ = _NODE_STYLE.get(kind, ("#38bdf8", 14, kind))
            if n.get("hit"):
                radius += 3
            item = _KGNodeItem(n, radius=radius, color_hex=color_hex, on_select=self.node_selected.emit)
            x, y = pos.get(nid, (0.0, 0.0))
            item.setPos(float(x) * scale_xy, float(y) * scale_xy)
            self._scene.addItem(item)
            self._node_items[nid] = item

        for e in edges:
            src_it = self._node_items.get(e["source"])
            dst_it = self._node_items.get(e["target"])
            if src_it is None or dst_it is None:
                continue
            edge_it = _KGEdgeItem(src_it, dst_it, e.get("relation", ""), bool(e.get("hit")))
            self._scene.addItem(edge_it)
            src_it.edges.append(edge_it)
            dst_it.edges.append(edge_it)

        self.fit_all()

    def fit_all(self) -> None:
        rect = self._scene.itemsBoundingRect().adjusted(-60, -60, 60, 60)
        if not rect.isNull():
            self._scene.setSceneRect(rect)
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)


class _AddKnowledgeDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新增工程规范 / 经验条目到 ChromaDB")
        self.resize(460, 320)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.title_in = QLineEdit()
        self.title_in.setPlaceholderText("例如：副翼接头最小耳片余量")
        self.cat_in = QComboBox()
        self.cat_in.addItems(["K1", "K2", "K3", "K5", "K6", "K7"])
        self.src_in = QLineEdit()
        self.src_in.setPlaceholderText("例如：K1/企业设计手册经验值")
        self.body_in = QTextEdit()
        self.body_in.setPlaceholderText("输入规范条款、取值区间、适用零件或失效避坑经验…")
        form.addRow("条款标题", self.title_in)
        form.addRow("知识分类", self.cat_in)
        form.addRow("出处标注", self.src_in)
        form.addRow("规范内容", self.body_in)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class KnowledgeTab(QWidget):
    """「🕸️ 知识大脑」: ChromaDB Engineering RAG + Interactive NetworkX Knowledge Graph + Case Memory."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.rag = EngineeringRAG()
        self.kg = EngineeringKG()
        self._hit_nodes: list[str] = []
        self._layout_seed = 42
        self._cases_cache: list[dict[str, Any]] = []

        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        main_split = QSplitter(Qt.Orientation.Horizontal)

        # ---- Left Pane: RAG Search & Provenance ----
        rag_card = QFrame()
        rag_card.setProperty("class", "PanelCard")
        rag_outer = QVBoxLayout(rag_card)
        rag_outer.setContentsMargins(0, 0, 0, 0)
        rag_outer.setSpacing(0)

        rag_head = QFrame()
        rag_head.setProperty("class", "PanelHeader")
        rh_lay = QHBoxLayout(rag_head)
        rh_lay.setContentsMargins(10, 7, 10, 7)
        rh_title = QLabel("📚 RAG 工程规范库 (ChromaDB)")
        rh_title.setProperty("class", "PanelTitle")
        self.rag_count_lbl = QLabel("0 条切片")
        self.rag_count_lbl.setStyleSheet("color:#38bdf8;font-size:11px;")
        rh_lay.addWidget(rh_title)
        rh_lay.addStretch(1)
        rh_lay.addWidget(self.rag_count_lbl)
        rag_outer.addWidget(rag_head)

        rag_body = QWidget()
        rb_lay = QVBoxLayout(rag_body)
        rb_lay.setContentsMargins(10, 10, 10, 10)
        rb_lay.setSpacing(8)

        search_row = QHBoxLayout()
        self.rag_query_in = QLineEdit()
        self.rag_query_in.setPlaceholderText("检索规范/材料/故障根因，如：翼肋最小壁厚、7075、加厚失败")
        self.rag_query_in.returnPressed.connect(self._on_rag_search)
        self.rag_cat_combo = QComboBox()
        self.rag_cat_combo.addItems(["ALL", "K1", "K2", "K3", "K4", "K5", "K6", "RULES", "K7"])
        self.rag_cat_combo.setMaximumWidth(86)
        self.btn_rag_search = QPushButton("🔍 检索")
        self.btn_rag_search.setObjectName("PrimaryBtn")
        self.btn_rag_search.clicked.connect(self._on_rag_search)
        search_row.addWidget(self.rag_query_in, 1)
        search_row.addWidget(self.rag_cat_combo)
        search_row.addWidget(self.btn_rag_search)
        rb_lay.addLayout(search_row)

        tool_row = QHBoxLayout()
        self.rag_status_lbl = QLabel("输入工程关键词检索，或在驾驶舱推理后自动展示命中出处")
        self.rag_status_lbl.setStyleSheet("color:#9bb0d3;font-size:11px;")
        self.btn_add_kb = QPushButton("+ 新增规范")
        self.btn_add_kb.clicked.connect(self._on_add_kb)
        tool_row.addWidget(self.rag_status_lbl, 1)
        tool_row.addWidget(self.btn_add_kb)
        rb_lay.addLayout(tool_row)

        self.rag_results = QTextBrowser()
        self.rag_results.setOpenExternalLinks(False)
        rb_lay.addWidget(self.rag_results, 1)
        rag_outer.addWidget(rag_body, 1)
        main_split.addWidget(rag_card)

        # ---- Center Pane: Interactive Knowledge Graph ----
        kg_card = QFrame()
        kg_card.setProperty("class", "PanelCard")
        kg_outer = QVBoxLayout(kg_card)
        kg_outer.setContentsMargins(0, 0, 0, 0)
        kg_outer.setSpacing(0)

        kg_head = QFrame()
        kg_head.setProperty("class", "PanelHeader")
        kh_lay = QHBoxLayout(kg_head)
        kh_lay.setContentsMargins(10, 7, 10, 7)
        kh_title = QLabel("🕸️ 航空结构工程知识图谱")
        kh_title.setProperty("class", "PanelTitle")
        self.kg_stats_lbl = QLabel("0 节点 · 0 边")
        self.kg_stats_lbl.setStyleSheet("color:#38bdf8;font-size:11px;")
        kh_lay.addWidget(kh_title)
        kh_lay.addStretch(1)
        kh_lay.addWidget(self.kg_stats_lbl)
        kg_outer.addWidget(kg_head)

        kg_body = QWidget()
        kb_lay = QVBoxLayout(kg_body)
        kb_lay.setContentsMargins(10, 8, 10, 10)
        kb_lay.setSpacing(6)

        bar = QHBoxLayout()
        self.kg_filter_combo = QComboBox()
        self.kg_filter_combo.addItem("全部图谱", "all")
        self.kg_filter_combo.addItem("装配与零件网", "structure")
        self.kg_filter_combo.addItem("参数与规则约束网", "rules")
        self.kg_filter_combo.addItem("成功/失败案例网", "cases")
        self.kg_filter_combo.addItem("★ 仅看推理命中子图", "hits")
        self.kg_filter_combo.currentIndexChanged.connect(self._render_kg)

        btn_relayout = QPushButton("重排布局")
        btn_relayout.clicked.connect(self._on_relayout)
        btn_fit = QPushButton("适应窗口")
        btn_fit.clicked.connect(lambda: self.kg_canvas.fit_all())
        btn_reload = QPushButton("刷新")
        btn_reload.clicked.connect(self.refresh_all)
        bar.addWidget(QLabel("视图:"))
        bar.addWidget(self.kg_filter_combo)
        bar.addStretch(1)
        bar.addWidget(btn_relayout)
        bar.addWidget(btn_fit)
        bar.addWidget(btn_reload)
        kb_lay.addLayout(bar)

        legend_parts = [
            f"<span style='color:{col};'>●</span> {cname}"
            for _, (col, _, cname) in _NODE_STYLE.items()
        ]
        legend_parts.append("<span style='color:#facc15;'>◎</span> 推理命中高亮")
        legend = QLabel(" &nbsp; ".join(legend_parts))
        legend.setStyleSheet("color:#9bb0d3;font-size:11px;")
        legend.setWordWrap(True)
        kb_lay.addWidget(legend)

        self.kg_canvas = KGCanvasWidget()
        self.kg_canvas.node_selected.connect(self._on_node_selected)
        kb_lay.addWidget(self.kg_canvas, 1)
        kg_outer.addWidget(kg_body, 1)
        main_split.addWidget(kg_card)

        # ---- Right Pane: Node Inspector + Case Memory ----
        right_split = QSplitter(Qt.Orientation.Vertical)

        insp_card = QFrame()
        insp_card.setProperty("class", "PanelCard")
        insp_outer = QVBoxLayout(insp_card)
        insp_outer.setContentsMargins(0, 0, 0, 0)
        insp_head = QFrame()
        insp_head.setProperty("class", "PanelHeader")
        ih_lay = QHBoxLayout(insp_head)
        ih_lay.setContentsMargins(10, 7, 10, 7)
        ih_title = QLabel("🔎 图谱节点详情")
        ih_title.setProperty("class", "PanelTitle")
        ih_lay.addWidget(ih_title)
        insp_outer.addWidget(insp_head)
        self.node_detail = QTextBrowser()
        self.node_detail.setHtml("<div style='color:#9bb0d3;'>点击中间图谱中的任意节点查看属性与关联关系。</div>")
        insp_outer.addWidget(self.node_detail, 1)
        right_split.addWidget(insp_card)

        case_card = QFrame()
        case_card.setProperty("class", "PanelCard")
        case_outer = QVBoxLayout(case_card)
        case_outer.setContentsMargins(0, 0, 0, 0)
        case_head = QFrame()
        case_head.setProperty("class", "PanelHeader")
        ch_lay = QHBoxLayout(case_head)
        ch_lay.setContentsMargins(10, 7, 10, 7)
        ch_title = QLabel("🧠 案例记忆库（越用越准）")
        ch_title.setProperty("class", "PanelTitle")
        self.case_filter = QComboBox()
        self.case_filter.addItem("全部", "all")
        self.case_filter.addItem("成功", "success")
        self.case_filter.addItem("失败/拦截", "failure")
        self.case_filter.currentIndexChanged.connect(self._reload_cases_table)
        ch_lay.addWidget(ch_title)
        ch_lay.addStretch(1)
        ch_lay.addWidget(self.case_filter)
        case_outer.addWidget(case_head)

        self.case_table = QTableWidget(0, 4)
        self.case_table.setHorizontalHeaderLabels(["状态", "零件", "需求", "结论 / 根因"])
        self.case_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.case_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.case_table.verticalHeader().setVisible(False)
        self.case_table.cellClicked.connect(self._on_case_clicked)
        case_outer.addWidget(self.case_table, 1)
        right_split.addWidget(case_card)
        right_split.setSizes([240, 380])

        main_split.addWidget(right_split)
        main_split.setSizes([380, 560, 380])
        root.addWidget(main_split)

    def refresh_all(self) -> None:
        self.rag.ensure_indexed()
        self.kg.load()
        self.kg.ensure_seeded()

        st_rag = self.rag.stats()
        self.rag_count_lbl.setText(f"{st_rag['total_chunks']} 条规范")
        if not self.rag_results.toPlainText().strip():
            self._render_rag_hits(self.rag.search("翼肋最小壁厚与材料性能", top_k=4), "示例检索：翼肋最小壁厚与材料性能")

        self._render_kg()
        self._reload_cases_table()

    def _on_rag_search(self) -> None:
        q = self.rag_query_in.text().strip()
        if not q:
            return
        cat = self.rag_cat_combo.currentText()
        hits = self.rag.search(q, top_k=6, category=None if cat == "ALL" else cat)
        self._render_rag_hits(hits, f"手动检索：`{q}`（命中 {len(hits)} 条）")

    def _render_rag_hits(self, hits: list[dict[str, Any]], banner: str) -> None:
        self.rag_status_lbl.setText(banner)
        if not hits:
            self.rag_results.setHtml("<div style='color:#9bb0d3;padding:8px;'>未检索到匹配规范。</div>")
            return
        cards: list[str] = []
        for h in hits:
            title = str(h.get("title", "")).replace("<", "&lt;")
            source = str(h.get("source", "")).replace("<", "&lt;")
            cat = str(h.get("category", ""))
            score = h.get("score", 0.0)
            body = str(h.get("content", "")).replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>")
            c_pills = ""
            for c in h.get("constraints", []):
                lo = c.get("min", "-")
                hi = c.get("max", "-")
                c_pills += (
                    f"<span style='background:#0f291e;border:1px solid #22c55e;color:#86efac;"
                    f"border-radius:4px;padding:1px 6px;font-size:11px;margin-right:4px;'>"
                    f"{c.get('param')}: [{lo}, {hi}] {c.get('unit', '')}</span>"
                )
            cards.append(
                f"<div style='background:#131d33;border:1px solid #253659;border-radius:8px;padding:9px;margin-bottom:8px;'>"
                f"<div style='margin-bottom:4px;'>"
                f"<span style='background:#0f2642;border:1px solid #38bdf8;color:#38bdf8;border-radius:4px;padding:1px 6px;font-size:11px;'>{cat}</span> "
                f"<span style='color:#22c55e;font-size:11px;font-weight:600;'>相关度 {score:.3f}</span> "
                f"<span style='color:#9bb0d3;font-size:11px;'>出处: {source}</span></div>"
                f"<div style='color:#eef4ff;font-weight:700;margin-bottom:4px;'>{title}</div>"
                f"<div style='color:#cfe0ff;font-size:12px;line-height:1.5;'>{body}</div>"
                + (f"<div style='margin-top:6px;'>{c_pills}</div>" if c_pills else "")
                + "</div>"
            )
        self.rag_results.setHtml("".join(cards))

    def _on_add_kb(self) -> None:
        dlg = _AddKnowledgeDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        title = dlg.title_in.text().strip()
        body = dlg.body_in.toPlainText().strip()
        if not title or not body:
            QMessageBox.warning(self, "提示", "标题和规范内容不能为空。")
            return
        res = self.rag.add_custom_entry(
            title=title,
            category=dlg.cat_in.currentText(),
            content=body,
            source=dlg.src_in.text().strip(),
        )
        self.rag_count_lbl.setText(f"{res['total']} 条规范")
        self._render_rag_hits(self.rag.search(title, top_k=4), f"已新增规范并入库：`{title}`")

    def _on_relayout(self) -> None:
        self._layout_seed += 7
        self._render_kg()

    def _render_kg(self) -> None:
        mode = self.kg_filter_combo.currentData() or "all"
        view_data = self.kg.export_for_view(filter_mode=str(mode), hit_nodes=self._hit_nodes)
        st = view_data.get("stats", {})
        self.kg_stats_lbl.setText(
            f"{st.get('total_nodes', 0)} 节点 · {st.get('total_edges', 0)} 边 · 案例 {st.get('design_cases', 0)}"
        )
        self.kg_canvas.render_graph(view_data, seed=self._layout_seed)

    def _reload_cases_table(self) -> None:
        filt = str(self.case_filter.currentData() or "all")
        rows = self.kg.list_cases(status_filter=filt)
        self._cases_cache = rows
        self.case_table.setRowCount(len(rows))
        for r, item in enumerate(rows):
            st = item.get("status", "")
            st_lbl = "✅ 成功" if st == "success" else ("❌ 拦截" if st == "rejected" else "⚠️ 失败")
            st_it = QTableWidgetItem(st_lbl)
            st_it.setForeground(QColor("#22c55e" if st == "success" else "#ef4444"))
            self.case_table.setItem(r, 0, st_it)
            self.case_table.setItem(r, 1, QTableWidgetItem(str(item.get("part_name", ""))))
            self.case_table.setItem(r, 2, QTableWidgetItem(str(item.get("user_query", ""))))
            concl = item.get("root_cause") or item.get("summary", "")
            self.case_table.setItem(r, 3, QTableWidgetItem(str(concl)))

    def _on_case_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._cases_cache):
            c = self._cases_cache[row]
            self._hit_nodes = list(c.get("linked_nodes") or [])
            self._render_kg()
            self._show_case_detail(c)

    def _show_case_detail(self, c: dict[str, Any]) -> None:
        html = (
            f"<div style='color:#eef4ff;line-height:1.6;'>"
            f"<div><b>案例 ID:</b> <code>{c.get('run_id')}</code></div>"
            f"<div><b>目标零件:</b> <code>{c.get('part_name')}</code></div>"
            f"<div><b>状态:</b> {c.get('status')}</div>"
            f"<div><b>用户需求:</b> {c.get('user_query')}</div>"
            f"<div><b>执行摘要:</b> {c.get('summary')}</div>"
            + (f"<div style='color:#fca5a5;'><b>根因归类:</b> {c.get('root_cause')}</div>" if c.get("root_cause") else "")
            + (f"<div style='color:#86efac;'><b>改进建议:</b> {c.get('suggestion')}</div>" if c.get("suggestion") else "")
            + "</div>"
        )
        self.node_detail.setHtml(html)

    def _on_node_selected(self, node_data: dict[str, Any]) -> None:
        nid = str(node_data.get("id", ""))
        kind = str(node_data.get("kind", ""))
        label = str(node_data.get("label", ""))
        meta = node_data.get("meta", {})
        meta_rows = "".join(
            f"<li><b>{k}:</b> {str(v).replace('<', '&lt;')}</li>" for k, v in meta.items() if v not in ("", None, {}, [])
        )
        rel_lines = []
        if nid in self.kg.graph:
            for _, dst, ed in list(self.kg.graph.out_edges(nid, data=True))[:10]:
                rel_lines.append(f"<li>→ [{ed.get('relation')}] <code>{dst}</code></li>")
            for src, _, ed in list(self.kg.graph.in_edges(nid, data=True))[:10]:
                rel_lines.append(f"<li>← [{ed.get('relation')}] <code>{src}</code></li>")
        self.node_detail.setHtml(
            f"<div style='color:#eef4ff;line-height:1.5;'>"
            f"<div style='color:#38bdf8;font-weight:700;'>[{kind}] {label}</div>"
            f"<div style='color:#62789d;font-size:11px;margin-bottom:6px;'>{nid}</div>"
            f"<b>属性:</b><ul>{meta_rows or '<li>无</li>'}</ul>"
            f"<b>图谱关联:</b><ul>{''.join(rel_lines) or '<li>无</li>'}</ul>"
            f"</div>"
        )

    # ---- Live Event Handlers from Agent Runs ----

    def handle_knowledge_hits(self, evt: dict[str, Any]) -> None:
        hits = evt.get("rag_hits") or []
        q = evt.get("query", "")
        self._render_rag_hits(hits, f"⚡ 推理命中出处：{q[:28]}（{len(hits)} 条）")
        self._hit_nodes = list(evt.get("hit_node_ids") or [])
        self._render_kg()

    def handle_kg_updated(self, _evt: dict[str, Any]) -> None:
        self.kg.load()
        self._render_kg()
        self._reload_cases_table()
