"""
界面事件循环冒烟：真正跑一次事件循环，暴露绘制阶段的异常。

离屏渲染下 800ms 内完成一次完整绘制与重绘，若 `data()`、委托或预览区
在绘制期抛错，会在标准错误中显现。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PyQt5.QtCore import QTimer  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

import app.config as appConfig  # noqa: E402
from app.core.importer import importFiles, scanFiles  # noqa: E402
from app.core.repository import MaterialRepository  # noqa: E402
from app.storage.fileVault import FileVault  # noqa: E402
from app.storage.libraryStore import LibraryStore  # noqa: E402
from app.ui import themeManager  # noqa: E402
from app.ui.mainWindow import MainWindow  # noqa: E402

RUN_MS = 800


def prepareLibrary(libraryRoot: Path, sourceDir: Path) -> None:
    """
    准备一个含图片与代码的临时素材库。

    :param libraryRoot: 库目录
    :param sourceDir: 源文件目录
    """
    from PIL import Image

    imagePath = sourceDir / "样例.png"
    Image.new("RGB", (640, 480), (40, 120, 200)).save(imagePath)
    codePath = sourceDir / "样例.py"
    codePath.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    plan = scanFiles([imagePath, codePath], appConfig.MAX_FILE_SIZE)
    materials, _ = importFiles(
        files=plan.known,
        categoryPath=["演示"],
        existingHashes=set(),
        vault=FileVault(libraryRoot),
        maxFileSize=appConfig.MAX_FILE_SIZE,
    )
    repository.addMaterials(materials)
    repository.save()


def main() -> int:
    """
    在事件循环中跑一段时间后退出。

    :return: 退出码
    """
    application = QApplication(sys.argv)
    application.setStyle("Fusion")

    with tempfile.TemporaryDirectory() as tempName:
        workspace = Path(tempName)
        libraryRoot = workspace / "库"
        sourceDir = workspace / "素材"
        sourceDir.mkdir(parents=True, exist_ok=True)
        prepareLibrary(libraryRoot, sourceDir)

        themeManager.applyTheme(application, themeManager.THEME_DARK)
        repository = MaterialRepository(LibraryStore(libraryRoot))
        config = {"theme": themeManager.THEME_DARK, "libraryRoot": str(libraryRoot)}
        window = MainWindow(repository, config)
        window.loadLibrary()
        window.show()

        QTimer.singleShot(RUN_MS, application.quit)
        exitCode = application.exec_()
        window.close()

    print("事件循环运行结束，退出码：", exitCode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
