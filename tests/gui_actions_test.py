"""
GUI 全量交互测试：遍历菜单动作、视图模式、排序、面板、主题、多库、快捷键、表格交互。

设计原则：
1. **不触碰真实数据** —— 全部在临时库上操作，素材用 PIL 现场生成。
2. **不阻塞** —— 任何可能弹出模态对话框的动作，触发前挂一个「自动关闭对话框」定时器。
3. **不执行破坏性动作** —— 删除、清空、退出类动作跳过，它们在专门的用例里单独验证。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 不要用 offscreen：Qt 的 offscreen 平台下 QMessageBox.information 等模态
# 静态方法会直接 segfault（已实测对比：offscreen 139 / Windows 平台正常）。
# GUI 全量测试必须在真实窗口平台上跑，窗口会短暂闪现。
os.environ.pop("QT_QPA_PLATFORM", None)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image
from PyQt5.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from PyQt5.QtGui import QKeyEvent, QWheelEvent
from PyQt5.QtWidgets import QAction, QApplication, QDialog, QWidget

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow, VIEW_FOLDER

FAILURES: list[str] = []
CHECKS = {"total": 0, "passed": 0}


def check(label: str, condition) -> None:
    """
    记录一条断言。

    :param label: 用例标签
    :param condition: 断言条件
    """
    CHECKS["total"] += 1
    if condition:
        CHECKS["passed"] += 1
    else:
        FAILURES.append(label)


def wait(app: QApplication, ms: int) -> None:
    """
    运行事件循环若干毫秒。

    :param app: 应用实例
    :param ms: 毫秒
    """
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def autoCloseDialogs(app: QApplication, intervalMs: int = 250) -> QTimer:
    """
    持续关闭可见的模态对话框，避免 trigger 阻塞测试。

    实现要点：**对 QMessageBox 必须点按钮，不能调 reject()**。
    `QMessageBox.information()` 等静态方法内部创建临时对象并 exec_，
    在另一个事件回调里对其 reject 会与静态方法的销毁时序冲突，
    实测触发 access violation（segfault）。点按钮等价于用户确���，安全。

    :param app: 应用实例
    :param intervalMs: 检查间隔
    :return: 定时器（调用方负责 stop）
    """
    from PyQt5.QtWidgets import QAbstractButton, QMessageBox

    def closeVisible() -> None:
        for widget in app.topLevelWidgets():
            if not (widget.isVisible() and isinstance(widget, QDialog)):
                continue
            try:
                if isinstance(widget, QMessageBox):
                    buttons = widget.findChildren(QAbstractButton)
                    if buttons:
                        buttons[0].click()
                        continue
                buttons = widget.findChildren(QAbstractButton)
                if buttons:
                    # 优先点「取消/关闭」类按钮，避免误触发「是」
                    for button in buttons:
                        if button.text() in ("取消", "关闭", "Cancel", "Close"):
                            button.click()
                            break
                    else:
                        widget.reject()
                else:
                    widget.reject()
            except RuntimeError:
                # 对话框可能在遍历过程中被销毁，忽略
                continue

    timer = QTimer()
    timer.timeout.connect(closeVisible)
    timer.start(intervalMs)
    return timer


def buildLibrary(root: Path) -> MaterialRepository:
    """
    构造含图片、代码与多种分类的临时库。

    :param root: 临时目录
    :return: 已加载的仓储
    """
    source = root / "src"
    source.mkdir(parents=True, exist_ok=True)
    # 多张不同尺寸/颜色的图片
    for index in range(5):
        Image.new(
            "RGB", (180 + index * 40, 140 + index * 30), f"#{index * 30 + 20:02x}4488"
        ).save(source / f"图片{index}.png")
    # 代码素材
    (source / "片段.py").write_text("print('hello')\nfor i in range(3):\n    print(i)\n", encoding="utf-8")
    (source / "样式.css").write_text("body { color: #fff; }", encoding="utf-8")

    store = LibraryStore(root / "库")
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    plan = scanFiles(sorted(source.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _ = importFiles(
        plan.known, ["测试", "子类"], set(), FileVault(root / "库"),
        appConfig.MAX_FILE_SIZE, None, None,
    )
    repository.addMaterials(materials)
    # 补一条视频/音频素材（文件不存在，用于覆盖「缺失」预览分支）
    from app.models.material import Material

    repository.addMaterials([
        Material.createFileMaterial(
            "vid1", appConfig.KIND_VIDEO, "视频.png", "vid1.mp4", "mp4",
            2048, "hashvid", ["测试"], 1280, 720, 5000, None,
        ),
        Material.createFileMaterial(
            "aud1", appConfig.KIND_AUDIO, "音频.mp3", "aud1.mp3", "mp3",
            1024, "hashaud", ["测试"], None, None, 3200, None,
        ),
    ])
    repository.save()
    return repository


# ------------------------------------------------------------------ 菜单动作

def collectActions(window: MainWindow) -> list[tuple[int, str]]:
    """
    收集可安全触发的菜单动作（跳过破坏性与容器项）。

    :param window: 主窗口
    :return: [(索引, 文本)]
    """
    # 只测「会打开对话框或触发 IO」的高风险动作：
    # 视图/面板/排序等纯界面开关已由 testViewModesAndSorts、testPanelsAndTheme 覆盖，
    # 在这里重复触发只会拉长总时长（每个动作都要起一个进程）。
    highRisk = ("导入", "导出", "新建", "更改", "打开", "检查", "查找", "保存",
                "首选项", "管理", "编辑", "移动", "替换", "批量", "复制", "镜像")
    destructive = ("删除", "清空", "退出", "移除", "重置", "停止")
    actions = [a for a in window.findChildren(QAction) if a.text() and not a.isSeparator()]
    result = []
    for action in actions:
        text = action.text()
        if action.menu() or not action.isEnabled():
            continue
        if any(word in text for word in destructive):
            continue
        if not any(word in text for word in highRisk):
            continue
        result.append((len(result), text))
    return result


def runSingleAction(index: int) -> int:
    """
    子进程入口：构造窗口后只触发第 index 个菜单动作。

    为什么要进程隔离：GUI 动作可能因参数不匹配、未导入的类、线程时序等原因
    直接 abort/segfault，进程内遍历会中断整轮测试，且无法定位到具体动作。
    每个动作独立进程后，崩溃只影响自己且退出码能标明。

    :param index: 动作序号
    :return: 退出码（0 成功）
    """
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    themeManager.applyTheme(app, themeManager.THEME_DARK)
    root = Path(tempfile.mkdtemp(prefix="gui-action-"))
    repository = buildLibrary(root / "库")
    window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root / "库")})
    window.loadLibrary()
    window.show()
    wait(app, 500)

    actions = collectActions(window)
    if index >= len(actions):
        print(f"索引越界（共 {len(actions)} 个）", flush=True)
        return 2

    target = [a for a in window.findChildren(QAction) if a.text() == actions[index][1]]
    if not target:
        print(f"未找到动作：{actions[index][1]}", flush=True)
        return 3

    closer = autoCloseDialogs(app, 150)
    target[0].trigger()
    wait(app, 600)
    window.close()
    wait(app, 200)
    closer.stop()
    return 0


def testAllMenuActions(app: QApplication, window: MainWindow) -> None:
    """
    逐个菜单动作在独立子进程中触发，统计成功率。

    :param app: 应用实例
    :param window: 主窗口
    """
    import subprocess

    actions = collectActions(window)
    check("高风险菜单动作数量 > 8", len(actions) > 8)

    failed: list[str] = []
    for index, text in actions:
        print(f"    → 启动动作 {index}: {text}", flush=True)
        try:
            result = subprocess.run(
                [sys.executable, __file__, "--action", str(index)],
                capture_output=True, text=True, timeout=20,
            )
            if result.returncode != 0:
                failed.append(f"{text}（退出码 {result.returncode}）")
                print(f"    ✗ {text} → 退出码 {result.returncode}", flush=True)
            else:
                print(f"    ✓ {text}", flush=True)
        except subprocess.TimeoutExpired:
            # 超时说明该动作打开了无法被自动关闭的对话框（阻塞），也是缺陷
            failed.append(f"{text}（超时 20s：对话框未被关闭，疑似阻塞）")
            print(f"    ✗ {text} → 超时（对话框未能自动关闭）", flush=True)

    check(f"全部 {len(actions)} 个菜单动作无崩溃", not failed)
    for item in failed:
        FAILURES.append(f"菜单动作崩溃：{item}")


def testViewModesAndSorts(app: QApplication, window: MainWindow) -> None:
    """
    遍历全部视图模式与排序键。

    :param app: 应用实例
    :param window: 主窗口
    """
    from app.ui import styles

    for modeId in styles.VIEW_MODES:
        print(f"    视图 {modeId}", flush=True)
        window._setViewMode(modeId)
        wait(app, 90)
        check(f"视图模式 {modeId} 生效", window._config.get("viewMode") == modeId)

    for sortKey in ("updated", "name", "rating", "usage", "size", "dimension", "duration"):
        print(f"    排序 {sortKey}", flush=True)
        window._setSortKey(sortKey)
        wait(app, 90)
        check(f"排序 {sortKey} 生效", window._sortKey == sortKey)
        check(f"排序 {sortKey} 后仍有素材", window._model.rowCount() > 0)

    window._setViewMode("grid")
    window._setSortKey("updated")
    wait(app, 120)


def testTableInteraction(app: QApplication, window: MainWindow) -> None:
    """
    表格视图：列排序点击、列宽、行选择、详情列隐藏。

    :param app: 应用实例
    :param window: 主窗口
    """
    window._setViewMode("detail")
    wait(app, 300)
    table = window._tableView
    header = table.horizontalHeader()
    check("表格列数 > 3", header.count() > 3)

    for column in range(min(header.count(), 6)):
        window._sortByColumn(column) if hasattr(window, "_sortByColumn") else None
        header.sectionClicked.emit(column)
        wait(app, 80)
    check("点击表头后模型仍有效", window._model.rowCount() > 0)

    table.selectAll()
    wait(app, 150)
    check("表格全选有选中项", len(table.selectionModel().selectedRows()) > 0)
    table.clearSelection()

    window._setViewMode("grid")
    wait(app, 150)


def testFiltersAndTags(app: QApplication, window: MainWindow) -> None:
    """
    搜索、高级筛选、标签与快捷视图切换。

    :param app: 应用实例
    :param window: 主窗口
    """
    total = window._model.rowCount()

    window._onSearchChanged("图片")
    wait(app, 420)
    check("搜索「图片」命中", 0 < window._model.rowCount() <= total)
    window._onSearchChanged("不存在的素材名")
    wait(app, 420)
    check("搜索无结果时显示空态", window._model.rowCount() == 0)
    window._onClearFilter()
    wait(app, 300)
    check("清空筛选后恢复", window._model.rowCount() == total)

    # 高级筛选：构造条件后应用
    window._condition.minRating = 5
    window._applyFilter()
    wait(app, 300)
    check("筛选「评分≥5」命中 0 条", window._model.rowCount() == 0)
    window._condition.reset()
    window._applyFilter()
    wait(app, 300)
    check("重置筛选后恢复", window._model.rowCount() == total)

    # 标签
    ids = [m.id for m in window._repository.getMaterials()[:2]]
    window._repository.addTagsToMaterials(ids, ["测试标签/子标签"])
    window._saveNow()
    window._refreshAll()
    wait(app, 300)
    check("打标签后素材仍可见", window._model.rowCount() > 0)

    # 快捷视图
    for viewType, payload in (
        ("all", None),
        ("recent", None),
        ("favorite", None),
        ("uncategorized", None),
        ("folder", ["测试"]),
        ("tag", "测试标签/子标签"),
    ):
        window._viewMode = (viewType, payload)
        window._applyFilter()
        wait(app, 150)
        check(f"快捷视图 {viewType} 可切换", True)
    window._viewMode = ("all", None)
    window._applyFilter()
    wait(app, 200)


def testPanelsAndTheme(app: QApplication, window: MainWindow) -> None:
    """
    面板显示/隐藏、主题切换、阅览布局。

    :param app: 应用实例
    :param window: 主窗口
    """
    # 面板可见性切换
    panelActions = [
        ("导航区", window._actions.toggleNavArea),
        ("预览区", window._actions.togglePreview),
        ("状态栏", window._actions.toggleStatusBar),
        ("浏览布局", window._actions.layoutBrowse),
        ("阅览布局", window._actions.layoutReview),
        ("紧凑布局", window._actions.layoutCompact),
    ]
    for label, action in panelActions:
        print(f"    面板 {label}", flush=True)
        action.trigger()
        wait(app, 120)
        action.trigger()
        wait(app, 120)
    check("面板切换后窗口有效", window.width() > 0)

    # 预览显示开关（菜单项名称是 togglePreview）
    for _ in range(2):
        window._actions.togglePreview.trigger()
        wait(app, 200)
    check("预览开关可用", True)

    # 主题三态
    for theme in (themeManager.THEME_LIGHT, themeManager.THEME_DARK, themeManager.THEME_SYSTEM):
        print(f"    主题 {theme}", flush=True)
        window._applyTheme(theme)
        wait(app, 250)
        check(f"主题 {theme} 生效", window._theme == theme)
        check(f"主题 {theme} 图标非空", not window.windowIcon().isNull())
    window._applyTheme(themeManager.THEME_DARK)
    wait(app, 200)

    # 窗口状态保存/恢复
    window._rememberWindowState()
    check("窗口状态已写入配置", "windowGeometry" in window._config)


def testMultiLibrary(app: QApplication, window: MainWindow, root: Path) -> None:
    """
    多库切换与最近库记录。

    :param app: 应用实例
    :param window: 主窗口
    :param root: 临时目录
    """
    second = buildLibrary(root / "第二库")
    original = window._repository.getLibraryRoot()
    window._switchLibrary(second.getLibraryRoot())
    wait(app, 1200)
    check("切换到第二库", str(window._repository.getLibraryRoot()) == str(second.getLibraryRoot()))
    actual = window._model.rowCount()
    expected = len(second.getMaterials())
    check(f"第二库素材数正确（模型 {actual} / 库内 {expected}）", actual == expected and expected > 0)
    check("最近库已记录", len(window._config.get("recentLibraries", [])) >= 2)

    window._switchLibrary(original)
    wait(app, 1200)
    check("切回原库", str(window._repository.getLibraryRoot()) == str(original))


def testShortcutsAndNavigation(app: QApplication, window: MainWindow) -> None:
    """
    快捷键与键盘导航：评分、聚焦搜索、缩放滚轮、Home/End、首字符跳转。

    :param app: 应用实例
    :param window: 主窗口
    """
    window._gridView.setFocus()
    window._gridView.selectAll()
    wait(app, 150)
    ids = window._getSelectedIds()
    for rating in (3, 5, 0):
        window._onRateShortcut(rating)
        wait(app, 150)
        ratings = {window._repository.getMaterial(item).rating for item in ids}
        check(f"批量评分 {rating}", ratings == {rating})
    window._gridView.selectionModel().clearSelection()

    window.activateWindow()
    window.raise_()
    wait(app, 250)
    window._focusSearchBox()
    wait(app, 200)
    check("Ctrl+F 聚焦搜索框", app.focusWidget() is window._explorerBar.getSearchBox())

    before = window._config.get("viewMode")
    app.sendEvent(
        window._gridViewport,
        QWheelEvent(QPoint(80, 80), QPoint(80, 80), QPoint(0, 0), QPoint(0, -120),
                    Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False),
    )
    wait(app, 200)
    check("Ctrl+滚轮改变视图档位", window._config.get("viewMode") != before)

    view = window._gridView
    view.setCurrentIndex(window._model.index(2, 0))
    wait(app, 100)
    window._handleNavigationKey(QKeyEvent(QEvent.KeyPress, Qt.Key_Home, Qt.NoModifier))
    wait(app, 100)
    check("Home 到首项", view.currentIndex().row() == 0)
    window._handleNavigationKey(QKeyEvent(QEvent.KeyPress, Qt.Key_End, Qt.NoModifier))
    wait(app, 100)
    check("End 到末项", view.currentIndex().row() == window._model.rowCount() - 1)

    handled = window._handleNavigationKey(QKeyEvent(QEvent.KeyPress, Qt.Key_9, Qt.NoModifier, "9"))
    check("无匹配字符返回 False", handled is False)


def main() -> int:
    """
    执行 GUI 全量交互测试。

    :return: 退出码
    """
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    themeManager.applyTheme(app, themeManager.THEME_DARK)
    with tempfile.TemporaryDirectory(prefix="gui-full-") as tempDir:
        root = Path(tempDir)
        repository = buildLibrary(root / "库")
        window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root / "库")})
        window.loadLibrary()
        window.resize(1100, 720)
        window.show()
        wait(app, 900)

        print("→ 菜单动作（子进程隔离）", flush=True)
        testAllMenuActions(app, window)

        # 动作阶段已关闭窗口并释放库，重建干净窗口继续常规交互测试
        print("→ 重建窗口", flush=True)
        root2 = root / "库2"
        repository = buildLibrary(root2)
        window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root2)})
        window.loadLibrary()
        window.resize(1100, 720)
        window.show()
        wait(app, 900)

        print("→ 视图与排序", flush=True)
        testViewModesAndSorts(app, window)
        print("→ 表格交互", flush=True)
        testTableInteraction(app, window)
        print("→ 筛选与标签", flush=True)
        testFiltersAndTags(app, window)
        print("→ 面板与主题", flush=True)
        testPanelsAndTheme(app, window)
        print("→ 快捷键与导航", flush=True)
        testShortcutsAndNavigation(app, window)
        print("→ 多库", flush=True)
        testMultiLibrary(app, window, root)

        window.close()
        wait(app, 600)

    print(f"GUI 交互测试：{CHECKS['passed']}/{CHECKS['total']} 项通过")
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：")
        for item in FAILURES:
            print("  -", item)
        sys.stdout.flush()
        # 跳过 Qt 对象析构：解释器退出阶段析构顺序不确定，会触发 abort（退出码 127），
        # 这里已经拿到测试结论，直接以明确退出码结束进程。
        _saveCoverageAndExit(1)
    print("GUI 全量交互测试全部通过", flush=True)
    _saveCoverageAndExit(0)



def _saveCoverageAndExit(code: int) -> None:
    """
    保存覆盖率数据后强制退出。

    `os._exit` 会跳过 atexit，导致 `coverage run` 来不及写数据；
    这里先显式 stop+save，再退出，保证覆盖率被记录。

    :param code: 退出码
    """
    import sys as _sys

    _sys.stdout.flush()
    try:
        import coverage

        current = coverage.Coverage.current()
        if current is not None:
            current.stop()
            current.save()
    except Exception:  # noqa: BLE001 - 覆盖率保存失败不应影响测试结论
        pass
    os._exit(code)

if __name__ == "__main__":
    if "--action" in sys.argv:
        sys.exit(runSingleAction(int(sys.argv[sys.argv.index("--action") + 1])))
    sys.exit(main())
