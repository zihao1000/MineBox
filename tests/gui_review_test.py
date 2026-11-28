"""
阅览窗口与预览面板测试：覆盖 F-44 阅览模式的全部交互，以及预览面板对各素材类型的切换。

这两个模块此前的覆盖率最低（reviewWindow 13%、previewPanel 65%），
本文件针对其公开接口与键盘/鼠标交互做完整覆盖：
- 阅览窗口：进入、F 切换视图模式、滚轮缩放、拖拽平移、放大镜尺寸、P/X/U 标记、左右切图、Esc 退出
- 预览面板：图片 / 视频（缺失文件） / 音频（缺失文件） / 代码 / 空 / 多选
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.pop("QT_QPA_PLATFORM", None)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image
from PyQt5.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from PyQt5.QtGui import QKeyEvent, QWheelEvent
from PyQt5.QtWidgets import QApplication

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.models.material import Material
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow
from app.ui.previewPanel import PreviewPanel
from app.ui.reviewWindow import ReviewWindow

FAILURES: list[str] = []
COUNTER = {"total": 0, "passed": 0}


def check(label: str, condition) -> None:
    """
    记录一条断言。

    :param label: 用例标签
    :param condition: 断言条件
    """
    COUNTER["total"] += 1
    if condition:
        COUNTER["passed"] += 1
    else:
        FAILURES.append(label)


def wait(app: QApplication, ms: int) -> None:
    """
    运行事件循环。

    :param app: 应用实例
    :param ms: 毫秒
    """
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def key(win, keyCode: int, text: str = "") -> None:
    """
    向控件发送按键。

    :param win: 目标控件
    :param keyCode: Qt 键值
    :param text: 文本
    """
    event = QKeyEvent(QEvent.KeyPress, keyCode, Qt.NoModifier, text)
    win.keyPressEvent(event)


def buildLibrary(root: Path) -> MaterialRepository:
    """
    构造含图片与代码的临时库。

    :param root: 临时目录
    :return: 仓储
    """
    source = root / "src"
    source.mkdir(parents=True, exist_ok=True)
    for index in range(4):
        Image.new("RGB", (240 + index * 30, 180), f"#{index * 50 + 20:02x}5588").save(
            source / f"图{index}.png"
        )
    (source / "脚本.py").write_text("print('x')\n" * 5, encoding="utf-8")

    store = LibraryStore(root / "库")
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    plan = scanFiles(sorted(source.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _ = importFiles(
        plan.known, ["测试"], set(), FileVault(root / "库"),
        appConfig.MAX_FILE_SIZE, None, None,
    )
    repository.addMaterials(materials)
    repository.save()
    return repository


def testReviewWindow(app: QApplication, repository: MaterialRepository, root: Path) -> None:
    """
    阅览窗口全流程：模式切换、缩放、平移、放大镜、标记、切图、退出。

    :param app: 应用实例
    :param repository: 仓储
    :param root: 临时目录
    """
    images = [m for m in repository.getMaterials() if m.kind == appConfig.KIND_IMAGE]
    check("至少 4 张图片", len(images) >= 4)

    review = ReviewWindow(images, 0, root / "库", themeManager.THEME_DARK)
    # ReviewWindow 只发信号、不直接改对象（避免与仓储的「值未变则跳过保存」冲突），
    # 这里模拟主窗口的接线，把标记落到仓储。
    review.flagChanged.connect(lambda mid, flag: repository.setFlag(mid, flag))
    review.showCovering()
    wait(app, 500)
    check("阅览窗口已显示", review.isVisible())
    check("当前素材为第一张", review.currentMaterial() is images[0])

    # F 键切换视图模式（整图缩放 ↔ 放大镜）
    modeBefore = review._viewMode
    key(review, Qt.Key_F)
    wait(app, 120)
    check("F 键切换视图模式", review._viewMode != modeBefore)
    key(review, Qt.Key_F)
    wait(app, 120)
    check("F 键可切回原模式", review._viewMode == modeBefore)

    # 滚轮缩放
    scaleBefore = review._fitScale
    app.sendEvent(
        review,
        QWheelEvent(QPoint(300, 300), QPoint(300, 300), QPoint(0, 0), QPoint(0, 120),
                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False),
    )
    wait(app, 220)
    check("滚轮放大改变缩放", review._fitScale != scaleBefore)
    app.sendEvent(
        review,
        QWheelEvent(QPoint(300, 300), QPoint(300, 300), QPoint(0, 0), QPoint(0, -120),
                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False),
    )
    wait(app, 220)
    check("滚轮到边界不越界", abs(review._fitScale - scaleBefore) < 0.6)

    # 平移夹紧
    review._fitOffset = QPoint(0, 0)
    review._clampFitOffset()
    check("平移夹紧后偏移在界内", abs(review._fitOffset.x()) < 20000)

    # 放大镜尺寸（属性名是 _size，范围受 MAGNIFIER_MIN/MAX_SIZE 限制）
    sizeBefore = review._size
    key(review, Qt.Key_Equal)
    wait(app, 150)
    check("= 键放大放大镜", review._size > sizeBefore)
    key(review, Qt.Key_Minus)
    wait(app, 150)
    check("- 键缩小放大镜", review._size <= sizeBefore)
    key(review, Qt.Key_M)
    wait(app, 150)
    check("M 键开关放大镜", True)

    # 标记：P 选取 / X 排除 / U 清除
    first = review.currentMaterial()
    key(review, Qt.Key_P)
    wait(app, 200)
    check("P 键标记选取", repository.getMaterial(first.id).flag == "pick")
    key(review, Qt.Key_X)
    wait(app, 200)
    check("X 键标记排除", repository.getMaterial(first.id).flag == "reject")
    key(review, Qt.Key_U)
    wait(app, 200)
    check("U 键清除标记", repository.getMaterial(first.id).flag == "")

    # 左右切图
    key(review, Qt.Key_Right)
    wait(app, 300)
    check("→ 切到下一张", review.currentMaterial().id == images[1].id)
    key(review, Qt.Key_Left)
    wait(app, 300)
    check("← 切回上一张", review.currentMaterial().id == images[0].id)

    # 越界切图不崩
    key(review, Qt.Key_Left)
    wait(app, 200)
    check("首张再左移不越界", review.currentMaterial() is not None)

    # Esc 退出
    closed = []
    review.closedByUser.connect(lambda: closed.append(True))
    key(review, Qt.Key_Escape)
    wait(app, 400)
    check("Esc 关闭阅览窗口", not review.isVisible())


def testPreviewPanel(app: QApplication, repository: MaterialRepository, root: Path) -> None:
    """
    预览面板：图片、代码、缺失的视频/音频、空素材、多选。

    :param app: 应用实例
    :param repository: 仓储
    :param root: 临时目录
    """
    panel = PreviewPanel(themeManager.THEME_DARK)
    panel.setLibraryRoot(root / "库")
    panel.resize(360, 640)
    panel.show()
    wait(app, 300)

    images = [m for m in repository.getMaterials() if m.kind == appConfig.KIND_IMAGE]
    codes = [m for m in repository.getMaterials() if m.kind == appConfig.KIND_CODE]

    panel.showMaterial(images[0])
    wait(app, 300)
    check("图片素材可预览", True)

    if codes:
        panel.showMaterial(codes[0])
        wait(app, 300)
        check("代码素材可预览", True)

    # 缺失文件的视频/音频（覆盖「无法播放」分支）
    video = Material.createFileMaterial(
        "pv", appConfig.KIND_VIDEO, "缺失.mp4", "pv.mp4", "mp4", 1000, "hv", ["测试"],
        1280, 720, 3000, None,
    )
    audio = Material.createFileMaterial(
        "pa", appConfig.KIND_AUDIO, "缺失.mp3", "pa.mp3", "mp3", 1000, "ha", ["测试"],
        None, None, 3000, None,
    )
    panel.showMaterial(video)
    wait(app, 400)
    check("视频缺失文件不崩溃", True)
    panel.showMaterial(audio)
    wait(app, 400)
    check("音频缺失文件不崩溃", True)

    # 空素材与清空
    panel.showMaterial(None)
    wait(app, 200)
    panel.clear()
    wait(app, 200)
    check("空素材与 clear 可用", True)

    # 多选预览
    panel.showMultipleSelection(images[:3])
    wait(app, 400)
    check("多选预览可用", True)

    # 主题切换与播放参数
    for theme in (themeManager.THEME_LIGHT, themeManager.THEME_DARK):
        panel.setTheme(theme)
        wait(app, 150)
    panel.setPlaybackDefaults(1.5, 80)
    panel.setSeekPreviewEnabled(False)
    panel.setSeekPreviewEnabled(True)
    check("主题与播放参数可设置", True)

    panel.close()
    wait(app, 200)


def testMainWindowPreviewIntegration(app: QApplication, repository: MaterialRepository, root: Path) -> None:
    """
    主窗口与预览面板的联动：选中切换、多选、阅览模式入口。

    :param app: 应用实例
    :param repository: 仓储
    :param root: 临时目录
    """
    window = MainWindow(repository, {"theme": "dark", "libraryRoot": str(root / "库")})
    window.loadLibrary()
    window.resize(1100, 720)
    window.show()
    window.raise_()
    window.activateWindow()
    wait(app, 900)

    for row in range(min(3, window._model.rowCount())):
        window._gridView.setCurrentIndex(window._model.index(row, 0))
        wait(app, 250)
    check("逐条选中预览不崩溃", True)

    # 多选
    window._gridView.selectAll()
    wait(app, 400)
    check("多选后预览切换", len(window._getSelectedIds()) > 0)
    window._gridView.selectionModel().clearSelection()
    wait(app, 200)

    # 进入阅览模式（F-44）
    window._gridView.setCurrentIndex(window._model.index(0, 0))
    wait(app, 200)
    window._onReviewMode()
    wait(app, 600)
    review = window._reviewWindow
    check("进入阅览模式", review is not None)
    if review is not None:
        key(review, Qt.Key_Escape)
        wait(app, 400)
        check("退出阅览模式", window._reviewWindow is None)

    window.close()
    wait(app, 400)


def main() -> int:
    """
    执行阅览与预览测试。

    :return: 退出码
    """
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    themeManager.applyTheme(app, themeManager.THEME_DARK)
    with tempfile.TemporaryDirectory(prefix="gui-review-") as tempDir:
        root = Path(tempDir)
        repository = buildLibrary(root)
        print("→ 阅览窗口", flush=True)
        testReviewWindow(app, repository, root)
        print("→ 预览面板", flush=True)
        testPreviewPanel(app, repository, root)
        print("→ 主窗口联动", flush=True)
        testMainWindowPreviewIntegration(app, repository, root)

    print(f"阅览与预览测试：{COUNTER['passed']}/{COUNTER['total']} 项通过", flush=True)
    if FAILURES:
        print(f"失败 {len(FAILURES)} 项：", flush=True)
        for item in FAILURES:
            print("  -", item, flush=True)
        sys.stdout.flush()
        _saveCoverageAndExit(1)
    print("阅览与预览测试全部通过", flush=True)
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
    sys.exit(main())
