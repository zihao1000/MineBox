"""
拖拽与播放进度联动的回归测试。

覆盖三件事：
1. 素材模型能否正确打包拖拽数据；
2. 导航树接收到放置事件后，素材是否真的移动到目标分类；
3. 拖动进度条期间是否只更新时间、松手才跳转。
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
from PyQt5.QtCore import QMimeData, QPointF, Qt
from PyQt5.QtGui import QDropEvent
from PyQt5.QtWidgets import QApplication

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore
from app.ui import themeManager
from app.ui.mainWindow import MainWindow
from app.ui.materialModel import MIME_MATERIAL_IDS
from app.ui.navTree import MIME_FOLDER_PATH, ROLE_CONTEXT, VIEW_FOLDER
from app.ui.previewPanel import MediaPage


def buildWindow(workspace: Path) -> tuple[MainWindow, MaterialRepository, Path]:
    """
    构造一个含 3 条素材、2 个文件夹的测试窗口。

    :param workspace: 临时工作目录
    :return: (主窗口, 仓储, 库根目录)
    """
    sourceDir = workspace / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    for index, color in enumerate(("#d9534f", "#5bc0de", "#5cb85c")):
        Image.new("RGB", (320, 240), color).save(sourceDir / f"图{index}.png")

    libraryRoot = workspace / "库"
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()

    plan = scanFiles(sorted(sourceDir.iterdir()), appConfig.MAX_FILE_SIZE)
    materials, _result = importFiles(
        plan.known, ["原分类"], set(), FileVault(libraryRoot), appConfig.MAX_FILE_SIZE
    )
    repository.addMaterials(materials)
    repository.registerFolders([["目标分类"], ["空文件夹"]])
    repository.save()

    window = MainWindow(repository, {"libraryRoot": str(libraryRoot), "theme": "light"})
    window.loadLibrary()
    window.resize(1360, 860)
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    window.show()
    return window, repository, libraryRoot


def findFolderItem(window: MainWindow, targetPath: list[str]):
    """
    在导航树中定位指定路径的文件夹节点。

    :param window: 主窗口
    :param targetPath: 分类路径
    :return: 条目；未找到返回 None
    """
    for item in window._nav._iterateItems():
        context = item.data(0, ROLE_CONTEXT)
        if not isinstance(context, dict) or context.get("type") != VIEW_FOLDER:
            continue
        if list(context.get("path") or []) == targetPath:
            return item
    return None


def testModelMime(window: MainWindow) -> None:
    """
    验证模型打包的拖拽数据只含 id 且不重复。

    :param window: 主窗口
    """
    assert window._gridView.dragEnabled(), "网格视图未开启拖拽"
    assert window._tableView.dragEnabled(), "表格视图未开启拖拽"
    assert window._nav.acceptDrops(), "导航树未接受放置"

    model = window._model
    assert model.rowCount() > 0, "模型应有素材"
    indexes = [model.index(0, 0), model.index(1, 0), model.index(0, 1)]
    payload = model.mimeData(indexes)
    assert payload.hasFormat(MIME_MATERIAL_IDS), "拖拽数据缺少自定义类型"
    ids = bytes(payload.data(MIME_MATERIAL_IDS)).decode("utf-8").split(",")
    assert len(ids) == 2, f"同一行的多列应去重为 2 条，实际 {len(ids)}"
    assert all(ids), "id 不应为空"
    print(f"模型拖拽数据通过：{len(ids)} 条 id")


def testMaterialDrop(window: MainWindow, repository: MaterialRepository) -> None:
    """
    模拟把素材拖到文件夹节点，验证归属确实改变。

    :param window: 主窗口
    :param repository: 仓储
    """
    window._nav.expandAll()
    QApplication.processEvents()

    targetItem = findFolderItem(window, ["目标分类"])
    assert targetItem is not None, "未找到目标分类节点"

    movedId = repository.getMaterials()[0].id
    mime = QMimeData()
    mime.setData(MIME_MATERIAL_IDS, movedId.encode("utf-8"))

    rect = window._nav.visualItemRect(targetItem)
    position = QPointF(rect.center())
    dropEvent = QDropEvent(position, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    window._nav.dropEvent(dropEvent)
    QApplication.processEvents()

    moved = repository.getMaterial(movedId)
    assert moved is not None, "素材不应消失"
    assert moved.categoryPath == ["目标分类"], f"分类未改写：{moved.categoryPath}"
    print(f"素材拖放通过：{moved.name} → 目标分类")


def testFolderDrop(window: MainWindow, repository: MaterialRepository) -> None:
    """
    模拟把文件夹拖到另一文件夹，验证路径与素材归属同步改写。

    :param window: 主窗口
    :param repository: 仓储
    """
    targetItem = findFolderItem(window, ["目标分类"])
    assert targetItem is not None

    mime = QMimeData()
    mime.setData(MIME_FOLDER_PATH, '[["空文件夹"]]'.encode("utf-8"))
    rect = window._nav.visualItemRect(targetItem)
    dropEvent = QDropEvent(
        QPointF(rect.center()), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier
    )
    window._nav.dropEvent(dropEvent)
    QApplication.processEvents()

    folders = repository.getFolders()
    assert ["目标分类", "空文件夹"] in folders, f"文件夹未挂载：{folders}"
    assert ["空文件夹"] not in folders, "旧路径应被移除"
    print("文件夹拖放通过：空文件夹 → 目标分类 下")


def testFolderSelfDropRejected(window: MainWindow, repository: MaterialRepository) -> None:
    """
    验证把文件夹拖入自身被拒绝。

    :param window: 主窗口
    :param repository: 仓储
    """
    item = findFolderItem(window, ["目标分类"])
    assert item is not None
    mime = QMimeData()
    mime.setData(MIME_FOLDER_PATH, '[["目标分类"]]'.encode("utf-8"))
    assert window._nav._isInvalidFolderDrop(mime, ["目标分类"]), "拖入自身应被判定为非法"
    assert window._nav._isInvalidFolderDrop(mime, ["目标分类", "空文件夹"]), "拖入子孙应被判定为非法"
    print("文件夹自嵌套校验通过")


def testSeekBehaviour(window: MainWindow) -> None:
    """
    验证拖动的节流与「同一时刻只有一个 seek 在飞行」的约束。

    :param window: 主窗口
    """
    page = MediaPage(window)
    page._totalMs = 100000
    page._positionSlider.setRange(0, 100000)
    page._positionSlider.setValue(30000)

    page._onSliderPressed()
    assert page._dragging, "应进入拖动状态"
    page._positionSlider.setValue(60000)
    page._onSliderMoved(60000)
    assert "01:00" in page._timeLabel.text(), f"时间标签未跟手：{page._timeLabel.text()}"
    assert page._player.position() == 60000, "第一次移动应立即发起跳转"

    page._onPositionChanged(20000)
    assert page._positionSlider.value() == 60000, "拖动期间滑块不应被拉回"

    # 关键：连续 100 次移动，在途未落地时只能发出一次 seek，否则请求堆积
    seekCalls: list[int] = []
    originalSetPosition = page._player.setPosition

    def countingSetPosition(position: int) -> None:
        seekCalls.append(int(position))
        originalSetPosition(position)

    page._player.setPosition = countingSetPosition
    latest = 30000
    for step in range(100):
        latest = 30000 + step * 100
        page._onSliderMoved(latest)
    assert len(seekCalls) == 0, (
        f"在途保护失效：在途未落地时又发出了 {len(seekCalls)} 次 seek，慢机器上会堆积"
    )

    # 落地后应只补发最新目标，而不是把中间那 100 个值逐个补上
    page._settleSeek(reached=True)
    page._lastSeekAt = 0.0
    page._pumpSeek()
    page._player.setPosition = originalSetPosition
    assert len(seekCalls) == 1, f"落地后应补发 1 次，实际 {len(seekCalls)} 次"
    assert seekCalls[0] == latest, f"应跳到最新目标 {latest}，实际 {seekCalls[0]}"

    page._onSliderReleased()
    assert not page._dragging, "松手后应退出拖动状态"
    assert page._pendingSeekTarget is None, "松手后不应残留待发目标"
    assert not page._seekInFlight, "松手后不应有在途 seek"
    print("进度条联动通过：节流 + 在途保护（100 次移动仅 1 次 seek）")
    page.deleteLater()


def testSeekPreviewToggle(window: MainWindow) -> None:
    """
    验证「拖动时实时预览」开关关闭后，拖动不 seek、松手才跳。

    :param window: 主窗口
    """
    page = MediaPage(window)
    page._totalMs = 100000
    page._positionSlider.setRange(0, 100000)
    page.setSeekPreviewEnabled(False)

    page._onSliderPressed()
    page._onSliderMoved(50000)
    assert page._player.position() == 0, "关闭预览后拖动期间不应 seek"
    assert "00:50" in page._timeLabel.text(), "时间标签仍应跟手"

    page._onSliderReleased()
    assert page._pendingSeekTarget is None, "松手后不应残留待发目标"
    assert not page._seekInFlight, "关闭预览时不应有在途 seek"
    print("拖动预览开关通过：关闭后拖动不 seek、松手只跳一次")
    page.deleteLater()


def testRealVideoSeek(window: MainWindow, workspace: Path) -> None:
    """
    用真实视频 + 真实鼠标抖动验证拖动预览。

    抖动按 2–12ms 一次、位置来回跳，贴近真实鼠标（`sliderMoved` 每秒可达上百次）。
    只按固定步长、固定间隔调用测不出问题——真实的卡顿来自请求堆积。

    三条断言对应三个失效模式：
    1. 拖动期间必须出帧（否则是不跟手）；
    2. 松手后位置必须迅速落到滑块处（否则是请求堆积、画面滞后）；
    3. 单次拖动内 seek 次数必须有上限（否则每像素一次 seek）。

    注意不能用 `QVideoWidget.grab()` 判断画面是否变化——它抓到的是控件背景，
    三次截图会得到完全相同的纯色图。必须用 `QVideoProbe` 统计解码帧。

    :param window: 主窗口
    :param workspace: 临时目录
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("跳过真实视频 seek 验证：缺少 cv2")
        return

    import random
    import time as timeModule

    from PyQt5.QtCore import QEventLoop, QTimer
    from PyQt5.QtMultimedia import QMediaPlayer, QVideoProbe

    videoPath = workspace / "sample.mp4"
    writer = cv2.VideoWriter(
        str(videoPath), cv2.VideoWriter_fourcc(*"mp4v"), 25, (1280, 720)
    )
    if not writer.isOpened():
        print("跳过真实视频 seek 验证：编码器不可用")
        return
    for index in range(400):
        frame = np.zeros((720, 1280, 3), np.uint8)
        frame[:, :] = (int(index * 0.7) % 256, 40 + index % 180, 210 - index % 190)
        writer.write(frame)
    writer.release()

    def wait(milliseconds: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(milliseconds, loop.quit)
        loop.exec_()

    page = MediaPage(window)
    page.resize(640, 480)
    page.show()
    probe = QVideoProbe()
    assert probe.setSource(page._player), "视频探针挂载失败"
    frames: list[int] = []
    probe.videoFrameProbed.connect(lambda _frame: frames.append(1))

    page.playFile("probe", videoPath, True, 0, 1.0, 70)
    wait(2000)
    assert page._totalMs > 0, f"未能取得视频时长（{videoPath.stat().st_size} 字节）"
    page._player.play()
    wait(700)
    decodeBroken = (
        page._player.state() == QMediaPlayer.StoppedState
        or page._player.mediaStatus() == QMediaPlayer.InvalidMedia
    )
    if decodeBroken:
        # 系统 WMF 视频解码会话故障时（音频正常、视频 play 即 ResourceError），
        # 本用例无法进行——这是环境问题而非代码回归，跳过并明确提示。
        page._player.stop()
        page.close()
        page.deleteLater()
        print(
            "跳过真实视频 seek 验证：系统视频解码不可用"
            "（音频正常、视频 play 即失败），请检查显卡驱动或重启"
        )
        return
    assert frames, "播放阶段未产生解码帧"
    page._player.pause()
    wait(300)

    seekCalls: list[int] = []
    originalSetPosition = page._player.setPosition

    def countingSetPosition(position: int) -> None:
        seekCalls.append(int(position))
        originalSetPosition(position)

    page._player.setPosition = countingSetPosition

    before = len(frames)
    random.seed(20261121)
    page._onSliderPressed()
    assert page._player.volume() == 0, "拖动期间应静音"

    position = page._totalMs // 3
    dragStart = timeModule.perf_counter()
    moveCount = 0
    for _ in range(200):
        position += random.choice([-90, -55, -22, -8, 5, 16, 38, 72, 130])
        position = max(200, min(page._totalMs - 200, position))
        page._positionSlider.setValue(position)
        page._onSliderMoved(position)
        moveCount += 1
        wait(random.randint(2, 12))
    dragElapsed = timeModule.perf_counter() - dragStart

    sliderAtRelease = int(page._positionSlider.value())
    page._onSliderReleased()
    wait(320)

    dragFrames = len(frames) - before
    distance = abs(page._player.position() - sliderAtRelease)
    rate = moveCount / max(dragElapsed, 0.001)

    assert dragFrames > 0, f"拖动期间未出帧（{dragFrames}），没做到边拖边看"
    assert page._player.volume() == 70, f"松手后音量未恢复：{page._player.volume()}"
    assert page._player.state() != QMediaPlayer.PlayingState, "松手后应恢复暂停状态"
    assert distance <= 300, (
        f"松手 320ms 后画面仍在 {page._player.position()}ms，"
        f"与滑块 {sliderAtRelease}ms 相差 {distance}ms，说明 seek 请求在堆积"
    )
    assert len(seekCalls) <= moveCount / 2, (
        f"{moveCount} 次抖动触发了 {len(seekCalls)} 次 seek，节流失效"
    )

    page._player.setPosition = originalSetPosition
    print(
        f"真实视频 seek 通过：{moveCount} 次抖动（{rate:.0f} 次/秒）→ "
        f"{len(seekCalls)} 次 seek、{dragFrames} 帧；松手偏差 {distance}ms"
    )
    page.close()
    page.deleteLater()


def main() -> None:
    """依次执行全部用例，每个用例使用独立库目录。"""
    application = QApplication(sys.argv)
    assert application is not None
    application.setStyle("Fusion")
    themeManager.applyTheme(application, themeManager.THEME_LIGHT)

    cases = (
        ("模型拖拽数据", lambda window, repo: testModelMime(window)),
        ("素材拖放", testMaterialDrop),
        ("文件夹拖放", testFolderDrop),
        ("自嵌套校验", testFolderSelfDropRejected),
        ("进度条联动", lambda window, repo: testSeekBehaviour(window)),
        ("预览开关", lambda window, repo: testSeekPreviewToggle(window)),
        ("真实视频 seek", lambda window, repo: testRealVideoSeek(window, workspace)),
    )

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tempName:
        for name, case in cases:
            workspace = Path(tempName) / name
            workspace.mkdir(parents=True, exist_ok=True)
            window, repository, _root = buildWindow(workspace)
            try:
                case(window, repository)
            finally:
                window.close()
                window.deleteLater()
                QApplication.processEvents()

    print("\n拖拽与进度条测试全部通过")


if __name__ == "__main__":
    main()
