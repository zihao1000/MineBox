"""
首选项对话框的回归测试。

覆盖：控件初值、取值映射、应用后配置与界面是否真的改变。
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
from PyQt5.QtWidgets import QApplication, QDialog

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow
from app.ui.preferencesDialog import SIZE_UNIT_MB, PreferencesDialog


def buildWindow(workspace: Path) -> tuple[MainWindow, MaterialRepository]:
    """
    构造带一条素材的测试窗口。

    :param workspace: 临时目录
    :return: (主窗口, 仓储)
    """
    sourceDir = workspace / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 240), "#d9534f").save(sourceDir / "图.png")

    libraryRoot = workspace / "库"
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    plan = scanFiles(sorted(sourceDir.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _result = importFiles(
        plan.known, ["视觉"], set(), FileVault(libraryRoot), appConfig.MAX_FILE_SIZE
    )
    repository.addMaterials(materials)
    repository.registerFolders([["视觉"], ["备用"]])
    repository.save()

    window = MainWindow(repository, {"libraryRoot": str(libraryRoot), "theme": "light"})
    window.loadLibrary()
    window.resize(1360, 860)
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.show()
    return window, repository


def makeDialog(window: MainWindow, repository: MaterialRepository) -> PreferencesDialog:
    """
    构造首选项对话框。

    :param window: 主窗口
    :param repository: 仓储
    :return: 对话框
    """
    return PreferencesDialog(
        window._config,
        repository.getFolders(),
        repository.getStatistics(),
        str(repository.getLibraryRoot()),
        window,
    )


def testDefaults(window: MainWindow, repository: MaterialRepository) -> None:
    """
    验证对话框初值与配置一致。

    :param window: 主窗口
    :param repository: 仓储
    """
    dialog = makeDialog(window, repository)
    values = dialog.getValues()
    assert values["theme"] == "light", values["theme"]
    assert values["thumbSize"] == 160, values["thumbSize"]
    assert values["fontSize"] == 9, values["fontSize"]
    assert values["volume"] == 70, values["volume"]
    assert values["maxFileSize"] == appConfig.MAX_FILE_SIZE, values["maxFileSize"]
    assert dialog._rootEdit.text() == str(repository.getLibraryRoot())
    assert "条素材" in dialog._usageLabel.text()
    dialog.deleteLater()
    print("首选项初值通过")


def testValueMapping(window: MainWindow, repository: MaterialRepository) -> None:
    """
    验证控件改动能正确映射为配置值。

    :param window: 主窗口
    :param repository: 仓储
    """
    dialog = makeDialog(window, repository)
    dialog._themeBox.setCurrentIndex(dialog._themeBox.findData("dark"))
    dialog._thumbBox.setCurrentIndex(dialog._thumbBox.findData(200))
    dialog._fontSizeBox.setValue(11)
    dialog._backupCountBox.setValue(5)
    dialog._maxSizeBox.setValue(300)
    dialog._volumeSlider.setValue(45)
    dialog._categoryBox.setCurrentIndex(1)
    expectedCategory = dialog._categoryBox.itemData(1)

    values = dialog.getValues()
    assert values["theme"] == "dark"
    assert values["thumbSize"] == 200
    assert values["fontSize"] == 11
    assert values["backupCount"] == 5
    assert values["maxFileSize"] == 300 * SIZE_UNIT_MB
    assert values["volume"] == 45
    assert values["defaultImportCategory"] == expectedCategory, values["defaultImportCategory"]

    dialog.restoreTheme()
    assert dialog.getValues()["theme"] == "light", "取消时应能把主题退回原值"
    dialog.deleteLater()
    print("首选项取值映射通过")


def testApply(window: MainWindow, repository: MaterialRepository) -> None:
    """
    验证应用后配置、缩略图尺寸与备份份数确实改变。

    :param window: 主窗口
    :param repository: 仓储
    """
    dialog = makeDialog(window, repository)
    dialog._thumbBox.setCurrentIndex(dialog._thumbBox.findData(120))
    dialog._backupCountBox.setValue(4)
    dialog._volumeSlider.setValue(30)
    dialog._fontSizeBox.setValue(10)

    window._applyPreferences(dialog.getValues())

    assert window._config["thumbSize"] == 120, window._config["thumbSize"]
    assert window._model.getIconSize().width() == 120, "缩略图图标尺寸未生效"
    assert window._config["backupCount"] == 4
    assert window._config["volume"] == 30
    assert window._config["fontSize"] == 10
    assert window._repository._store._backupCount == 4, "备份份数未下传到存储层"
    dialog.deleteLater()
    print("首选项应用通过：缩略图 120、备份 4 份、音量 30")


def testCancelRollback(window: MainWindow, repository: MaterialRepository) -> None:
    """
    验证「取消」的主题回滚规则。

    - 只看过主题没点应用：取消应回滚；
    - 点过应用：取消不得回滚，否则界面与已写入的配置会不一致。

    :param window: 主窗口
    :param repository: 仓储
    """
    dialog = makeDialog(window, repository)
    values = dialog.getValues()
    originalTheme = window._theme

    window._applyTheme("dark")
    assert window._theme == "dark"
    window._finishPreferences(False, False, originalTheme, values)
    assert window._theme == originalTheme, "未点应用时取消应回滚主题"

    window._applyTheme("dark")
    window._finishPreferences(False, True, originalTheme, values)
    assert window._theme == "dark", "点过应用后取消不得回滚主题"

    window._applyTheme(originalTheme)
    dialog.deleteLater()
    print("首选项取消回滚规则通过")


def testBackupRotation(workspace: Path) -> None:
    """
    验证备份份数限制真的生效。

    :param workspace: 临时目录
    """
    root = workspace / "备份库"
    store = LibraryStore(root, backupCount=3)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    repository.save()
    for _ in range(6):
        repository.markDirty()
        repository.save()

    backups = sorted(root.glob("library.backup-*.json"))
    assert len(backups) <= 3, f"备份应不超过 3 份，实际 {len(backups)}"
    print(f"备份轮转通过：保留 {len(backups)} 份")


def main() -> None:
    """依次执行全部用例。"""
    application = QApplication(sys.argv)
    assert application is not None
    application.setStyle("Fusion")
    themeManager.applyTheme(application, themeManager.THEME_LIGHT)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tempName:
        workspace = Path(tempName)
        window, repository = buildWindow(workspace / "主用例")
        try:
            testDefaults(window, repository)
            testValueMapping(window, repository)
            testApply(window, repository)
            testCancelRollback(window, repository)
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

        rotationWorkspace = workspace / "备份用例"
        rotationWorkspace.mkdir(parents=True, exist_ok=True)
        testBackupRotation(rotationWorkspace)

    assert QDialog is not None
    print("\n首选项测试全部通过")


if __name__ == "__main__":
    main()
