"""
跨模块接口契约测试：检查主窗口调用的协作模块方法真实存在。

动机：`mainWindow` 会调用 `previewPanel` / `materialModel` / `navTree` /
`repository` 的方法，但这些调用**只在运行时才会暴露缺失**——点一下菜单
才会 AttributeError，而 PyQt 槽内异常会直接 abort 进程，无任何提示。
本次就靠这个思路抓到 `PreviewPanel.stopPlayback` 缺失的崩溃级 bug。

做法：用 AST 静态扫描 `mainWindow.py` 里的 `self._xxx.method` 调用，
与目标类的方法定义比对；信号（pyqtSignal）与 Qt 基类继承方法走白名单。
"""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Qt 基类提供的方法与信号，不在模块类里定义
QT_BASE_METHODS = {
    "setVisible", "isVisible", "setEnabled", "isEnabled", "setStyleSheet",
    "setParent", "parent", "update", "repaint", "size", "width", "height",
    "show", "hide", "close", "deleteLater", "setFocus", "setToolTip",
    "index", "rowCount", "columnCount", "data", "setModel", "model",
    "selectionModel", "viewport", "setCurrentIndex", "currentIndex",
    "visualRect", "setIconSize", "iconSize", "clearSelection", "selectAll",
    "setData", "expandAll", "collapseAll", "currentItem", "setCurrentItem",
    "topLevelItemCount", "topLevelItem", "takeTopLevelItem",
}
SIGNAL_NAMES = {
    "copyRequested", "copyFileRequested", "revealRequested", "coverRequested",
    "ratingChanged", "durationKnown", "positionRemembered", "playbackRateChanged",
    "volumeChanged", "playbackFailed", "searchChanged", "navSelectionChanged",
    "materialsDropped", "filesDropped", "folderDropped", "dropTargetChanged",
    "applied",
}


def methodsOf(path: Path, className: str) -> set[str]:
    """
    提取某个类直接定义的方法名与信号名。

    :param path: 文件路径
    :param className: 类名
    :return: 名称集合
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == className:
            for child in node.body:
                if isinstance(child, ast.FunctionDef):
                    names.add(child.name)
                elif isinstance(child, ast.Assign):
                    for target in child.targets:
                        if isinstance(target, ast.Name):
                            names.add(target.id)
    return names


def collectCalls(tree: ast.AST, attribute: str) -> set[str]:
    """
    收集 `self.<attribute>.<method>` 形式的调用名。

    :param tree: 语法树
    :param attribute: 成员名（如 `_preview`）
    :return: 被调用的方法名集合
    """
    calls: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        owner = node.value
        if (
            isinstance(owner, ast.Attribute)
            and isinstance(owner.value, ast.Name)
            and owner.value.id == "self"
            and owner.attr == attribute
        ):
            calls.add(node.attr)
    return calls


def main() -> int:
    """
    执行契约检查。

    :return: 退出码，0 表示无缺失
    """
    uiDir = PROJECT_ROOT / "app" / "ui"
    mainWindowPath = uiDir / "mainWindow.py"
    tree = ast.parse(mainWindowPath.read_text(encoding="utf-8"))

    targets = {
        "_preview": methodsOf(uiDir / "previewPanel.py", "PreviewPanel"),
        "_model": methodsOf(uiDir / "materialModel.py", "MaterialModel"),
        "_nav": methodsOf(uiDir / "navTree.py", "NavTree"),
        "_repository": methodsOf(PROJECT_ROOT / "app" / "core" / "repository.py",
                                 "MaterialRepository"),
    }

    failures: list[str] = []
    for attribute, known in targets.items():
        missing = {
            name for name in collectCalls(tree, attribute)
            if name not in known
            and name not in QT_BASE_METHODS
            and name not in SIGNAL_NAMES
        }
        if missing:
            failures.append(f"{attribute}: {sorted(missing)}")
            print(f"缺失 {attribute} → {sorted(missing)}")
        else:
            print(f"{attribute}: 全部存在（{len(collectCalls(tree, attribute))} 处调用）")

    if failures:
        print("\n接口契约检查失败")
        return 1
    print("\n接口契约测试通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
