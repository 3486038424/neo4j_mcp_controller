"""graph-arch 桌面端（PySide6）

左面板: 图可视化（QWebEngineView + vis-network，本地 vendor，离线可用）
右面板: Tab（节点详情 / 活动任务 / changelog 流 / 设置）
每 N 秒自动刷新（settings.desktop_refresh_sec）。

运行: python desktop/main.py
打包: python desktop/build_exe.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QSplitter, QTabWidget, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineWidgets import QWebEngineView

from graph_arch.graph.client import ping
from graph_arch.graph.queries import context, list_all_edges, list_all_nodes
from graph_arch.graph.writer import list_pending, read_changelog
from graph_arch.settings import load_settings
from graph_arch.tasks.queue import list_tasks

ASSETS = Path(__file__).resolve().parent / "assets" / "graph_view.html"


class DesktopApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("graph-arch 桌面端")
        self.resize(1280, 800)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.web = QWebEngineView()
        self.web.load(QUrl.fromLocalFile(str(ASSETS)))
        self.web.titleChanged.connect(self._on_title_changed)
        splitter.addWidget(self.web)

        self.tabs = QTabWidget()
        self.detail = QTextEdit(readOnly=True)
        self.tasks_table = QTableWidget()
        self.changelog_view = QTextEdit(readOnly=True)
        self.settings_view = QTextEdit(readOnly=True)
        self.tabs.addTab(self.detail, "节点详情")
        self.tabs.addTab(self._wrap(self.tasks_table), "活动任务")
        self.tabs.addTab(self.changelog_view, "Changelog")
        self.tabs.addTab(self.settings_view, "设置")
        splitter.addWidget(self.tabs)
        splitter.setSizes([860, 420])

        self.setCentralWidget(splitter)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_all)
        self.timer.start(load_settings().desktop_refresh_sec * 1000)
        self.web.loadFinished.connect(lambda _: self.refresh_all())

    def _wrap(self, w: QWidget) -> QWidget:
        box, lay = QWidget(), QVBoxLayout()
        lay.addWidget(w)
        lay.setContentsMargins(0, 0, 0, 0)
        box.setLayout(lay)
        return box

    def _on_title_changed(self, title: str) -> None:
        if title.startswith("NODE:"):
            self.show_node_detail(title[5:])

    def refresh_all(self) -> None:
        connected = ping()
        self.statusBar().showMessage(
            "Neo4j: 已连接" if connected else "Neo4j: 未连接（检查服务状态）")
        if not connected:
            return
        try:
            nodes = list_all_nodes()
            edges = list_all_edges()
            nodes_js = [
                {"id": n["id"], "name": n.get("name"), "layer": n.get("layer"),
                 "status": n.get("status"), "summary": n.get("summary"),
                 "path": n.get("path"),
                 "type": n["labels"][0] if n.get("labels") else ""}
                for n in nodes
            ]
            self.web.page().runJavaScript(
                f"setGraph({json.dumps(nodes_js)}, {json.dumps(edges)});")
        except Exception as e:
            self.statusBar().showMessage(f"图查询失败: {e}")
        self.refresh_tasks()
        self.refresh_changelog()
        self.refresh_settings()

    def show_node_detail(self, node_id: str) -> None:
        try:
            info = context(node_id)
            hood = "\n".join(
                f"  -[{r['rel']}]- {r['id']}" for r in info["neighborhood"])
            self.detail.setPlainText(
                f"id: {info['id']}\n类型: {info['type']} / 层: {info['layer']}\n"
                f"名称: {info['name']}\n状态: {info['status']}\n"
                f"摘要: {info['summary']}\n指针: {info['path']}\n"
                f"skill_hint: {info['skill_hint']}\n\n邻域:\n{hood}")
            self.tabs.setCurrentIndex(0)
        except Exception as e:
            self.detail.setPlainText(f"查询失败: {e}")

    def refresh_tasks(self) -> None:
        intents = list_pending()
        tasks = list_tasks()
        rows = [(f"intent:{i['task_id']}", "pending-intent", i.get("summary", ""), i.get("actor", ""))
                for i in intents]
        rows += [(t["task_id"], t["status"], t.get("message", ""),
                  t.get("claimed_by") or ",".join(t.get("subscribers", [])))
                 for t in tasks]
        self.tasks_table.setColumnCount(4)
        self.tasks_table.setHorizontalHeaderLabels(["ID", "状态", "内容", "负责人/订阅者"])
        self.tasks_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                self.tasks_table.setItem(r, c, QTableWidgetItem(str(val)[:120]))
        self.tasks_table.resizeColumnsToContents()

    def refresh_changelog(self) -> None:
        entries = read_changelog(limit=30)
        lines = []
        for e in reversed(entries):
            lines.append(
                f"[{e.get('ts', '')[:19]}] {e.get('action', '')} "
                f"by {e.get('actor', '')} | {e.get('summary', '')[:80]} "
                f"({e.get('events', '?')} events, chain {e.get('trigger_chain_id', '')})")
        self.changelog_view.setPlainText("\n".join(lines) or "（暂无记录）")

    def refresh_settings(self) -> None:
        s = load_settings()
        self.settings_view.setPlainText(
            f"Neo4j: {s.neo4j_uri} (db: {s.neo4j_database})\n"
            f"LLM: {s.llm_base_url or '(未配置，review 为人工模式)'} model={s.llm_model}\n"
            f"Hook 链触发上限: {s.hook_max_chain_hits}\n"
            f"任务认领超时: {s.task_claim_timeout_sec}s\n"
            f"changelog: {s.changelog_dir}\n"
            f"刷新间隔: {s.desktop_refresh_sec}s")


def main() -> None:
    app = QApplication(sys.argv)
    win = DesktopApp()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
