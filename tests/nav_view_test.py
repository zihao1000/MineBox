"""
快捷视图与标签的「互斥视图」回归测试。

核心语义：类型与标签是独立视图，不是叠加在文件夹上的筛选条件。
点「图片」应显示**全库**图片，而不是「当前文件夹里的图片」。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.pop("QT_QPA_PLATFORM", None)

from PIL import Image
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow
from app.ui.navTree import ROLE_CONTEXT, VIEW_ALL, VIEW_KIND, VIEW_TAG


def buildWorkspace(workspace: Path) -> tuple[MainWindow, MaterialRepository]:
    """
    构造两文件夹、两张图一个视频、一个公共标签的测试库。

    :param workspace: 临时目录
    :return: (主窗口, 仓储)
    """
    sourceDir = workspace / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 240), "#d9534f").save(sourceDir / "海报A.png")
    Image.new("RGB", (320, 240), "#5bc0de").save(sourceDir / "海报B.png")
    (sourceDir / "工具.py").write_text("print('hi')", encoding="utf-8")

    libraryRoot = workspace / "库"
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()

    plan = scanFiles(sorted(sourceDir.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _result = importFiles(
        plan.known, ["项目A"], set(), FileVault(libraryRoot), appConfig.MAX_FILE_SIZE
    )
    repository.addMaterials(materials)
    repository.registerFolders([["项目A"], ["项目B"]])

    imageA = next(item for item in materials if "A" in item.name)
    imageB = next(item for item in materials if "B" in item.name)
    imageB.categoryPath = ["项目B"]
    text = next(item for item in materials if item.kind == appConfig.KIND_CODE)
    text.categoryPath = ["项目A"]

    repository.addTagsToMaterials([imageA.id, imageB.id], ["主视觉"])
    repository.save()

    window = MainWindow(repository, {"libraryRoot": str(libraryRoot), "theme": "light"})
    window.loadLibrary()
    window.resize(1360, 860)
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.show()
    return window, repository


def findItem(window: MainWindow, viewType: str, payload):
    """
    在导航树里找到指定上下文的条目。

    :param window: 主窗口
    :param viewType: 视图类型
    :param payload: 类型标识或标签名
    :return: 条目；未找到返回 None
    """
    for item in window._nav._iterateItems():
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict) or context.get("type") != viewType:
            continue
        key = "payload" if viewType in (VIEW_KIND, VIEW_TAG) else "path"
        if context.get(key) == payload:
            return item
    return None


def clickItem(window: MainWindow, item) -> None:
    """
    模拟点击导航节点。

    :param window: 主窗口
    :param item: 条目
    """
    window._nav._onItemClicked(item, 0)
    QApplication.processEvents()


def testFolderThenKind(window: MainWindow) -> None:
    """
    先进文件夹、再点类型，应看到全库该类型而非文件夹内的。

    :param window: 主窗口
    """
    folderItem = findItem(window, "folder", ["项目A"])
    assert folderItem is not None, "未找到项目A节点"
    clickItem(window, folderItem)
    folderCount = window._model.rowCount()
    assert folderCount == 2, f"项目A 应有 2 条，实际 {folderCount}"

    kindItem = findItem(window, VIEW_KIND, appConfig.KIND_IMAGE)
    assert kindItem is not None, "未找到「图片」节点"
    clickItem(window, kindItem)

    names = [
        window._model.materialAt(row).name for row in range(window._model.rowCount())
    ]
    assert len(names) == 2, f"图片视图应有全库 2 张图，实际 {len(names)}：{names}"
    assert any("A" in name for name in names) and any("B" in name for name in names), (
        f"应同时包含项目A与项目B的图片：{names}"
    )
    assert window._viewMode == (VIEW_KIND, appConfig.KIND_IMAGE), window._viewMode
    print(f"类型视图通过：文件夹内 2 条 → 图片视图 {len(names)} 条（跨文件夹）")


def testKindNotCheckable(window: MainWindow) -> None:
    """
    类型节点不应再是复选框。

    :param window: 主窗口
    """
    kindItem = findItem(window, VIEW_KIND, appConfig.KIND_VIDEO)
    assert kindItem is not None
    assert not (kindItem.flags() & Qt.ItemIsUserCheckable), "类型节点不应带复选框"
    print("类型节点已改为纯视图项")


def testTagView(window: MainWindow) -> None:
    """
    点标签应显示全库该标签的素材。

    :param window: 主窗口
    """
    tagItem = findItem(window, VIEW_TAG, "主视觉")
    assert tagItem is not None, "未找到标签节点"
    clickItem(window, tagItem)

    names = [
        window._model.materialAt(row).name for row in range(window._model.rowCount())
    ]
    assert len(names) == 2, f"标签视图应有 2 条，实际 {len(names)}：{names}"
    assert window._viewMode == (VIEW_TAG, "主视觉"), window._viewMode
    print(f"标签视图通过：{len(names)} 条，含两个文件夹的素材")


def testSearchStacksOnKind(window: MainWindow) -> None:
    """
    类型视图下搜索仍应生效。

    :param window: 主窗口
    """
    kindItem = findItem(window, VIEW_KIND, appConfig.KIND_IMAGE)
    clickItem(window, kindItem)
    window._searchEdit.setText("海报B")
    QApplication.processEvents()
    window._applyFilter()
    names = [
        window._model.materialAt(row).name for row in range(window._model.rowCount())
    ]
    assert len(names) == 1 and "B" in names[0], f"搜索未叠加：{names}"
    window._searchEdit.setText("")
    window._applyFilter()
    print("搜索叠加上通过：图片视图内搜索命中 1 条")


def testMenuSync(window: MainWindow) -> None:
    """
    导航切换后，「视图」菜单的单选项应同步。

    :param window: 主窗口
    """
    kindItem = findItem(window, VIEW_KIND, appConfig.KIND_AUDIO)
    clickItem(window, kindItem)
    actions = window._actions
    checkedKinds = [
        str(action.data()) for action in actions.kindActions if action.isChecked()
    ]
    assert checkedKinds == [appConfig.KIND_AUDIO], f"菜单勾选未同步：{checkedKinds}"
    assert not actions.kindAll.isChecked(), "「显示全部素材」不应同时勾选"

    allItem = findItem(window, VIEW_ALL, None)
    clickItem(window, allItem)
    assert actions.kindAll.isChecked(), "回到全部素材后应勾选「显示全部素材」"
    assert not any(action.isChecked() for action in actions.kindActions), "类型项应全部取消"
    print("菜单同步通过：导航切换与视图菜单单选项一致")


def testTagRenameFollowsView(window: MainWindow, repository: MaterialRepository) -> None:
    """
    标签重命名后，当前标签视图应跟着换到新名字。

    :param window: 主窗口
    :param repository: 仓储
    """
    tagItem = findItem(window, VIEW_TAG, "主视觉")
    clickItem(window, tagItem)
    assert window._viewMode == (VIEW_TAG, "主视觉")

    repository.renameTag("主视觉", "视觉主图")
    window._retargetTagView("主视觉", "视觉主图")
    assert window._viewMode == (VIEW_TAG, "视觉主图"), window._viewMode
    print("标签重命名跟随通过：视图已切到新标签名")


def testRestoreView(window: MainWindow, repository: MaterialRepository) -> None:
    """
    重启后应恢复上次的类型视图。

    :param window: 主窗口
    :param repository: 仓储
    """
    config = dict(window._config)
    config["lastView"] = {"type": VIEW_KIND, "payload": appConfig.KIND_IMAGE}
    restored = MainWindow(repository, config)
    restored.loadLibrary()
    try:
        assert restored._viewMode == (VIEW_KIND, appConfig.KIND_IMAGE), restored._viewMode
        assert restored._model.rowCount() == 2, f"应显示全库 2 张图，实际 {restored._model.rowCount()}"
        print("视图恢复通过：重启后仍停在图片视图")
    finally:
        restored.close()
        restored.deleteLater()
        QApplication.processEvents()


def main() -> None:
    """依次执行全部用例。"""
    application = QApplication(sys.argv)
    assert application is not None
    application.setStyle("Fusion")
    themeManager.applyTheme(application, themeManager.THEME_LIGHT)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tempName:
        window, repository = buildWorkspace(Path(tempName))
        try:
            testFolderThenKind(window)
            testKindNotCheckable(window)
            testTagView(window)
            testSearchStacksOnKind(window)
            testMenuSync(window)
            testTagRenameFollowsView(window, repository)
            testRestoreView(window, repository)
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

    print("\n快捷视图与标签测试全部通过")


if __name__ == "__main__":
    main()
