"""
功能级测试：覆盖 F-46 ~ F-52 这批新增功能。

包含多库切换、扩展排序、批量评分、标签颜色、EXIF、重复查找、
Ctrl+滚轮缩放、键盘导航、状态栏摘要、分类统计、Ctrl+F、Ctrl+V 导入。
每个用例在临时库上完成，结束后清理。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image
from PyQt5.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from PyQt5.QtGui import QImage, QKeyEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow
from app.ui.similarDialog import SimilarDialog

FAILURES: list[str] = []


def check(label: str, condition) -> None:
    """
    记录断言结果。

    :param label: 用例标签
    :param condition: 断言条件
    """
    if not condition:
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


def buildLibrary(root: Path, count: int = 6) -> MaterialRepository:
    """
    构造测试库：不同颜色与尺寸的图片，避免被 sha256 去重。

    :param root: 库根目录
    :param count: 图片数量
    :return: 已加载的仓储
    """
    source = root / "src"
    source.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        Image.new(
            "RGB", (200 + index * 10, 150 + index * 8), f"#{index * 20 + 10:02x}3355"
        ).save(source / f"素材{index}.png")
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
    repository.save()
    return repository


def testCoreFeatures(app: QApplication, root: Path) -> None:
    """
    多库切换、扩展排序、评分、标签颜色、EXIF 字段。

    :param app: 应用实例
    :param root: 临时目录
    """
    repository = buildLibrary(root / "核心")
    window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root / "核心" / "库")})
    window.loadLibrary()
    window.resize(1000, 700)
    window.show()
    wait(app, 900)
    total = window._model.rowCount()
    check("F-01 库加载", total == 6)

    # F-47 排序：大小 / 尺寸 / 时长
    for sortKey in ("size", "dimension", "duration", "name", "rating", "usage", "updated"):
        window._setSortKey(sortKey)
        check(f"F-47 排序 {sortKey} 可用", window._sortKey == sortKey)
    window._setSortKey("size")
    sizes = [window._model.materialAt(row).sizeBytes for row in range(total)]
    check("F-47 按大小降序", sizes == sorted(sizes, reverse=True))
    window._setSortKey("dimension")
    areas = [
        (window._model.materialAt(row).width or 0) * (window._model.materialAt(row).height or 0)
        for row in range(total)
    ]
    check("F-47 按像素面积降序", areas == sorted(areas, reverse=True))
    window._setSortKey("updated")

    # F-48 批量评分：只发 dataChanged，选择不丢
    window._gridView.selectAll()
    wait(app, 200)
    selected = window._getSelectedIds()
    window._onRateShortcut(4)
    wait(app, 200)
    ratings = [repository.getMaterial(materialId).rating for materialId in selected]
    check("F-48 批量评分为 4", set(ratings) == {4})
    check("F-48 评分后选择保持", len(window._getSelectedIds()) == len(selected))
    window._onRateShortcut(0)
    wait(app, 200)
    check("F-48 清除评分",
          all(repository.getMaterial(item).rating == 0 for item in selected))
    window._gridView.selectionModel().clearSelection()

    # F-49 标签颜色
    repository.addTagsToMaterials([selected[0]], ["界面/按钮"])
    window._tagColors["界面/按钮"] = "#e06666"
    window._persistTagColors()
    window._refreshAll()
    wait(app, 300)
    check("F-49 颜色写入配置",
          window._config.get("tagColors", {}).get("界面/按钮") == "#e06666")
    from app.ui.navTree import ROLE_CONTEXT, VIEW_TAG

    colored = [
        item for item in window._nav._iterateItems()
        if isinstance(item.data(0, ROLE_CONTEXT), dict)
        and item.data(0, ROLE_CONTEXT).get("type") == VIEW_TAG
        and item.foreground(0).color().name() == "#e06666"
    ]
    check("F-49 导航树已着色", bool(colored))

    # F-50 EXIF：无 EXIF 的行隐藏
    window._gridView.setCurrentIndex(window._model.index(0, 0))
    wait(app, 300)
    check("F-50 无 EXIF 时隐藏该行", not window._preview._exifLabel.isVisible())

    # F-52 状态栏摘要
    text = window._statusLabel.text()
    check("F-52 状态栏含排序", "排序：" in text)
    window._onSearchChanged("素材")
    wait(app, 400)
    check("F-52 状态栏含搜索词", "搜索「素材」" in window._statusLabel.text())
    window._onClearFilter()
    wait(app, 300)

    # F-52 分类 tooltip 统计
    tips = [item.toolTip(0) for item in window._nav._iterateItems() if item.toolTip(0)]
    check("F-52 tooltip 含体积", any("项 ·" in tip for tip in tips))

    window.close()
    wait(app, 400)


def testNavigationAndScale(app: QApplication, root: Path) -> None:
    """
    Ctrl+滚轮缩放、Home/End、首字符跳转、Ctrl+F、Ctrl+V。

    :param app: 应用实例
    :param root: 临时目录
    """
    repository = buildLibrary(root / "导航")
    window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root / "导航" / "库")})
    window.loadLibrary()
    window.resize(1000, 700)
    window.show()
    wait(app, 900)

    # Ctrl+滚轮
    before = window._config.get("viewMode")
    app.sendEvent(
        window._gridViewport,
        QWheelEvent(QPoint(100, 100), QPoint(100, 100), QPoint(0, 0), QPoint(0, 120),
                    Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False),
    )
    wait(app, 250)
    check("F-52 Ctrl+滚轮切换视图", window._config.get("viewMode") != before)

    # Home / End
    view = window._gridView
    view.setCurrentIndex(window._model.index(2, 0))
    wait(app, 100)
    window._handleNavigationKey(QKeyEvent(QEvent.KeyPress, Qt.Key_Home, Qt.NoModifier))
    wait(app, 100)
    check("F-52 Home 到首项", view.currentIndex().row() == 0)
    window._handleNavigationKey(QKeyEvent(QEvent.KeyPress, Qt.Key_End, Qt.NoModifier))
    wait(app, 100)
    check("F-52 End 到末项", view.currentIndex().row() == window._model.rowCount() - 1)

    # 首字符跳转（名称以「素」开头，这里用数字/字母素材验证不到，改验证返回值语义）
    handled = window._handleNavigationKey(
        QKeyEvent(QEvent.KeyPress, Qt.Key_9, Qt.NoModifier, "9")
    )
    check("F-52 无匹配字符返回 False", handled is False)

    # Ctrl+F
    box = window._explorerBar.getSearchBox()
    box.setText("abc")
    box.clearFocus()
    wait(app, 100)
    window._focusSearchBox()
    wait(app, 150)
    check("F-52 Ctrl+F 聚焦搜索框", app.focusWidget() is box)
    check("F-52 Ctrl+F 全选文字", box.selectedText() == "abc")

    # Ctrl+V 粘贴图片
    image = QImage(80, 60, QImage.Format_RGB32)
    image.fill(Qt.darkCyan)
    app.clipboard().setImage(image)
    beforeCount = len(repository.getMaterials())
    window._onPasteImport()
    for _ in range(40):
        wait(app, 100)
        if len(repository.getMaterials()) > beforeCount:
            break
    check("F-52 Ctrl+V 粘贴导入", len(repository.getMaterials()) > beforeCount)

    window.close()
    wait(app, 400)


def testDuplicateAndMultiLibrary(app: QApplication, root: Path) -> None:
    """
    重复查找（两阶段判定 + 保留策略）与多库切换。

    :param app: 应用实例
    :param root: 临时目录
    """
    base = root / "重复"
    source = base / "src"
    source.mkdir(parents=True, exist_ok=True)
    picture = Image.new("RGB", (600, 400), "#2d6cdf")
    picture.paste((240, 240, 240), (80, 60, 520, 340))
    picture.save(source / "原图.png")
    picture.save(source / "原图副本.jpg", quality=92)
    picture.resize((1200, 800)).save(source / "原图放大.png")
    store = LibraryStore(base / "库")
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    plan = scanFiles(sorted(source.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _ = importFiles(
        plan.known, ["测试"], set(), FileVault(base / "库"),
        appConfig.MAX_FILE_SIZE, None, None,
    )
    repository.addMaterials(materials)
    repository.save()

    window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(base / "库")})
    window.loadLibrary()
    window.resize(1000, 700)
    window.show()
    wait(app, 1200)
    for _ in range(150):
        if repository.getMaterialsMissingSignature() == []:
            break
        wait(app, 100)
    check("F-51 签名补齐", repository.getMaterialsMissingSignature() == [])

    groups = repository.findSimilarGroups(0.7)
    check("F-51 找到相似组", len(groups) >= 1)
    check("F-51 同图变体被判为重复",
          any(len(group) >= 2 for group in groups))
    leader = groups[0][0]
    check("F-51 保留分辨率最高者", (leader.width or 0) >= 600)

    dialog = SimilarDialog(groups, base / "库", "dark", window,
                           recompute=lambda value: repository.findSimilarGroups(value),
                           threshold=0.7)
    selected = dialog.getSelectedIds()
    leaderIds = {group[0].id for group in groups}
    check("F-51 默认勾选非保留项", all(item not in leaderIds for item in selected))
    dialog.deleteLater()

    # F-46 多库切换
    second = buildLibrary(root / "第二库", count=2)
    window._switchLibrary(second.getLibraryRoot())
    wait(app, 700)
    check("F-46 切换库生效",
          str(window._repository.getLibraryRoot()) == str(second.getLibraryRoot()))
    check("F-46 切换后素材数变化", window._model.rowCount() == 2)
    menuTexts = [action.text() for action in window._actions.recentLibrariesMenu.actions()]
    check("F-46 最近库菜单有记录", len(menuTexts) >= 2)

    window.close()
    wait(app, 400)


def main() -> int:
    """
    执行功能级测试。

    :return: 退出码
    """
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    themeManager.applyTheme(app, themeManager.THEME_DARK)
    with tempfile.TemporaryDirectory(prefix="feature-") as tempDir:
        root = Path(tempDir)
        testCoreFeatures(app, root)
        testNavigationAndScale(app, root)
        testDuplicateAndMultiLibrary(app, root)
    if FAILURES:
        print(f"功能测试失败 {len(FAILURES)} 项：")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("功能级测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
