"""
主窗口：三区布局、菜单装配、筛选编排与全部交互处理。

本模块是唯一持有「窗口状态」的地方：视图上下文、搜索词、高级条件、
选中集、主题与排序键都在这里汇聚，再分发给导航树、模型与预览面板。
"""

from __future__ import annotations

import logging
import sys
import re
import shutil
import tempfile
import time
from pathlib import Path

from PyQt5.QtCore import QByteArray, QEvent, QModelIndex, QProcess, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QColorDialog,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QShortcut,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from typing import TYPE_CHECKING

import app.config as appConfig
from app.core.filterEngine import FilterCondition
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.configStore import saveConfig
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryError
from app.ui import formats, styles, themeManager
from app.ui.codeEditorDialog import CodeMaterialDialog
from app.ui.dialogs import BatchEditDialog, FolderPickerDialog, IntegrityDialog, MetaDialog
from app.ui.explorerBar import ExplorerBar
from app.ui.filterPanel import FilterPanel
from app.ui.importWorker import ImportWorker
from app.ui.materialDelegate import MaterialGridDelegate, ThumbnailDelegate
from app.ui.materialModel import (
    COLUMN_DURATION,
    COLUMN_NAME,
    COLUMN_RATING,
    COLUMN_TIME,
    COLUMN_THUMB,
    MaterialModel,
)
from app.ui.menuBuilder import MenuBuilder
from app.ui.missingCheckWorker import MissingCheckWorker
from app.ui.navTree import (
    VIEW_ALL,
    VIEW_FAVORITE,
    VIEW_FOLDER,
    VIEW_KIND,
    VIEW_RECENT,
    VIEW_SAVED,
    VIEW_TAG,
    NavTree,
)
from app.ui.preferencesDialog import PreferencesDialog
from app.ui.previewPanel import PreviewPanel

if TYPE_CHECKING:  # 仅用于 `_readVideoFrame` 的返回标注
    from PyQt5.QtGui import QImage
from app.ui.reviewWindow import ReviewWindow
from app.ui.hashWorker import HashWorker
from app.ui.saveWorker import SaveWorker
from app.ui.similarDialog import SimilarDialog

logger = logging.getLogger(__name__)

# 视图模式标识（键与 styles.VIEW_MODES 对应）
VIEW_MODE_GRID = "grid"
INDEX_GRID = 0
INDEX_LIST = 1

# 搜索防抖：输入停顿这么久才真正过滤，避免每敲一个字就全量查询
SEARCH_DEBOUNCE_MS = 300
# 选择集变化节流：全选会连着触发多个 selectionChanged
SELECTION_THROTTLE_MS = 100
# 选中数缓存有效期：currentChanged 与 selectionChanged 会连着来
SELECTION_CACHE_MS = 250
# 配置延迟落盘
CONFIG_SAVE_DELAY_MS = 1500


class MainWindow(QMainWindow):
    """主窗口。"""

    def __init__(self, repository: MaterialRepository, config: dict) -> None:
        """
        构造主窗口并装配全部界面。

        :param repository: 素材仓储
        :param config: 界面配置字典（会被就地修改）
        """
        super().__init__()
        self._repository = repository
        self._config = config
        self._theme = str(config.get("theme", themeManager.THEME_SYSTEM))
        self._viewMode: tuple[str, object] = (VIEW_ALL, None)
        self._sortKey = str(config.get("sortKey", "updated"))
        self._searchText = ""
        self._condition = FilterCondition()
        self._recentLibraries: list[str] = [
            str(item) for item in (config.get("recentLibraries") or [])
            if isinstance(item, str) and item
        ]
        self._tagColors: dict[str, str] = {
            str(key): str(value)
            for key, value in (config.get("tagColors") or {}).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        self._savedSearches: list[dict] = [
            entry for entry in (config.get("savedSearches") or [])
            if isinstance(entry, dict) and entry.get("name")
        ]
        self._currentMaterialId: str | None = None
        self._refreshing = False
        self._worker: ImportWorker | None = None
        self._progressDialog: QProgressDialog | None = None
        self._missingWorker: MissingCheckWorker | None = None
        self._reviewWindow: ReviewWindow | None = None
        self._saver: SaveWorker | None = None
        self._hashWorker: HashWorker | None = None
        self._closeAfterImport = False
        self._selCountCache: int | None = None
        self._selCountAt = 0.0
        self._gridCellWidth = 0
        self._gridCellHeight = 0
        self._updatingGridMetrics = False
        self._dragSourceRows: list[int] = []

        # 节流器：把连续的选择变化合并成一次预览刷新
        self._selectionRefreshTimer = QTimer(self)
        self._selectionRefreshTimer.setSingleShot(True)
        self._selectionRefreshTimer.setInterval(SELECTION_THROTTLE_MS)
        self._selectionRefreshTimer.timeout.connect(self._refreshSelectionPreview)

        # 搜索防抖
        self._searchDebounce = QTimer(self)
        self._searchDebounce.setSingleShot(True)
        self._searchDebounce.setInterval(SEARCH_DEBOUNCE_MS)
        self._searchDebounce.timeout.connect(self._applyFilter)

        # 配置延迟落盘
        # 落盘防抖：连续评分/收藏时合并成一次写盘（大库写盘会占满磁盘 IO）
        self._storageSaveTimer = QTimer(self)
        self._storageSaveTimer.setSingleShot(True)
        self._storageSaveTimer.setInterval(1200)
        self._storageSaveTimer.timeout.connect(self._saveNow)

        self._configSaveTimer = QTimer(self)
        self._configSaveTimer.setSingleShot(True)
        self._configSaveTimer.setInterval(CONFIG_SAVE_DELAY_MS)
        self._configSaveTimer.timeout.connect(self._saveConfigNow)

        self.setWindowTitle(f"{appConfig.APP_NAME}  {appConfig.APP_VERSION}")
        self.resize(1360, 860)
        self._buildUi()
        self._connectActions()
        self._restoreWindowState()
        self._rememberLibrary(self._repository.getLibraryRoot())
        self._rebuildRecentLibrariesMenu()

    # ------------------------------------------------------------------ 构建

    def _buildUi(self) -> None:
        """装配菜单栏、三区布局与状态栏。"""
        self._actions = MenuBuilder(self).build()
        menuBar = self.menuWidget()
        if not isinstance(menuBar, QWidget) or menuBar is self:
            menuBar = self.menuBar()

        # 菜单栏与搜索区放进同一个水平容器：界面顶部只保留一行
        topBar = QWidget(self)
        topRow = QHBoxLayout(topBar)
        topRow.setContentsMargins(0, 0, styles.MARGIN_BLOCK, 0)
        topRow.setSpacing(0)
        topRow.addWidget(menuBar, 1)
        self._explorerBar = ExplorerBar(topBar)
        self._explorerBar.searchChanged.connect(self._onSearchChanged)
        topRow.addWidget(self._explorerBar, 0)
        topRow.setAlignment(self._explorerBar, Qt.AlignVCenter)
        # 必须在菜单构建完成后挂容器，否则会出现两个菜单栏
        self.setMenuWidget(topBar)
        self._searchEdit = self._explorerBar.getSearchBox()

        self._nav = NavTree(self)
        self._nav.navSelectionChanged.connect(self._onNavSelectionChanged)
        self._nav.materialsDropped.connect(self._onMaterialsDropped)
        self._nav.filesDropped.connect(self._onFilesDropped)
        self._nav.folderDropped.connect(self._onFolderDropped)
        self._nav.dropTargetChanged.connect(self._onDropTargetChanged)
        self._nav.tagColorRequested.connect(self._onTagColorRequested)

        self._gridView = self._buildGridView()
        # 缓存 viewport 引用：事件过滤器里直接用 `is` 比较，
        # 不要每次事件都调用 viewport()——窗口销毁期间该调用会访问已释放的
        # C++ 对象，导致无声 abort（退出码 127）。
        self._gridViewport = self._gridView.viewport()
        self._gridViewport.installEventFilter(self)
        # 视图在 shortcutOverride 阶段会吃掉空格，这里提前拦截
        self._gridView.installEventFilter(self)
        self._tableView = self._buildTableView()
        self._tableView.installEventFilter(self)
        self._tableViewport = self._tableView.viewport()
        self._tableViewport.installEventFilter(self)

        self._viewStack = QStackedWidget(self)
        self._viewStack.addWidget(self._gridView)
        self._viewStack.addWidget(self._tableView)

        # 素材区外层：0=视图，1=空状态提示
        self._materialArea = QStackedWidget(self)
        self._materialArea.addWidget(self._viewStack)
        self._materialArea.addWidget(self._buildEmptyState())

        self._preview = PreviewPanel(self)
        self._preview.setLibraryRoot(self._repository.getLibraryRoot())
        self._preview.copyRequested.connect(self._copyMaterial)
        self._preview.copyFileRequested.connect(self._copyFileToClipboard)
        self._preview.revealRequested.connect(self._revealMaterial)
        self._preview.coverRequested.connect(self._onCoverRequested)
        self._preview.ratingChanged.connect(self._onRatingChanged)
        self._preview.durationKnown.connect(self._onDurationKnown)
        self._preview.positionRemembered.connect(self._onPositionRemembered)
        self._preview.playbackRateChanged.connect(self._onPlaybackRateChanged)
        self._preview.volumeChanged.connect(self._onVolumeChanged)

        # 素材区作中央控件，导航与预览都是可停靠面板：
        # 能拖到左 / 右 / 下侧、能拖出成浮动窗口、能关闭后从「面板」菜单找回。
        self.setCentralWidget(self._materialArea)
        self._navDock = self._buildDock("导航", self._nav, "navDock", Qt.LeftDockWidgetArea)
        self._navDock.visibilityChanged.connect(self._onNavDockVisibility)
        self._previewDock = self._buildDock(
            "预览", self._preview, "previewDock", Qt.RightDockWidgetArea
        )
        self._previewDock.setAllowedAreas(
            Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea | Qt.BottomDockWidgetArea
        )
        self._previewDock.visibilityChanged.connect(self._onPreviewDockVisibility)
        self.resizeDocks(
            [self._navDock, self._previewDock], [200, 420], Qt.Horizontal
        )

        self._statusLabel = QLabel("", self)
        self.statusBar().addPermanentWidget(self._statusLabel)

        # 状态栏固定三个常用视图的图标按钮（其余在「视图」菜单）
        self._viewButtons = QWidget(self)
        viewRow = QHBoxLayout(self._viewButtons)
        viewRow.setContentsMargins(0, 0, 0, 0)
        viewRow.setSpacing(styles.MARGIN_CONTROL)
        self._quickButtons: dict[str, QToolButton] = {}
        quickIcons = {
            "grid": QStyle.SP_FileDialogContentsView,
            "list": QStyle.SP_FileDialogListView,
            "detail": QStyle.SP_FileDialogDetailedView,
        }
        shortcuts = {"grid": "Ctrl+Shift+3", "list": "Ctrl+Shift+5", "detail": "Ctrl+Shift+6"}
        for modeId in styles.QUICK_VIEW_MODES:
            label = styles.VIEW_MODES[modeId][0]
            button = QToolButton(self._viewButtons)
            button.setIcon(self.style().standardIcon(quickIcons[modeId]))
            hint = shortcuts.get(modeId, "")
            button.setToolTip(f"{label}视图" + (f"　{hint}" if hint else ""))
            button.setCheckable(True)
            button.setAutoRaise(True)
            button.clicked.connect(
                lambda _checked=False, item=modeId: self._setViewMode(item)
            )
            viewRow.addWidget(button)
            self._quickButtons[modeId] = button
        self.statusBar().addPermanentWidget(self._viewButtons)

        self._model = MaterialModel(self._repository.getLibraryRoot(), self._theme, self)
        self._gridView.setModel(self._model)
        self._tableView.setModel(self._model)
        self._configureTableColumns()
        self._gridView.selectionModel().currentChanged.connect(self._onCurrentChanged)
        self._tableView.selectionModel().currentChanged.connect(self._onCurrentChanged)
        self._gridView.selectionModel().selectionChanged.connect(self._onSelectionChanged)
        self._tableView.selectionModel().selectionChanged.connect(self._onSelectionChanged)

        self._applyFontSize(int(self._config.get("fontSize", styles.BASE_FONT_SIZE)))
        self._repository.setBackupCount(
            int(self._config.get("backupCount", appConfig.MAX_BACKUP_COUNT))
        )
        self._preview.setPlaybackDefaults(
            float(self._config.get("playbackRate", 1.0)),
            int(self._config.get("volume", 70)),
        )

    def _buildDock(self, title: str, widget, objectName: str, area) -> QDockWidget:
        """
        构造一个可移动、可浮动、可关闭的面板。

        :param title: 面板标题
        :param widget: 面板内容
        :param objectName: 对象名（保存布局状态时用于识别）
        :param area: 初始停靠区域
        :return: 面板
        """
        dock = QDockWidget(title, self)
        dock.setObjectName(objectName)
        dock.setWidget(widget)
        dock.setAllowedAreas(Qt.AllDockWidgetAreas)
        # 只要 Movable：标题栏上就不会出现「浮动 / 关闭」小图标。
        # 关闭与浮动改由右键菜单提供（用户要求按钮隐藏）。
        dock.setFeatures(QDockWidget.DockWidgetMovable)
        dock.setContextMenuPolicy(Qt.CustomContextMenu)
        dock.customContextMenuRequested.connect(
            lambda pos, item=dock: self._showDockMenu(item, pos)
        )
        self.addDockWidget(area, dock)
        return dock

    def _showDockMenu(self, dock: QDockWidget, position) -> None:
        """
        面板右键菜单：浮动 / 停靠到四边 / 关闭。

        :param dock: 面板
        :param position: 右键位置
        """
        menu = QMenu(self)
        if dock.isFloating():
            menu.addAction("停靠回窗口", lambda: dock.setFloating(False))
        else:
            menu.addAction("浮动面板", lambda: dock.setFloating(True))
        menu.addSeparator()
        menu.addAction("停靠到左侧", lambda: self.addDockWidget(Qt.LeftDockWidgetArea, dock))
        menu.addAction("停靠到右侧", lambda: self.addDockWidget(Qt.RightDockWidgetArea, dock))
        menu.addAction("停靠到下方", lambda: self.addDockWidget(Qt.BottomDockWidgetArea, dock))
        menu.addSeparator()
        menu.addAction("关闭面板", dock.close)
        menu.exec_(dock.mapToGlobal(position))

    def _buildGridView(self) -> QListView:
        """
        构造网格视图（承载七种自绘呈现）。

        :return: 列表视图
        """
        view = QListView(self)
        view.setViewMode(QListView.IconMode)
        view.setResizeMode(QListView.Adjust)
        view.setUniformItemSizes(True)
        view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.setContextMenuPolicy(Qt.CustomContextMenu)
        view.customContextMenuRequested.connect(self._onMaterialContextMenu)
        view.doubleClicked.connect(self._onItemDoubleClicked)
        view.setDragEnabled(True)
        view.setAcceptDrops(True)
        view.setDragDropMode(QAbstractItemView.DragDrop)
        view.setWordWrap(False)
        self._gridDelegate = MaterialGridDelegate(view)
        view.setItemDelegate(self._gridDelegate)
        view.setMouseTracking(True)
        return view

    def _buildTableView(self) -> QTableView:
        """
        构造详细信息表格视图。

        :return: 表格视图
        """
        view = QTableView(self)
        view.setSelectionBehavior(QAbstractItemView.SelectRows)
        view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        view.setAlternatingRowColors(False)
        view.setContextMenuPolicy(Qt.CustomContextMenu)
        view.customContextMenuRequested.connect(self._onMaterialContextMenu)
        view.doubleClicked.connect(self._onItemDoubleClicked)
        view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.setIconSize(QSize(styles.TABLE_THUMB_WIDTH, styles.TABLE_THUMB_WIDTH))
        return view

    def _configureTableColumns(self) -> None:
        """模型挂上后配置表格列宽、缩略图委托与排序。"""
        view = self._tableView
        view.setItemDelegateForColumn(COLUMN_THUMB, ThumbnailDelegate(view))
        header = view.horizontalHeader()
        header.setSectionResizeMode(COLUMN_THUMB, QHeaderView.Fixed)
        view.setColumnWidth(COLUMN_THUMB, styles.TABLE_THUMB_WIDTH)
        header.setSectionResizeMode(COLUMN_NAME, QHeaderView.Stretch)
        for column, width in (
            (2, styles.TABLE_KIND_WIDTH),
            (3, styles.TABLE_CATEGORY_WIDTH),
            (4, styles.TABLE_SIZE_WIDTH),
            (5, styles.TABLE_DURATION_WIDTH),
            (COLUMN_TIME, styles.TABLE_TIME_WIDTH),
            (COLUMN_RATING, styles.TABLE_RATING_WIDTH),
        ):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            view.setColumnWidth(column, width)
        view.setSortingEnabled(True)
        view.setDragEnabled(True)
        view.setAcceptDrops(True)
        view.setDragDropMode(QAbstractItemView.DragDrop)

    def _buildEmptyState(self) -> QWidget:
        """
        构造素材区空状态页：提示文本 + 一个主操作按钮。

        :return: 页面控件
        """
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(
            styles.MARGIN_BLOCK * 2, styles.MARGIN_BLOCK * 2,
            styles.MARGIN_BLOCK * 2, styles.MARGIN_BLOCK * 2,
        )
        layout.addStretch(1)
        self._emptyLabel = QLabel(page)
        self._emptyLabel.setAlignment(Qt.AlignCenter)
        self._emptyLabel.setWordWrap(True)
        emptyFont = QFont(self._emptyLabel.font())
        emptyFont.setPointSize(emptyFont.pointSize() + 3)
        self._emptyLabel.setFont(emptyFont)
        layout.addWidget(self._emptyLabel)
        self._emptyHint = QLabel(page)
        self._emptyHint.setAlignment(Qt.AlignCenter)
        self._emptyHint.setWordWrap(True)
        layout.addWidget(self._emptyHint)
        buttonRow = QHBoxLayout()
        buttonRow.addStretch(1)
        self._emptyButton = QPushButton(page)
        self._emptyButton.clicked.connect(self._onEmptyAction)
        buttonRow.addWidget(self._emptyButton)
        buttonRow.addStretch(1)
        layout.addLayout(buttonRow)
        layout.addStretch(1)
        self._emptyAction = "import"
        return page

    def _connectActions(self) -> None:
        """连接全部菜单项信号。"""
        actions = self._actions

        actions.importFiles.triggered.connect(self._onImportFiles)
        actions.importFolder.triggered.connect(self._onImportFolder)
        actions.newCode.triggered.connect(self._onNewCodeMaterial)
        actions.importLibrary.triggered.connect(self._onImportLibrary)
        actions.exportLibrary.triggered.connect(self._onExportLibrary)
        actions.exportMirror.triggered.connect(self._onExportMirror)
        actions.changeLibraryRoot.triggered.connect(self._onChangeLibraryRoot)
        actions.openLibraryFolder.triggered.connect(self._onOpenLibraryFolder)
        actions.checkIntegrity.triggered.connect(self._onCheckIntegrity)
        actions.findSimilar.triggered.connect(self._onFindSimilar)
        actions.quitApp.triggered.connect(self.close)

        actions.save.triggered.connect(self._saveNow)
        actions.copyMaterial.triggered.connect(self._onCopyTriggered)
        actions.copyFile.triggered.connect(self._onCopyFileTriggered)
        actions.editMeta.triggered.connect(self._onEditMeta)
        actions.moveToFolder.triggered.connect(self._onMoveToFolder)
        actions.replaceContent.triggered.connect(self._onReplaceContent)
        actions.batchEdit.triggered.connect(self._onBatchEdit)
        actions.deleteMaterial.triggered.connect(self._onDeleteTriggered)
        actions.preferences.triggered.connect(self._onPreferences)

        actions.kindAll.triggered.connect(lambda: self._setViewModeType(VIEW_ALL, None))
        for action in actions.kindActions:
            action.triggered.connect(
                lambda _checked=False, item=action: self._setViewModeType(
                    VIEW_KIND, str(item.data())
                )
            )
        actions.favoriteOnly.triggered.connect(
            lambda: self._setViewModeType(VIEW_FAVORITE, None)
        )
        actions.recentOnly.triggered.connect(
            lambda: self._setViewModeType(VIEW_RECENT, None)
        )
        actions.advancedFilter.triggered.connect(self._onAdvancedFilter)
        actions.saveSearch.triggered.connect(self._onSaveSearch)
        actions.manageSearches.triggered.connect(self._onManageSavedSearches)
        actions.clearFilter.triggered.connect(self._onClearFilter)
        actions.togglePreview.toggled.connect(self._onTogglePreview)
        actions.toggleNavArea.toggled.connect(self._onToggleNavArea)
        actions.toggleStatusBar.toggled.connect(self._onToggleStatusBar)
        actions.layoutBrowse.triggered.connect(lambda: self._applyLayoutPreset("browse"))
        actions.layoutReview.triggered.connect(lambda: self._applyLayoutPreset("review"))
        actions.layoutCompact.triggered.connect(lambda: self._applyLayoutPreset("compact"))
        actions.reviewMode.triggered.connect(self._onReviewMode)
        for action in actions.themeActions:
            action.triggered.connect(
                lambda _checked=False, item=action: self._applyTheme(str(item.data()))
            )
        actions.reloadLibrary.triggered.connect(self.loadLibrary)
        for action in actions.viewModeActions.values():
            action.triggered.connect(
                lambda _checked=False, item=action: self._setViewMode(str(item.data()))
            )
        for action in actions.sortModeActions.values():
            action.triggered.connect(
                lambda _checked=False, item=action: self._setSortKey(str(item.data()))
            )

        actions.newTopFolder.triggered.connect(lambda: self._onNewFolder(False))
        actions.newSubFolder.triggered.connect(lambda: self._onNewFolder(True))
        actions.renameFolder.triggered.connect(self._onRenameFolder)
        actions.deleteFolder.triggered.connect(self._onDeleteFolder)

        actions.playPause.triggered.connect(self._preview.togglePlayback)
        actions.stopPlayback.triggered.connect(self._onStopPlayback)
        actions.restartPlayback.triggered.connect(self._preview.restartPlayback)
        actions.setCover.triggered.connect(self._onSetCoverFromCurrentFrame)
        actions.openExternal.triggered.connect(self._onOpenExternal)
        for rate, action in actions.playbackRates.items():
            action.triggered.connect(
                lambda _checked=False, value=rate: self._onRateAction(value)
            )
        if actions.shortcutList is not None:
            actions.shortcutList.triggered.connect(self._onShowShortcuts)
        if actions.aboutApp is not None:
            actions.aboutApp.triggered.connect(self._onAbout)

        self._registerRatingShortcuts()
        self._registerGlobalShortcuts()
        self._syncViewActions()
        self._syncSortActions()
        self._styleSplitter()
        self._syncThemeActions()

    def _registerGlobalShortcuts(self) -> None:
        """
        注册全局快捷键：`Ctrl+F` 聚焦搜索、`Ctrl+V` 粘贴导入。

        两者都不占用菜单项：搜索框就在顶部一行、粘贴是上下文相关操作，
        放进菜单反而增加层级。
        """
        findShortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        findShortcut.activated.connect(self._focusSearchBox)
        pasteShortcut = QShortcut(QKeySequence("Ctrl+V"), self)
        pasteShortcut.activated.connect(self._onPasteImport)

    def _focusSearchBox(self) -> None:
        """把焦点移到搜索框并全选已有文字（Ctrl+F）。"""
        box = self._explorerBar.getSearchBox()
        box.setFocus(Qt.ShortcutFocusReason)
        box.selectAll()

    def _onPasteImport(self) -> None:
        """
        从剪贴板导入（Ctrl+V）：支持复制的文件与复制的图片。
        """
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        targets: list[Path] = []
        temporary: list[Path] = []

        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    path = Path(url.toLocalFile())
                    if path.is_dir():
                        targets.extend(
                            item for item in path.rglob("*") if item.is_file()
                        )
                    elif path.is_file():
                        targets.append(path)
        elif mime.hasImage():
            image = clipboard.image()
            if not image.isNull():
                suffix = Path(tempfile.mkdtemp(prefix="paste-")) / "剪贴板图片.png"
                if image.save(str(suffix), "PNG"):
                    targets.append(suffix)
                    temporary.append(suffix)

        if not targets:
            self.statusBar().showMessage(
                "剪贴板里没有可导入的文件或图片", styles.STATUS_MESSAGE_MS
            )
            return
        self._startImport(targets, self._currentImportCategory())

    def _registerRatingShortcuts(self) -> None:
        """
        注册 `Ctrl+0`–`Ctrl+5` 批量评分快捷键。

        用 QShortcut 而非菜单 QAction：挑图时高频使用，但不值得占用
        「编辑」菜单空间；同时避开已有的 `Ctrl+Shift+数字`（切换视图）。
        """
        for rating in range(0, 6):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{rating}"), self)
            shortcut.activated.connect(
                lambda value=rating: self._onRateShortcut(value)
            )

    def _onRateShortcut(self, rating: int) -> None:
        """
        给选中素材批量打分。

        :param rating: 0–5，0 表示清除评分
        """
        ids = self._getSelectedIds()
        if not ids:
            return
        changed = self._repository.setMaterialsRating(ids, rating)
        self._scheduleStorageSave()
        # 只发数据变更信号：重建整表会清掉多选，连续评分就只作用第一项
        self._model.refreshAllRows()
        self._updateStatus()
        label = f"{rating} 星" if rating else "清除了评分"
        self.statusBar().showMessage(
            f"已设置 {changed} 项：{label}", styles.STATUS_MESSAGE_MS
        )

    # ------------------------------------------------------------------ 状态恢复

    def _centerOnScreen(self) -> None:
        """把窗口居中放在主屏幕可用区域，并限制不超过屏幕尺寸。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        width = min(1360, max(960, available.width() - 120))
        height = min(860, max(640, available.height() - 120))
        self.resize(width, height)
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    def _restoreWindowState(self) -> None:
        """恢复窗口尺寸、分割比例、上次视图、主题与视图模式。"""
        geometry = self._config.get("windowGeometry")
        restored = False
        if isinstance(geometry, list) and len(geometry) == 4:
            try:
                self.setGeometry(*[int(value) for value in geometry])
                restored = True
            except (TypeError, ValueError):
                logger.warning("窗口尺寸配置无效，使用默认值")
        if not restored:
            # 首次启动：居中显示，且尺寸不超过屏幕可用区域
            self._centerOnScreen()

        # 恢复面板布局（位置、尺寸、浮动状态）。旧配置里的
        # splitterSizes 已弃用，不再读取。
        dockState = self._config.get("dockState")
        if isinstance(dockState, str) and dockState:
            try:
                self.restoreState(QByteArray.fromBase64(dockState.encode("ascii")))
            except (ValueError, TypeError):
                logger.warning("面板布局状态无效，使用默认布局")

        panels = self._config.get("panels") or {}
        showNav = bool(panels.get("nav", True))
        showPreview = bool(panels.get("preview", self._config.get("showPreview", True)))
        showStatus = bool(panels.get("statusBar", True))
        self._actions.toggleNavArea.setChecked(showNav)
        self._actions.togglePreview.setChecked(showPreview)
        self._actions.toggleStatusBar.setChecked(showStatus)
        self._navDock.setVisible(showNav)
        self._previewDock.setVisible(showPreview)
        self.statusBar().setVisible(showStatus)

        lastView = self._config.get("lastView")
        self._refreshing = True
        restoredView: tuple[str, object] = (VIEW_ALL, None)
        if isinstance(lastView, dict):
            viewType = str(lastView.get("type") or VIEW_ALL)
            payload = lastView.get("payload")
            if viewType == VIEW_FOLDER:
                restoredView = (VIEW_FOLDER, list(payload) if isinstance(payload, list) else [])
            elif viewType in (VIEW_KIND, VIEW_TAG):
                restoredView = (viewType, str(payload or ""))
            elif viewType in (VIEW_FAVORITE, VIEW_RECENT):
                restoredView = (viewType, None)

        self._sortKey = str(self._config.get("sortKey", "updated"))
        if self._sortKey not in self._actions.sortModeActions:
            self._sortKey = "updated"
        self._syncSortActions()

        viewMode = str(self._config.get("viewMode", VIEW_MODE_GRID))
        if viewMode not in styles.VIEW_MODES:
            viewMode = VIEW_MODE_GRID
        for modeId, action in self._actions.viewModeActions.items():
            action.setChecked(modeId == viewMode)
        self._applyViewModeLayout(viewMode)
        self._syncViewModeControls(viewMode)
        self._config["viewMode"] = viewMode
        self._applyTheme(self._theme, persist=False)
        previewSplit = self._config.get("previewSplit")
        if isinstance(previewSplit, list):
            self._preview.setSplitSizes(previewSplit)
        self._viewMode = restoredView
        self._refreshing = False

    # ------------------------------------------------------------------ 载入

    def loadLibrary(self) -> None:
        """
        加载素材库并刷新全部界面。

        :raises LibraryError: 库无法加载
        """
        self._repository.load()
        # 缺失检查放到后台线程：3000+ 条逐个 stat 会让刷新卡住数秒
        self._refreshAll()
        self._startMissingCheck()
        self._startHashFill()

    def _startMissingCheck(self) -> None:
        """启动后台缺失检查（幂等：先中断上一个）。"""
        if self._missingWorker is not None and self._missingWorker.isRunning():
            self._missingWorker.requestInterruption()
            self._missingWorker.wait(300)
        entries = [
            (material.id, material.file)
            for material in self._repository.getMaterials()
            if material.isFileKind() and material.file
        ]
        if not entries:
            return
        worker = MissingCheckWorker(self._repository.getLibraryRoot(), entries, self)
        worker.finishedWithResult.connect(self._onMissingCheckFinished)
        worker.finished.connect(worker.deleteLater)
        self._missingWorker = worker
        worker.start()

    def _onMissingCheckFinished(self, missingIds: set) -> None:
        """
        应用后台检查结果并刷新丢失标记。

        :param missingIds: 缺失的素材编码集合
        """
        changed = self._repository.applyMissingFlags(set(missingIds))
        self._missingWorker = None
        if changed:
            self._model.refreshMissingRows()
            self._updateStatus()
            self._updateActionStates()

    def _refreshAll(self) -> None:
        """重建导航树并按当前条件重新筛选。"""
        self._refreshing = True
        try:
            self._nav.setData(
                self._repository.getFolderNodes(),
                self._repository.getUncategorizedCount(),
                self._repository.getTagCounts(),
                self._theme,
                self._savedSearches,
                self._tagColors,
                self._repository.getFolderStats(),
            )
            self._nav.selectContext(self._buildNavContext())
        finally:
            self._refreshing = False
        self._syncViewActions()
        self._applyFilter()

    # ------------------------------------------------------------------ 筛选

    def _buildNavContext(self) -> dict:
        """
        把当前视图上下文转成导航树可识别的结构。

        :return: 上下文字典
        """
        viewType, payload = self._viewMode
        if viewType == VIEW_FOLDER:
            return {"type": VIEW_FOLDER, "path": list(payload or [])}
        if viewType in (VIEW_KIND, VIEW_TAG):
            return {"type": viewType, "payload": str(payload or "")}
        return {"type": viewType, "payload": None}

    def _collectMaterials(self) -> list:
        """
        按当前视图、搜索词、标签与高级条件收集素材。

        :return: 素材列表
        """
        viewType, payload = self._viewMode
        if viewType == VIEW_FOLDER:
            folderPath = list(payload or [])
            return self._repository.query(
                self._searchText, folderPath, set(), [], self._condition,
                sortKey=self._sortKey,
            )

        if viewType == VIEW_KIND:
            kinds = {str(payload)} if payload else set()
            return self._repository.query(
                self._searchText, None, kinds, [], self._condition,
                sortKey=self._sortKey,
            )

        if viewType == VIEW_TAG:
            # 标签支持层级（`MC/物品/工具`）：点父级标签时命中整棵子树
            return self._repository.query(
                self._searchText, None, set(), [], self._condition,
                sortKey=self._sortKey, tagPrefix=str(payload or ""),
            )

        if viewType == VIEW_FAVORITE:
            result = self._repository.query(
                self._searchText, None, set(), [], self._condition,
                sortKey=self._sortKey,
            )
            return [material for material in result if material.favorite]

        if viewType == VIEW_RECENT:
            filtered = self._repository.query(
                self._searchText, None, set(), [], self._condition,
                sortKey=self._sortKey,
            )
            order = {material.id: index for index, material
                     in enumerate(self._repository.getRecentMaterials(9999))}
            result = [material for material in filtered if material.id in order]
            result.sort(key=lambda item: order[item.id])
            return result

        return self._repository.query(
            self._searchText, None, set(), [], self._condition, sortKey=self._sortKey
        )

    def _applyFilter(self) -> None:
        """按当前视图、搜索词、标签与高级条件刷新素材列表。"""
        materials = self._collectMaterials()
        self._model.setMaterials(materials)
        self._tableView.setColumnHidden(
            COLUMN_DURATION, not any(item.durationMs for item in materials)
        )
        self._tableView.setColumnHidden(
            COLUMN_RATING, not any(item.rating for item in materials)
        )
        self._restoreSelection()
        self._updateEmptyState(materials)
        self._updateStatus()
        self._updateActionStates()

    def _onSearchChanged(self, text: str) -> None:
        """
        搜索框变化：防抖后再过滤。

        :param text: 搜索词
        """
        self._searchText = text.strip()
        self._searchDebounce.start()

    def _onAdvancedFilter(self) -> None:
        """打开高级筛选面板。"""
        dialog = FilterPanel(self._condition, self)
        dialog.conditionChanged.connect(self._onConditionChanged)
        dialog.exec_()
        self._applyFilter()

    def _onConditionChanged(self, condition: FilterCondition) -> None:
        """
        接收高级筛选面板的条件变化。

        :param condition: 新条件
        """
        self._condition = condition
        self._applyFilter()

    def _onClearFilter(self) -> None:
        """清除搜索词与全部高级条件。"""
        self._condition.reset()
        self._explorerBar.getSearchBox().setText("")
        self._searchText = ""
        self._applyFilter()
        self.statusBar().showMessage("已清除筛选", styles.STATUS_MESSAGE_MS)

    # ------------------------------------------------------------------ 导航

    def _onNavSelectionChanged(self, viewType: str, payload) -> None:
        """
        导航树切换视图。

        :param viewType: 视图类型
        :param payload: 文件夹路径 / 类型标识 / 标签名
        """
        if self._refreshing:
            return
        if viewType == VIEW_SAVED:
            self._applySavedSearch(str(payload or ""))
            return
        if viewType == VIEW_FOLDER:
            self._viewMode = (VIEW_FOLDER, list(payload or []))
        elif viewType in (VIEW_KIND, VIEW_TAG):
            self._viewMode = (viewType, str(payload or ""))
        else:
            self._viewMode = (viewType, None)
        self._config["lastView"] = {
            "type": self._viewMode[0], "payload": self._viewMode[1],
        }
        self._scheduleConfigSave()
        self._syncViewActions()
        self._applyFilter()

    def _setViewModeType(self, viewType: str, payload) -> None:
        """
        菜单切换视图类型（与导航树保持一致）。

        :param viewType: 视图类型
        :param payload: 类型标识或标签名
        """
        self._viewMode = (viewType, payload)
        self._config["lastView"] = {"type": viewType, "payload": payload}
        self._scheduleConfigSave()
        self._nav.selectContext(self._buildNavContext())
        self._syncViewActions()
        self._applyFilter()

    def _onTagColorRequested(self, tagPath: str) -> None:
        """
        为标签设置颜色（右键菜单入口）。

        :param tagPath: 完整标签路径
        """
        current = QColor(self._tagColors.get(tagPath, "")) if self._tagColors.get(tagPath) else QColor()
        color = QColorDialog.getColor(
            current, self, f"为「{tagPath}」选择颜色"
        )
        if not color.isValid():
            return
        self._tagColors[tagPath] = color.name()
        self._persistTagColors()
        self._refreshAll()
        self.statusBar().showMessage(
            f"已设置标签「{tagPath}」的颜色", styles.STATUS_MESSAGE_MS
        )

    def _persistTagColors(self) -> None:
        """把标签颜色写入配置并立即落盘。"""
        self._config["tagColors"] = dict(self._tagColors)
        self._saveConfigNow()

    def _onSaveSearch(self) -> None:
        """把当前搜索词与高级筛选条件保存为智能集合。"""
        if not self._searchText.strip() and not self._condition.isActive():
            QMessageBox.information(
                self, "保存搜索", "当前没有搜索词或筛选条件，无需保存。"
            )
            return
        suggested = self._searchText.strip() or "智能集合"
        name, ok = QInputDialog.getText(self, "保存为智能集合", "名称：", text=suggested)
        name = name.strip()
        if not ok or not name:
            return
        entry = {
            "name": name,
            "searchText": self._searchText.strip(),
            "condition": self._condition.toDict(),
        }
        self._savedSearches = [
            item for item in self._savedSearches if item.get("name") != name
        ]
        self._savedSearches.append(entry)
        self._persistSavedSearches()
        self._refreshAll()
        self.statusBar().showMessage(f"已保存智能集合「{name}」", styles.STATUS_MESSAGE_MS)

    def _applySavedSearch(self, name: str) -> None:
        """
        应用智能集合：还原搜索词与筛选条件。

        :param name: 集合名称
        """
        entry = next(
            (item for item in self._savedSearches if item.get("name") == name), None
        )
        if entry is None:
            return
        self._condition = FilterCondition.fromDict(entry.get("condition") or {})
        self._searchText = str(entry.get("searchText") or "")
        self._explorerBar.getSearchBox().setText(self._searchText)
        self._viewMode = (VIEW_ALL, None)
        self._config["lastView"] = {"type": VIEW_ALL, "payload": None}
        self._syncViewActions()
        self._applyFilter()
        self.statusBar().showMessage(f"已应用智能集合「{name}」", styles.STATUS_MESSAGE_MS)

    def _onManageSavedSearches(self) -> None:
        """管理智能集合：选择并删除。"""
        if not self._savedSearches:
            QMessageBox.information(self, "智能集合", "还没有保存过智能集合。")
            return
        names = [str(item.get("name")) for item in self._savedSearches]
        name, ok = QInputDialog.getItem(
            self, "管理智能集合", "选择要删除的集合：", names, 0, False
        )
        if not ok or not name:
            return
        self._savedSearches = [
            item for item in self._savedSearches if item.get("name") != name
        ]
        self._persistSavedSearches()
        self._refreshAll()
        self.statusBar().showMessage(f"已删除智能集合「{name}」", styles.STATUS_MESSAGE_MS)

    def _persistSavedSearches(self) -> None:
        """把智能集合写入配置并立即落盘。"""
        self._config["savedSearches"] = self._savedSearches
        self._saveConfigNow()

    def _retargetTagView(self, oldTag: str, newTag: str) -> None:
        """
        标签重命名后让当前标签视图跟随新名字。

        :param oldTag: 旧标签
        :param newTag: 新标签
        """
        if self._viewMode == (VIEW_TAG, oldTag):
            self._viewMode = (VIEW_TAG, newTag)
            self._config["lastView"] = {"type": VIEW_TAG, "payload": newTag}
            self._refreshAll()

    def _syncViewActions(self) -> None:
        """让「视图」菜单的单选项与当前视图上下文一致。"""
        viewType, payload = self._viewMode
        actions = self._actions
        for action in actions.kindActions:
            action.setChecked(viewType == VIEW_KIND and str(action.data()) == str(payload))
        actions.kindAll.setChecked(viewType == VIEW_ALL)
        actions.favoriteOnly.setChecked(viewType == VIEW_FAVORITE)
        actions.recentOnly.setChecked(viewType == VIEW_RECENT)

    def _onTogglePreview(self, visible: bool) -> None:
        """
        显示或隐藏预览区。

        :param visible: 是否显示
        """
        self._previewDock.setVisible(visible)
        self._config["showPreview"] = bool(visible)
        self._savePanelState()
        self._scheduleConfigSave()

    def _onNavDockVisibility(self, visible: bool) -> None:
        """
        导航面板被关闭 / 打开时同步菜单勾选态。

        :param visible: 是否可见
        """
        self._actions.toggleNavArea.blockSignals(True)
        self._actions.toggleNavArea.setChecked(visible)
        self._actions.toggleNavArea.blockSignals(False)
        self._savePanelState()

    def _onPreviewDockVisibility(self, visible: bool) -> None:
        """
        用户直接关闭 / 拖出预览面板时同步菜单勾选态。

        :param visible: 是否可见
        """
        if self._actions.togglePreview.isChecked() != visible:
            self._actions.togglePreview.setChecked(visible)
        self._savePanelState()
        self._scheduleConfigSave()

    def _onToggleNavArea(self, visible: bool) -> None:
        """
        显示或隐藏左侧导航区。

        :param visible: 是否显示
        """
        self._navDock.setVisible(visible)
        self._savePanelState()
        self._scheduleConfigSave()

    def _onToggleStatusBar(self, visible: bool) -> None:
        """
        显示或隐藏状态栏。

        :param visible: 是否显示
        """
        self.statusBar().setVisible(visible)
        self._savePanelState()
        self._scheduleConfigSave()

    def _savePanelState(self) -> None:
        """把面板可见性写入配置。"""
        self._config["panels"] = {
            "nav": self._nav.isVisible(),
            "preview": self._previewDock.isVisible(),
            "statusBar": self.statusBar().isVisible(),
        }

    def _applyLayoutPreset(self, preset: str) -> None:
        """
        应用面板布局预设。

        :param preset: browse（全开）/ review（隐藏导航）/ compact（只留素材区）
        """
        presets = {
            "browse": (True, True, True),
            "review": (False, True, True),
            "compact": (False, False, False),
        }
        showNav, showPreview, showStatus = presets.get(preset, presets["browse"])
        # 直接设勾选态会触发各自的 toggled 槽，从而统一走同一条应用路径
        self._actions.toggleNavArea.setChecked(showNav)
        self._actions.togglePreview.setChecked(showPreview)
        self._actions.toggleStatusBar.setChecked(showStatus)
        self._navDock.setVisible(showNav)
        self._previewDock.setVisible(showPreview)
        self.statusBar().setVisible(showStatus)
        self._savePanelState()
        self._scheduleConfigSave()
        labels = {"browse": "浏览布局", "review": "审阅布局", "compact": "紧凑布局"}
        self.statusBar().showMessage(
            f"已切换{labels.get(preset, preset)}", styles.STATUS_MESSAGE_MS
        )

    # ------------------------------------------------------------------ 选择与预览

    def _getActiveView(self) -> QListView:
        """
        返回当前显示的视图。

        :return: 网格或表格视图
        """
        return self._tableView if self._viewStack.currentIndex() == INDEX_LIST else self._gridView

    def _getCurrentMaterial(self) -> Material | None:
        """
        返回当前选中素材。

        :return: 素材对象，无选中时为 None
        """
        if not self._currentMaterialId:
            return None
        return self._repository.getMaterial(self._currentMaterialId)

    def _getSelectedIds(self, preferSelection: bool = True) -> list[str]:
        """
        返回选中素材的编码列表。

        图标视图走 `selectedIndexes()` 过滤第 0 列（IconMode 不支持行选择，
        `selectedRows` 恒为空）；表格视图走 `selectedRows(0)`，避免
        `selectedIndexes` 返回「行 × 全部列」的 2.4 万个索引。
        行号收集后交给模型一次取出编码，避免数千次跨语言调用。

        :param preferSelection: 无选中时是否回退到当前项
        :return: 编码列表
        """
        view = self._getActiveView()
        model = view.selectionModel()
        # 表格用 selectedRows(0)（selectedIndexes 会返回行×全列，2.4 万个）；
        # 但 IconMode 的列表视图不支持「行选择」，selectedRows 恒为空——
        # 必须改走 selectedIndexes 过滤第 0 列，否则多选会被当成 1 条。
        if isinstance(view, QTableView):
            rows = [index.row() for index in model.selectedRows(0)]
        else:
            rows = [index.row() for index in model.selectedIndexes() if index.column() == 0]
        ids = self._model.idsAtRows(rows)
        if not ids and preferSelection and self._currentMaterialId:
            ids = [self._currentMaterialId]
        return ids

    def _selectedCount(self) -> int:
        """
        取选中数，带短时缓存。

        全选时 `currentChanged` 与 `selectionChanged` 会连着触发，
        每次都重算选中集（3000 项约 60ms）纯属浪费。
        """
        now = time.monotonic()
        if self._selCountCache is not None and now - self._selCountAt < SELECTION_CACHE_MS / 1000:
            return self._selCountCache
        count = len(self._getSelectedIds())
        self._selCountCache = count
        self._selCountAt = now
        return count

    def _getSelectedMaterials(self) -> list:
        """
        返回当前选中的素材对象。

        走仓储的批量查询（单遍建索引），而不是逐条 `getMaterial`——
        后者在 3000 条全选时是 O(n²)，实测要数秒。

        :return: 素材列表
        """
        return self._repository.getMaterialsByIds(self._getSelectedIds())

    def _onCurrentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:
        """
        选中项变化时刷新预览。

        :param current: 新索引
        :param previous: 旧索引
        """
        self._selCountCache = None
        material = self._model.materialAt(current.row()) if current.isValid() else None
        self._currentMaterialId = material.id if material else None
        if self._selectedCount() >= 2:
            # 多选时交给节流器统一刷新，避免与 selectionChanged 重复构建
            self._selectionRefreshTimer.start()
            self._updateActionStates()
            return
        resumePosition = 0
        if material is not None and material.isFileKind():
            positions = self._config.get("playbackPositions") or {}
            resumePosition = int(positions.get(material.id, 0))
        self._preview.showMaterial(material, resumePosition)
        self._updateActionStates()

    def _onSelectionChanged(self, selected, deselected=None) -> None:
        """
        选择集变化：多选（≥2）时把预览区切到选中集缩略图条。

        只由 `selectionChanged` 触发还不够——Ctrl+A 全选不会移动当前项；
        这里与 `_onCurrentChanged` 的分流共同覆盖两种路径。

        :param selected: 新增选择
        :param deselected: 取消的选择
        """
        if self._refreshing:
            return
        self._selCountCache = None
        self._selectionRefreshTimer.start()

    def _refreshSelectionPreview(self) -> None:
        """节流后的选择集刷新：多选时把预览区切到选中集缩略图条。"""
        if self._refreshing:
            return
        if self._selectedCount() >= 2:
            self._preview.showMultipleSelection(
                self._getSelectedMaterials(), self._theme
            )

    def _restoreSelection(self) -> None:
        """尽量保持选中项与滚动位置。"""
        targetId = self._currentMaterialId
        view = self._getActiveView()
        if targetId is None:
            return
        for row in range(self._model.rowCount()):
            material = self._model.materialAt(row)
            if material is not None and material.id == targetId:
                index = self._model.index(row, 0)
                view.setCurrentIndex(index)
                return

    def _onReviewMode(self) -> None:
        """进入全屏审阅模式（从当前视图的素材序列开始）。"""
        materials = [
            self._model.materialAt(row)
            for row in range(self._model.rowCount())
            if self._model.materialAt(row) is not None
        ]
        if not materials:
            QMessageBox.information(self, "审阅模式", "当前视图没有可审阅的素材。")
            return
        startIndex = 0
        if self._currentMaterialId:
            for index, material in enumerate(materials):
                if material.id == self._currentMaterialId:
                    startIndex = index
                    break
        window = ReviewWindow(
            materials, startIndex, self._repository.getLibraryRoot(), self._theme, self
        )
        window.flagChanged.connect(self._onReviewFlagChanged)
        window.closedByUser.connect(self._onReviewClosed)
        self._reviewWindow = window
        window.fitToParent()
        window.show()
        window.raise_()
        window.setFocus()

    def _onReviewFlagChanged(self, materialId: str, flag: str) -> None:
        """
        审阅窗口修改标记后落盘。

        :param materialId: 素材编码
        :param flag: pick / reject / 空
        """
        if self._repository.setFlag(materialId, flag):
            self._saveNow()
            label = {"pick": "已选取", "reject": "已排除"}.get(flag, "已清除标记")
            self.statusBar().showMessage(label, styles.STATUS_MESSAGE_MS)

    def _onReviewClosed(self) -> None:
        """阅览模式关闭：销毁覆盖层、刷新列表，并把焦点交回素材区。"""
        window = self._reviewWindow
        self._reviewWindow = None
        if window is not None:
            window.hide()
            window.deleteLater()
        self._applyFilter()
        # 延迟设置焦点：覆盖层关闭与模型重建都会让 Qt 自己重分配焦点
        # （实测会落到搜索框），必须在两者都完成后再抢回来。
        QTimer.singleShot(60, self._focusMaterialArea)

    def _focusMaterialArea(self, attempts: int = 6) -> None:
        """
        把键盘焦点交给当前素材视图（带重试）。

        :param attempts: 剩余重试次数
        """
        view = self._getActiveView()
        view.setFocus(Qt.OtherFocusReason)
        if QApplication.focusWidget() is view or attempts <= 0:
            return
        QTimer.singleShot(80, lambda: self._focusMaterialArea(attempts - 1))

    def _isInside(self, widget, container) -> bool:
        """
        判断某个控件是否位于指定容器内（含深层子控件）。

        :param widget: 控件
        :param container: 容器
        :return: 在容器内返回 True
        """
        current = widget
        while current is not None:
            if current is container:
                return True
            current = current.parentWidget()
        return False

    def keyPressEvent(self, event) -> None:
        """
        空格按焦点分流：素材区 → 审阅，预览区 → 播放 / 暂停。

        不能只靠 QAction 的快捷键：`QListView` / `QTableView` 会在
        `shortcutOverride` 阶段吃掉空格，导致「必须点菜单」；而同一个
        快捷键绑两个 QAction 又会触发 Qt 的 ambiguous shortcut（两个都
        不响应）。所以空格统一在这里按焦点判断。

        :param event: 键盘事件
        """
        if event.key() == Qt.Key_Space:
            focus = QApplication.focusWidget()
            if isinstance(focus, QLineEdit):
                super().keyPressEvent(event)
                return
            if self._reviewWindow is not None:
                event.accept()
                return
            if focus is not None and self._isInside(focus, self._previewDock):
                self._preview.togglePlayback()
                event.accept()
                return
            self._onReviewMode()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        """
        主窗口尺寸变化时让审阅层与网格布局跟随。

        :param event: 尺寸事件
        """
        if self._reviewWindow is not None:
            self._reviewWindow.fitToParent()
        super().resizeEvent(event)
        QTimer.singleShot(0, self._updateGridMetrics)
        # 审阅覆盖层要跟随主窗口尺寸，否则缩放窗口后会出现空白边
        if self._reviewWindow is not None and self._reviewWindow.isVisible():
            self._reviewWindow.setGeometry(self.rect())

    def _onRatingChanged(self, materialId: str, rating: int) -> None:
        """
        预览区修改评分时落盘，不打乱列表排序。

        :param materialId: 素材编码
        :param rating: 0–5
        """
        if not materialId:
            return
        if self._repository.setRating(materialId, rating):
            self._saveNow()
            stars = "★" * rating if rating else "未评分"
            self.statusBar().showMessage(f"评分已保存：{stars}", styles.STATUS_MESSAGE_MS)

    # ------------------------------------------------------------------ 视图模式

    def _syncViewModeControls(self, mode: str) -> None:
        """
        同步状态栏按钮与视图菜单的勾选态。

        :param mode: 视图模式标识
        """
        for modeId, button in self._quickButtons.items():
            button.setChecked(modeId == mode)
        for modeId, action in self._actions.viewModeActions.items():
            if modeId != mode:
                action.setChecked(False)

    def _applyViewModeLayout(self, mode: str) -> None:
        """
        把视图模式落到列表视图与委托。

        :param mode: 视图模式标识
        """
        if mode not in styles.VIEW_MODES:
            mode = VIEW_MODE_GRID
        _label, kind, baseSize = styles.VIEW_MODES[mode]
        self._gridDelegate.setMode("list" if kind == "list" else kind)
        if kind == "detail":
            self._viewStack.setCurrentIndex(INDEX_LIST)
            return
        self._viewStack.setCurrentIndex(INDEX_GRID)

        scale = max(0.5, int(self._config.get("thumbSize", 160)) / 160)
        iconSize = max(16, int(baseSize * scale))
        view = self._gridView
        if kind == "list":
            view.setViewMode(QListView.ListMode)
            view.setGridSize(QSize(styles.SEARCH_BOX_WIDTH, 26))
            view.setIconSize(QSize(iconSize, iconSize))
        else:
            view.setViewMode(QListView.IconMode)
            view.setIconSize(QSize(iconSize, iconSize))
        self._model.setIconSize(iconSize)
        self._gridCellWidth = 0
        self._gridCellHeight = 0
        # 不能立即重算：视图堆叠刚切页时视口宽度还是旧值，
        # 均分会按过期宽度算出过窄的格子。延迟到布局完成后重算。
        QTimer.singleShot(0, self._updateGridMetrics)

    def _setViewMode(self, mode: str) -> None:
        """
        切换视图模式并保持选中项。

        :param mode: 视图模式标识（见 `styles.VIEW_MODES`）
        """
        if mode not in styles.VIEW_MODES:
            mode = VIEW_MODE_GRID
        _label, kind, _base = styles.VIEW_MODES[mode]
        index = INDEX_LIST if kind == "detail" else INDEX_GRID
        # 同步放在提前返回之前：启动恢复视图时模式未变，
        # 否则状态栏按钮会停留在都不勾选的状态。
        self._syncViewModeControls(mode)
        for modeId, action in self._actions.viewModeActions.items():
            action.setChecked(modeId == mode)
        self._applyViewModeLayout(mode)
        if self._viewStack.currentIndex() == index:
            self._restoreSelection()
            self._config["viewMode"] = mode
            self._scheduleConfigSave()
            return
        self._viewStack.setCurrentIndex(index)
        self._restoreSelection()
        self._config["viewMode"] = mode
        self._scheduleConfigSave()

    def _setSortKey(self, sortKey: str) -> None:
        """
        设置查询排序键并刷新列表。

        :param sortKey: updated / name / rating / usage
        """
        if sortKey not in self._actions.sortModeActions:
            sortKey = "updated"
        self._sortKey = sortKey
        self._config["sortKey"] = sortKey
        for modeId, action in self._actions.sortModeActions.items():
            action.setChecked(modeId == sortKey)
        self._scheduleConfigSave()
        self._applyFilter()

    def _syncSortActions(self) -> None:
        """按配置同步排序方式菜单的勾选态。"""
        for modeId, action in self._actions.sortModeActions.items():
            action.setChecked(modeId == self._sortKey)

    def _updateGridMetrics(self) -> None:
        """
        按视口宽度均分网格单元，消除右侧残留空白。

        单元格宽度固定时，栏宽往往不是格宽的整数倍，右侧会长期空出一条。
        这里按列数均分，使每行正好铺满。

        设定 `gridSize` 会再次触发视口重排，因此用标志避免递归。
        """
        if getattr(self, "_updatingGridMetrics", False):
            return
        gridView = getattr(self, "_gridView", None)
        if gridView is None:
            return
        available = gridView.viewport().width()
        if available <= 0:
            return

        iconSize = self._model.getIconSize()
        scrollBarWidth = gridView.verticalScrollBar().sizeHint().width()
        mode = self._gridDelegate._mode
        if mode == "list":
            # 列表模式为单列布局：行宽撑满视口，行高容纳小图标
            rowHeight = max(30, iconSize.height() + 10)
            gridView.setGridSize(QSize(max(1, available), rowHeight))
            return
        if mode == "tile":
            minimumCell = 300
            cellHeight = 72
        elif mode == "content":
            minimumCell = max(360, iconSize.width() * 2 + 40)
            cellHeight = iconSize.height() + 30
        else:
            minimumCell = max(80, iconSize.width() + 2 * styles.MARGIN_BLOCK)
            cellHeight = iconSize.height() + 48

        # 必须扣掉两样东西，否则算出来的列数比实际能放下的多一列：
        # 1）垂直滚动条宽度；2）`QListView` 在 IconMode 下自带的左右各 10px 边距
        usable = max(
            available - scrollBarWidth - 2 * styles.GRID_VIEW_MARGIN, minimumCell
        )
        columns = max(1, usable // minimumCell)
        cellWidth = max(usable // columns, 1)
        if (
            cellWidth == self._gridCellWidth
            and cellHeight == self._gridCellHeight
        ):
            return
        self._updatingGridMetrics = True
        try:
            self._gridCellWidth = cellWidth
            self._gridCellHeight = cellHeight
            gridView.setGridSize(QSize(cellWidth, cellHeight))
        finally:
            self._updatingGridMetrics = False

    # ------------------------------------------------------------------ 状态栏

    def _updateStatus(self) -> None:
        """刷新状态栏统计文本。"""
        stats = self._repository.getStatistics()
        total = stats.get("total", 0)
        shown = self._model.rowCount()
        parts = [f"共 {total} 项"]
        if shown != total:
            parts.append(f"命中 {shown} 项")
        parts.append(f"存储 {formats.formatSize(stats.get('bytes', 0))}")
        if stats.get("missing"):
            parts.append(f"丢失 {stats['missing']} 项")
        viewText = self._describeCurrentView()
        if viewText:
            parts.append(f"当前：{viewText}")
        if self._searchText.strip():
            parts.append(f'搜索「{self._searchText.strip()}」')
        if self._condition.isActive():
            parts.append(f"条件 {self._condition.getActiveCount()} 项")
        parts.append(f"排序：{styles.SORT_LABELS.get(self._sortKey, self._sortKey)}")
        self._statusLabel.setText(" · ".join(parts))

    def _describeCurrentView(self) -> str:
        """
        生成当前视图的可读描述。

        :return: 文本
        """
        viewType, payload = self._viewMode
        if viewType == VIEW_FOLDER:
            return " / ".join(payload) if payload else appConfig.UNCATEGORIZED_LABEL
        if viewType == VIEW_KIND:
            return {appConfig.KIND_IMAGE: "图片", appConfig.KIND_VIDEO: "视频",
                    appConfig.KIND_AUDIO: "音频", appConfig.KIND_CODE: "代码"}.get(
                str(payload), "全部素材")
        if viewType == VIEW_TAG:
            return f"#{payload}"
        if viewType == VIEW_FAVORITE:
            return "收藏"
        if viewType == VIEW_RECENT:
            return "最近使用"
        if viewType == VIEW_SAVED:
            return f"智能集合：{payload}"
        return "全部素材"

    def _updateActionStates(self) -> None:
        """按选中数量启用或禁用相关菜单项。"""
        selectedCount = self._selectedCount()
        material = self._getCurrentMaterial()
        actions = self._actions
        hasSelection = selectedCount >= 1
        actions.copyMaterial.setEnabled(
            material is not None and material.kind in (appConfig.KIND_IMAGE, appConfig.KIND_CODE)
        )
        actions.copyFile.setEnabled(
            any(item.isFileKind() and not item.missing for item in self._getSelectedMaterials())
        )
        actions.editMeta.setEnabled(hasSelection and selectedCount == 1)
        actions.moveToFolder.setEnabled(hasSelection)
        actions.replaceContent.setEnabled(
            material is not None and material.isFileKind() and selectedCount == 1
        )
        actions.batchEdit.setEnabled(selectedCount >= 2)
        actions.deleteMaterial.setEnabled(hasSelection)
        actions.setCover.setEnabled(material is not None and material.kind == appConfig.KIND_IMAGE)
        actions.openExternal.setEnabled(material is not None and material.isFileKind())
        actions.playPause.setEnabled(material is not None and material.isFileKind())
        actions.stopPlayback.setEnabled(material is not None and material.isFileKind())

    def _onEmptyAction(self) -> None:
        """空状态页主按钮：按当前场景执行导入、清空筛选或回到全部素材。"""
        if self._emptyAction == "clear":
            self._onClearFilter()
        elif self._emptyAction == "all":
            self._setViewModeType(VIEW_ALL, None)
        else:
            self._onImportFiles()

    def _updateEmptyState(self, materials: list) -> None:
        """
        按当前条件切换素材区与空状态文案。

        :param materials: 本次筛选结果
        """
        if materials:
            self._materialArea.setCurrentIndex(0)
            return
        total = len(self._repository.getMaterials())
        viewType, _payload = self._viewMode
        hasFilter = bool(
            self._searchText.strip()
            or self._condition.isActive()
            or self._searchText
        )
        if total == 0:
            self._emptyLabel.setText("还没有素材")
            self._emptyHint.setText("把文件拖进来，或用「文件 → 导入文件」")
            self._emptyAction = "import"
            self._emptyButton.setText("导入文件")
        elif hasFilter:
            self._emptyLabel.setText("未找到匹配的素材")
            self._emptyHint.setText("试试更换关键词，或清空筛选条件")
            self._emptyAction = "clear"
            self._emptyButton.setText("清空筛选")
        elif viewType == VIEW_FOLDER:
            self._emptyLabel.setText("这个文件夹没有直属素材")
            self._emptyHint.setText(
                "子文件夹里的素材不会显示在这里——展开左侧的子文件夹，"
                "或点「查看全部素材」"
            )
            self._emptyAction = "all"
            self._emptyButton.setText("查看全部素材")
        else:
            self._emptyLabel.setText("没有可显示的素材")
            self._emptyHint.setText("试试「全部素材」或清空筛选条件")
            self._emptyAction = "clear"
            self._emptyButton.setText("清空筛选")
        self._materialArea.setCurrentIndex(1)


    # ------------------------------------------------------------------ 导入

    def _onImportFiles(self) -> None:
        """菜单「导入文件」：多选文件导入当前分类。"""
        files, _filter = QFileDialog.getOpenFileNames(self, "导入文件", "", "所有文件 (*.*)")
        if not files:
            return
        category = self._currentImportCategory()
        self._startImport([Path(item) for item in files], category)

    def _onImportFolder(self) -> None:
        """菜单「导入文件夹」：递归扫描后按相对路径建立分类。"""
        folder = QFileDialog.getExistingDirectory(self, "导入文件夹")
        if not folder:
            return
        root = Path(folder)
        plan = scanFiles(
            [path for path in root.rglob("*") if path.is_file()],
            appConfig.MAX_FILE_SIZE,
        )
        if not plan.known and not plan.unknown:
            QMessageBox.information(self, "导入文件夹", "该文件夹里没有可导入的文件。")
            return
        categories: dict[Path, list[str]] = {}
        base = self._currentImportCategory()
        for filePath in plan.known + plan.unknown:
            try:
                relative = filePath.parent.relative_to(root)
            except ValueError:
                relative = Path()
            categories[filePath] = base + [part for part in relative.parts]
        self._startImport(plan.known + plan.unknown, base, categories)

    def _currentImportCategory(self) -> list[str]:
        """
        返回导入时的默认分类（当前选中文件夹，否则未分类）。

        :return: 分类路径
        """
        viewType, payload = self._viewMode
        if viewType == VIEW_FOLDER:
            return list(payload or [])
        return []

    def _startImport(
        self,
        files: list[Path],
        categoryPath: list[str],
        categories: dict[Path, list[str]] | None = None,
    ) -> None:
        """
        启动导入工作线程并显示进度对话框。

        :param files: 待导入文件
        :param categoryPath: 默认分类
        :param categories: 按文件覆盖的分类映射
        """
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, "导入进行中", "请等待当前导入完成。")
            return
        vault = FileVault(self._repository.getLibraryRoot())
        worker = ImportWorker(
            files,
            categoryPath,
            self._repository.getExistingHashes(),
            vault,
            appConfig.MAX_FILE_SIZE,
            categories,
            self,
        )

        dialog = QProgressDialog("正在导入…", "取消", 0, len(files), self)
        dialog.setWindowTitle("导入素材")
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        self._progressDialog = dialog

        worker.progressChanged.connect(self._onImportProgress)
        worker.importCompleted.connect(self._onImportCompleted)
        worker.finished.connect(worker.deleteLater)
        dialog.canceled.connect(worker.cancel)
        self._worker = worker
        worker.start()
        dialog.show()

    def _onImportProgress(self, done: int, total: int, name: str) -> None:
        """
        更新导入进度。

        :param done: 已完成数
        :param total: 总数
        :param name: 当前文件名
        """
        if self._progressDialog is None:
            return
        self._progressDialog.setMaximum(max(1, total))
        self._progressDialog.setValue(done)
        self._progressDialog.setLabelText(f"正在导入：{name}")

    def _onImportCompleted(self, materials: list, result) -> None:
        """
        导入完成：入库、刷新、汇总提示。

        :param materials: 新素材
        :param result: 导入统计
        """
        if self._progressDialog is not None:
            self._progressDialog.close()
            self._progressDialog.deleteLater()
            self._progressDialog = None
        self._worker = None
        if materials:
            self._repository.addMaterials(materials)
            self._saveNow()
            self._refreshAll()
        summary = result.getSummaryText() if hasattr(result, "getSummaryText") else ""
        self.statusBar().showMessage(f"导入完成：{summary}", styles.STATUS_MESSAGE_MS * 2)
        if self._closeAfterImport:
            self._closeAfterImport = False
            self.close()

    def _onNewCodeMaterial(self) -> None:
        """菜单「新建代码素材」。"""
        dialog = CodeMaterialDialog(
            self._theme,
            self._getFolderOptions(),
            None,
            self._currentImportCategory(),
            self,
        )
        if dialog.exec_() != CodeMaterialDialog.Accepted:
            return
        material = self._repository.createCodeMaterial(
            name=dialog.getName(),
            content=dialog.getContent(),
            language=dialog.getLanguage(),
            categoryPath=dialog.getCategoryPath(),
            tags=dialog.getTags(),
            note=dialog.getNote(),
        )
        if material is None:
            QMessageBox.warning(self, "无法新建", "代码素材创建失败，请检查名称与内容。")
            return
        self._saveNow()
        self._refreshAll()
        self._currentMaterialId = material.id
        self._restoreSelection()
        self.statusBar().showMessage(f"已新建代码素材「{material.name}」", styles.STATUS_MESSAGE_MS)

    def _onImportLibrary(self) -> None:
        """菜单「导入素材库」：从 zip 恢复。"""
        fileName, _filter = QFileDialog.getOpenFileName(
            self, "导入素材库", "", "素材库压缩包 (*.zip)"
        )
        if not fileName:
            return
        answer = QMessageBox.question(
            self,
            "导入素材库",
            "将把压缩包内的素材合并进当前库（同哈希的素材自动跳过）。继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            from app.storage.libraryIo import importLibrary

            result = importLibrary(Path(fileName), self._repository)
        except (LibraryError, OSError) as error:
            QMessageBox.critical(self, "导入失败", f"素材库导入失败：\n{error}")
            return
        self._saveNow()
        self._refreshAll()
        QMessageBox.information(
            self, "导入完成",
            f"导入 {getattr(result, 'imported', 0)} 条，"
            f"跳过重复 {getattr(result, 'duplicated', 0)} 条。",
        )

    def _onExportLibrary(self) -> None:
        """菜单「导出素材库」：整库打包为 zip。"""
        fileName, _filter = QFileDialog.getSaveFileName(
            self, "导出素材库", str(Path.home() / "素材库.zip"), "素材库压缩包 (*.zip)"
        )
        if not fileName:
            return
        try:
            from app.storage.libraryIo import exportLibrary

            count = exportLibrary(self._repository.getLibraryRoot(), Path(fileName))
        except (LibraryError, OSError) as error:
            QMessageBox.critical(self, "导出失败", f"素材库导出失败：\n{error}")
            return
        self.statusBar().showMessage(f"已导出 {count} 个文件到 {fileName}", styles.STATUS_MESSAGE_MS * 2)

    def _onExportMirror(self) -> None:
        """菜单「镜像导出」：按分类路径还原目录树。"""
        parent = QFileDialog.getExistingDirectory(self, "选择导出位置")
        if not parent:
            return
        from app.storage.mirrorExport import buildMirrorDirName, exportMirror

        target = Path(parent) / buildMirrorDirName()
        try:
            result = exportMirror(
                self._repository.getMaterials(), self._repository.getLibraryRoot(), target
            )
        except (LibraryError, OSError) as error:
            QMessageBox.critical(self, "导出失败", f"镜像导出失败：\n{error}")
            return
        QMessageBox.information(
            self, "导出完成",
            f"已导出 {result.exported} 个文件到：\n{target}",
        )

    def _onChangeLibraryRoot(self) -> None:
        """菜单「更改素材库位置」：选择新目录并提示重启。"""
        folder = QFileDialog.getExistingDirectory(
            self, "选择新的素材库位置", str(self._repository.getLibraryRoot().parent)
        )
        if not folder:
            return
        newRoot = Path(folder)
        if newRoot == self._repository.getLibraryRoot():
            return
        answer = QMessageBox.question(
            self,
            "更改素材库位置",
            f"将把素材库位置改为：\n{newRoot}\n\n目标目录里的 library.json 会被读取。"
            "重启后生效，现在要退出吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        self._config["libraryRoot"] = str(newRoot)
        self._rememberLibrary(newRoot)
        self._saveConfigNow()
        if answer == QMessageBox.Yes:
            self._switchLibrary(newRoot)

    def _rememberLibrary(self, root: Path) -> None:
        """
        把素材库路径登记进「最近素材库」（去重、最新的排最前、最多 8 个）。

        :param root: 库根目录
        """
        text = str(root)
        self._recentLibraries = [text] + [
            item for item in self._recentLibraries if item != text
        ]
        self._recentLibraries = self._recentLibraries[:8]
        self._config["recentLibraries"] = list(self._recentLibraries)

    def _rebuildRecentLibrariesMenu(self) -> None:
        """按最近库列表重建「文件 → 最近素材库」子菜单。"""
        menu = self._actions.recentLibrariesMenu
        menu.clear()
        current = str(self._repository.getLibraryRoot())
        if not self._recentLibraries:
            action = menu.addAction("（暂无记录）")
            action.setEnabled(False)
            return
        for path in self._recentLibraries:
            action = menu.addAction(path)
            action.setCheckable(True)
            action.setChecked(path == current)
            action.triggered.connect(
                lambda _checked=False, target=path: self._switchLibrary(Path(target))
            )

    def _switchLibrary(self, root: Path) -> None:
        """
        切换到另一个素材库（立即生效，无需重启）。

        :param root: 目标库根目录
        """
        if root == self._repository.getLibraryRoot():
            return
        if not root.exists():
            QMessageBox.warning(
                self, "素材库不可用", f"目录不存在或无法访问：\n{root}"
            )
            return
        from app.storage.libraryStore import LibraryStore

        self._storageSaveTimer.stop()
        self._saveNow()
        self._flushSaves()
        store = LibraryStore(root)
        store.ensureRoot()
        repository = MaterialRepository(store)
        repository.setBackupCount(
            int(self._config.get("backupCount", appConfig.MAX_BACKUP_COUNT))
        )
        self._repository = repository
        self._model.setLibraryRoot(root)
        self._preview.setLibraryRoot(root)
        self._currentMaterialId = None
        self._viewMode = (VIEW_ALL, None)
        self._searchText = ""
        self._explorerBar.getSearchBox().clear()
        self._condition = FilterCondition()
        self._config["libraryRoot"] = str(root)
        self._config["lastView"] = {"type": VIEW_ALL, "payload": None}
        self._rememberLibrary(root)
        try:
            self.loadLibrary()
        except LibraryError as error:
            QMessageBox.critical(self, "无法打开素材库", str(error))
            return
        self._rebuildRecentLibrariesMenu()
        self._saveConfigNow()
        self.statusBar().showMessage(f"已切换到素材库：{root}", styles.STATUS_MESSAGE_MS * 2)

    def _onOpenLibraryFolder(self) -> None:
        """菜单「打开素材库目录」。"""
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._repository.getLibraryRoot())))

    def _startHashFill(self) -> None:
        """为缺感知哈希的图片素材后台补齐（首次约 40 秒/3000 张）。"""
        if self._hashWorker is not None and self._hashWorker.isRunning():
            return
        entries = self._repository.getMaterialsMissingSignature()
        if not entries:
            return
        worker = HashWorker(self._repository.getLibraryRoot(), entries, self)
        worker.finishedWithHashes.connect(self._onHashesFilled)
        worker.finished.connect(worker.deleteLater)
        self._hashWorker = worker
        worker.start()

    def _onHashesFilled(self, hashes: dict) -> None:
        """
        写入后台算好的哈希并落盘。

        :param hashes: `{素材编码: 哈希}`
        """
        self._hashWorker = None
        changed = self._repository.setSignatures(hashes)
        if changed:
            self._scheduleStorageSave()

    def _onFindSimilar(self) -> None:
        """查找相似素材（先确保哈希已补齐）。"""
        pending = self._repository.getMaterialsMissingSignature()
        if pending:
            answer = QMessageBox.question(
                self,
                "查找相似素材",
                f"还有 {len(pending)} 张图片未计算签名（约需 "
                f"{max(1, len(pending) * 13 // 1000)} 秒）。现在开始计算吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                return
            worker = HashWorker(self._repository.getLibraryRoot(), pending, self)
            worker.finishedWithHashes.connect(self._onHashesFilled)
            worker.finished.connect(worker.deleteLater)
            self._hashWorker = worker
            worker.start()
            QMessageBox.information(
                self, "正在计算", "图片签名正在后台计算，完成后请再执行一次「查找相似素材」。"
            )
            return

        threshold = float(self._config.get("similarThreshold", 0.7))
        progress = QProgressDialog("正在比对图片（256×256 精算）…", "取消", 0, 100, self)
        progress.setWindowTitle("查找重复图片")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(300)
        progress.setValue(0)

        def onProgress(done: int, total: int) -> None:
            progress.setMaximum(total)
            progress.setValue(done)
            QApplication.processEvents()

        groups = self._repository.findSimilarGroups(threshold, progress=onProgress)
        progress.close()
        progress.deleteLater()
        if not groups:
            QMessageBox.information(
                self,
                "查找重复图片",
                f"按当前阈值（MAE ≤ {threshold:.1f}）没有发现重复图片。\n"
                "该功能只找「几乎逐像素相同」的图（如同图不同格式、重压缩、轻度缩放），"
                "不会把同风格的不同素材判为重复。",
            )
            return

        def recompute(value: float) -> list:
            self._config["similarThreshold"] = float(value)
            self._scheduleConfigSave()
            return self._repository.findSimilarGroups(value)

        dialog = SimilarDialog(
            groups,
            self._repository.getLibraryRoot(),
            self._theme,
            self,
            recompute=recompute,
            threshold=threshold,
        )
        if dialog.exec_() != SimilarDialog.Accepted:
            return
        ids = dialog.getSelectedIds()
        if not ids:
            return
        answer = QMessageBox.question(
            self,
            "删除相似素材",
            f"将删除 {len(ids)} 条素材，并同时删除库内文件（原始文件不受影响）。继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        removed = self._repository.deleteMaterials(ids)
        self._saveNow()
        self._refreshAll()
        self.statusBar().showMessage(f"已删除 {removed} 条相似素材", styles.STATUS_MESSAGE_MS)

    def _onCheckIntegrity(self) -> None:
        """菜单「检查库完整性」。"""
        report = self._repository.checkIntegrity(deep=True)
        dialog = IntegrityDialog(report, self)
        if dialog.exec_() != IntegrityDialog.Accepted:
            return
        selected = dialog.getFilesToDelete()
        if selected:
            removed = self._repository.deleteUnreferencedFiles(selected)
            self.statusBar().showMessage(f"已清理 {removed} 个未引用文件", styles.STATUS_MESSAGE_MS)
        self._refreshAll()

    # ------------------------------------------------------------------ 素材操作

    def _onCopyTriggered(self) -> None:
        """菜单「复制」：图像复制到剪贴板，代码复制文本。"""
        material = self._getCurrentMaterial()
        if material is None:
            return
        self._copyMaterial(material.id)

    def _copyMaterial(self, materialId: str) -> None:
        """
        复制素材内容到剪贴板。

        :param materialId: 素材编码
        """
        material = self._repository.getMaterial(materialId)
        if material is None:
            return
        clipboard = QApplication.clipboard()
        if material.kind == appConfig.KIND_CODE:
            clipboard.setText(material.content or "")
        elif material.kind == appConfig.KIND_IMAGE:
            source = self._repository.getLibraryRoot() / (material.file or "")
            pixmap = QPixmap(str(source))
            if pixmap.isNull():
                QMessageBox.warning(self, "无法复制", "图片读取失败。")
                return
            clipboard.setPixmap(pixmap)
        else:
            QMessageBox.information(self, "无法复制", "该类型不支持复制内容，请用「复制文件」。")
            return
        self._repository.markUsed(materialId)
        self._scheduleSave()
        self.statusBar().showMessage(f"已复制「{material.name}」", styles.STATUS_MESSAGE_MS)

    def _onCopyFileTriggered(self) -> None:
        """菜单「复制文件」入口，支持多选。"""
        ids = self._getSelectedIds()
        if not ids:
            return
        self._copyFilesToClipboard(ids)

    def _copyFileToClipboard(self, materialId: str) -> None:
        """
        复制单个素材文件到剪贴板。

        :param materialId: 素材编码
        """
        self._copyFilesToClipboard([materialId])

    def _copyFilesToClipboard(self, materialIds: list[str]) -> None:
        """
        把若干素材文件以文件形式放入剪贴板。

        剪贴板里放的是**以素材名命名**的临时副本，而不是库内文件本身——
        库内文件名是 UUID 编码，直接引用会让用户粘贴出一串认不出的乱码文件名。

        :param materialIds: 素材编码列表
        """
        urls = []
        tempDir = self._prepareCopyTempDir()
        usedNames: set[str] = set()
        for materialId in materialIds:
            material = self._repository.getMaterial(materialId)
            if material is None or not material.file or material.missing:
                continue
            source = self._repository.getLibraryRoot() / material.file
            target = self._buildCopyTarget(tempDir, material.name, source.suffix, usedNames)
            try:
                shutil.copy2(source, target)
            except OSError as error:
                logger.warning("复制文件失败（%s）：%s", material.name, error)
                continue
            urls.append(QUrl.fromLocalFile(str(target)))
        if not urls:
            QMessageBox.information(self, "无法复制", "所选素材没有可复制的文件。")
            return

        mimeData = self._buildFileMimeData(urls)
        QApplication.clipboard().setMimeData(mimeData)
        for materialId in materialIds:
            self._repository.markUsed(materialId)
        self._scheduleSave()
        self.statusBar().showMessage(f"已复制 {len(urls)} 个文件", styles.STATUS_MESSAGE_MS)

    def _prepareCopyTempDir(self) -> Path:
        """
        准备「复制文件」用的临时目录，并清掉上一次的副本。

        每次复制都重建，避免旧副本在临时目录里无限堆积。

        :return: 临时目录路径
        """
        tempDir = Path(tempfile.gettempdir()) / f"{appConfig.APP_NAME}-复制文件"
        if tempDir.exists():
            shutil.rmtree(tempDir, ignore_errors=True)
        tempDir.mkdir(parents=True, exist_ok=True)
        return tempDir

    def _buildCopyTarget(
        self, tempDir: Path, materialName: str, suffix: str, usedNames: set[str]
    ) -> Path:
        """
        生成复制副本的目标路径：素材名 + 原始扩展名，重名自动加序号。

        :param tempDir: 临时目录
        :param materialName: 素材名
        :param suffix: 原始扩展名（含点）
        :param usedNames: 本次已占用的文件名集合
        :return: 目标路径
        """
        safeName = re.sub(r'[\\/:*?"<>|]', "_", materialName.strip()) or "素材"
        # 素材名默认取原文件名，可能已带扩展名（如「风景照.png」）——
        # 先剥掉再统一拼接，避免出现「风景照.png.png」的双后缀。
        if suffix and safeName.lower().endswith(suffix.lower()):
            safeName = safeName[: -len(suffix)]
        base = f"{safeName}{suffix}"
        target = tempDir / base
        index = 1
        while target.name in usedNames or target.exists():
            target = tempDir / f"{safeName}（{index}）{suffix}"
            index += 1
        usedNames.add(target.name)
        return target

    def _buildFileMimeData(self, urls: list[QUrl]) -> QMimeData:
        """
        构造带文件列表的剪贴板数据。

        :param urls: 文件地址列表
        :return: QMimeData
        """
        from PyQt5.QtCore import QMimeData

        mimeData = QMimeData()
        mimeData.setUrls(urls)
        return mimeData

    def _onDeleteTriggered(self) -> None:
        """删除选中素材（二次确认）。"""
        ids = self._getSelectedIds()
        if not ids:
            return
        answer = QMessageBox.question(
            self,
            "删除素材",
            f"将删除 {len(ids)} 条素材，并同时删除库内文件（原始文件不受影响）。继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        removed = self._repository.deleteMaterials(ids)
        self._currentMaterialId = None
        self._saveNow()
        self._refreshAll()
        self._preview.showMaterial(None)
        self.statusBar().showMessage(f"已删除 {removed} 条素材", styles.STATUS_MESSAGE_MS)

    def _onEditMeta(self) -> None:
        """编辑当前素材：代码素材走代码对话框，其余走元信息对话框。"""
        material = self._getCurrentMaterial()
        if material is None:
            return
        if material.kind == appConfig.KIND_CODE:
            self._editCodeMaterial(material)
        else:
            self._editFileMeta(material)

    def _editCodeMaterial(self, material) -> None:
        """
        打开代码素材编辑对话框。

        :param material: 代码素材
        """
        dialog = CodeMaterialDialog(
            self._theme,
            self._getFolderOptions(),
            material,
            None,
            self,
        )
        if dialog.exec_() != CodeMaterialDialog.Accepted:
            return
        self._repository.updateCodeMaterial(
            material.id,
            name=dialog.getName(),
            content=dialog.getContent(),
            language=dialog.getLanguage(),
            categoryPath=dialog.getCategoryPath(),
            tags=dialog.getTags(),
            note=dialog.getNote(),
        )
        self._saveNow()
        self._refreshAll()
        self.statusBar().showMessage("已保存修改", styles.STATUS_MESSAGE_MS)

    def _editFileMeta(self, material) -> None:
        """
        打开文件型素材的元信息对话框。

        :param material: 素材
        """
        dialog = MetaDialog(material, self._getFolderOptions(), self)
        if dialog.exec_() != MetaDialog.Accepted:
            return
        self._repository.updateMeta(
            materialId=material.id,
            name=dialog.getName(),
            categoryPath=dialog.getCategoryPath(),
            tags=dialog.getTags(),
            note=dialog.getNote(),
            rating=dialog.getRating(),
            source=dialog.getSource(),
            author=dialog.getAuthor(),
        )
        self._saveNow()
        self._refreshAll()
        self.statusBar().showMessage("已保存修改", styles.STATUS_MESSAGE_MS)

    def _onMoveToFolder(self) -> None:
        """把选中素材移动到指定文件夹。"""
        ids = self._getSelectedIds()
        if not ids:
            return
        dialog = FolderPickerDialog(self._repository.getFolderNodes(), "移动到文件夹", True, self)
        if dialog.exec_() != FolderPickerDialog.Accepted:
            return
        targetPath = dialog.getSelectedPath()
        if targetPath is None:
            return
        moved = self._repository.moveMaterials(ids, targetPath)
        self._saveNow()
        self._refreshAll()
        targetText = " / ".join(targetPath) if targetPath else appConfig.UNCATEGORIZED_LABEL
        self.statusBar().showMessage(f"已移动 {moved} 条素材到「{targetText}」", styles.STATUS_MESSAGE_MS)

    def _onReplaceContent(self) -> None:
        """用新文件替换当前素材内容。"""
        material = self._getCurrentMaterial()
        if material is None or not material.isFileKind():
            return
        fileName, _filter = QFileDialog.getOpenFileName(self, "选择替换文件", "", "所有文件 (*.*)")
        if not fileName:
            return
        error = self._repository.replaceMaterialContent(material.id, Path(fileName))
        if error:
            QMessageBox.warning(self, "无法替换", error)
            return
        self._saveNow()
        self._refreshAll()
        self._model.setTheme(self._theme)
        self.statusBar().showMessage("内容已替换", styles.STATUS_MESSAGE_MS)

    def _onBatchEdit(self) -> None:
        """批量编辑选中素材的分类、标签、收藏与评分。"""
        ids = self._getSelectedIds()
        if len(ids) < 2:
            QMessageBox.information(self, "批量编辑", "请先选择至少两条素材。")
            return
        dialog = BatchEditDialog(self._getFolderOptions(), len(ids), self)
        if dialog.exec_() != BatchEditDialog.Accepted:
            return

        categoryPath = dialog.getCategoryPath()
        if categoryPath is not None:
            self._repository.moveMaterials(ids, categoryPath)
        tagsToAdd = dialog.getTagsToAdd()
        if tagsToAdd:
            self._repository.addTagsToMaterials(ids, tagsToAdd)
        tagsToRemove = dialog.getTagsToRemove()
        if tagsToRemove:
            self._repository.removeTagsFromMaterials(ids, tagsToRemove)

        favoriteAction = dialog.getFavoriteAction()
        if favoriteAction != "unchanged":
            self._repository.setMaterialsFavorite(ids, favoriteAction == "set")

        rating = dialog.getRating()
        if rating is not None:
            self._repository.setMaterialsRating(ids, rating)

        self._saveNow()
        self._refreshAll()
        self.statusBar().showMessage(f"已批量更新 {len(ids)} 条素材", styles.STATUS_MESSAGE_MS)

    def _onMaterialContextMenu(self, position) -> None:
        """
        素材区右键菜单。

        :param position: 鼠标位置
        """
        view = self._getActiveView()
        index = view.indexAt(position)
        # 右键点在已选中项上时保持多选不变（操作作用于全部选中项）；
        # 点在空白或未选中项上才把当前项切过去，与资源管理器一致。
        if index.isValid() and not view.selectionModel().isSelected(index):
            view.setCurrentIndex(index)
        if not index.isValid():
            view.clearSelection()
        material = self._getCurrentMaterial()
        if material is None:
            return

        selectedCount = max(1, self._selectedCount())
        multi = selectedCount >= 2
        suffix = f"（{selectedCount} 项）" if multi else ""
        menu = QMenu(self)
        copyAction = menu.addAction("复制", self._onCopyTriggered)
        copyAction.setEnabled(
            not multi and material.kind in (appConfig.KIND_IMAGE, appConfig.KIND_CODE)
        )
        fileAction = menu.addAction(f"复制文件{suffix}", self._onCopyFileTriggered)
        fileAction.setEnabled(
            any(
                item.isFileKind() and not item.missing
                for item in self._getSelectedMaterials()
            )
        )
        menu.addSeparator()
        if not multi:
            menu.addAction("编辑元信息…", self._onEditMeta)
        menu.addAction(f"移动到文件夹…{suffix}", self._onMoveToFolder)
        if not multi:
            replaceAction = menu.addAction("替换内容…", self._onReplaceContent)
            replaceAction.setEnabled(material.isFileKind())
        menu.addAction("批量编辑…", self._onBatchEdit)
        menu.addSeparator()
        if not multi:
            menu.addAction("在资源管理器中定位", lambda: self._revealMaterial(material.id))
        menu.addSeparator()
        menu.addAction(f"删除{suffix}", self._onDeleteTriggered)
        menu.exec_(view.viewport().mapToGlobal(position))

    def _revealMaterial(self, materialId: str) -> None:
        """
        在系统资源管理器中定位素材文件。

        :param materialId: 素材编码
        """
        material = self._repository.getMaterial(materialId)
        if material is None or not material.file:
            return
        path = self._repository.getLibraryRoot() / material.file
        if not path.exists():
            QMessageBox.information(self, "文件已丢失", "该素材的库内文件已不存在。")
            return
        QProcess.startDetached("explorer", ["/select,", str(path)])

    def _onItemDoubleClicked(self, index: QModelIndex) -> None:
        """
        双击素材：按类型取出。

        :param index: 被双击的索引
        """
        material = self._model.materialAt(index.row())
        if material is None:
            return
        if material.kind == appConfig.KIND_CODE:
            self._copyMaterial(material.id)
        elif material.kind == appConfig.KIND_IMAGE:
            self._copyMaterial(material.id)
        else:
            self._copyFilesToClipboard([material.id])

    def _onOpenExternal(self) -> None:
        """用系统默认程序打开当前素材。"""
        material = self._getCurrentMaterial()
        if material is None or not material.file:
            return
        path = self._repository.getLibraryRoot() / material.file
        if not path.exists():
            QMessageBox.information(self, "文件已丢失", "该素材的库内文件已不存在。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _onCoverRequested(self, materialId: str, positionMs: int) -> None:
        """
        从视频指定位置截取封面。

        :param materialId: 素材编码
        :param positionMs: 时间点
        """
        material = self._repository.getMaterial(materialId)
        if material is None or not material.file:
            return
        source = self._repository.getLibraryRoot() / material.file
        frame = self._readVideoFrame(source, positionMs)
        if frame is None:
            QMessageBox.warning(self, "无法设置封面", "读取视频帧失败。")
            return
        thumbName = material.thumb or f"{material.id}.thumb.jpg"
        try:
            frame.save(
                self._repository.getLibraryRoot() / thumbName,
                "JPEG", quality=appConfig.THUMB_QUALITY, optimize=True,
            )
        except OSError as error:
            QMessageBox.warning(self, "无法设置封面", f"缩略图写入失败：{error}")
            return
        self._repository.setCustomThumb(materialId, thumbName)
        self._saveNow()
        self._model.setIconSize(self._model.getIconSize().width())
        self._refreshAll()
        self.statusBar().showMessage("封面已更新", styles.STATUS_MESSAGE_MS)

    def _readVideoFrame(self, source: Path, positionMs: int) -> QImage | None:
        """
        读取视频指定位置的帧并等比缩到缩略图规格。

        :param source: 视频路径
        :param positionMs: 位置毫秒
        :return: PIL 图像，失败返回 None
        """
        try:
            import cv2
            from PIL import Image
        except ImportError:
            return None
        capture = cv2.VideoCapture(str(source))
        try:
            if positionMs > 0:
                capture.set(cv2.CAP_PROP_POS_MSEC, float(positionMs))
            ok, frame = capture.read()
        finally:
            capture.release()
        if not ok or frame is None:
            return None
        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        image.thumbnail(
            (appConfig.THUMB_MAX_EDGE, appConfig.THUMB_MAX_EDGE), Image.LANCZOS
        )
        return image

    def _onSetCoverFromCurrentFrame(self) -> None:
        """菜单「设置封面」：用当前播放位置截帧（仅视频素材）。"""
        material = self._getCurrentMaterial()
        if material is None or material.kind != appConfig.KIND_VIDEO:
            return
        position = self._preview.getCurrentPosition()
        self._onCoverRequested(material.id, position)

    # ------------------------------------------------------------------ 文件夹

    def _getFolderOptions(self) -> list[list[str]]:
        """
        返回可选分类路径（用于对话框下拉）。

        :return: 路径列表
        """
        options = [list(path) for path in self._repository.getFolders()]
        seen = {tuple(path) for path in options}
        for material in self._repository.getMaterials():
            key = tuple(material.categoryPath)
            if key and key not in seen:
                seen.add(key)
                options.append(list(material.categoryPath))
        options.sort(key=lambda path: (len(path), path))
        return options

    def _onNewFolder(self, subFolder: bool) -> None:
        """
        新建文件夹。

        :param subFolder: True 建子级，False 建顶层
        """
        parentPath: list[str] = []
        if subFolder:
            viewType, payload = self._viewMode
            if viewType != VIEW_FOLDER or not payload:
                QMessageBox.information(self, "新建子文件夹", "请先在左侧选择一个文件夹。")
                return
            parentPath = list(payload)
        name, ok = QInputDialog.getText(self, "新建文件夹", "名称：")
        if not ok or not name.strip():
            return
        error = self._repository.createFolder(parentPath, name.strip())
        if error:
            QMessageBox.warning(self, "无法新建", error)
            return
        self._saveNow()
        self._refreshAll()
        self.statusBar().showMessage(f"已新建文件夹「{name.strip()}」", styles.STATUS_MESSAGE_MS)

    def _onRenameFolder(self) -> None:
        """重命名当前文件夹。"""
        viewType, payload = self._viewMode
        if viewType != VIEW_FOLDER or not payload:
            QMessageBox.information(self, "重命名文件夹", "请先在左侧选择一个文件夹。")
            return
        current = list(payload)[-1]
        name, ok = QInputDialog.getText(self, "重命名文件夹", "新名称：", text=current)
        if not ok or not name.strip() or name.strip() == current:
            return
        error = self._repository.renameFolder(list(payload), name.strip())
        if error:
            QMessageBox.warning(self, "无法重命名", error)
            return
        newPath = list(payload)[:-1] + [name.strip()]
        self._viewMode = (VIEW_FOLDER, newPath)
        self._saveNow()
        self._refreshAll()
        self._applyFilter()

    def _onDeleteFolder(self) -> None:
        """删除当前文件夹（可选择连同素材）。"""
        viewType, payload = self._viewMode
        if viewType != VIEW_FOLDER or not payload:
            QMessageBox.information(self, "删除文件夹", "请先在左侧选择一个文件夹。")
            return
        pathText = " / ".join(payload)
        box = QMessageBox(self)
        box.setWindowTitle("删除文件夹")
        box.setText(f"删除文件夹「{pathText}」？")
        keepButton = box.addButton("仅删文件夹（素材上移）", QMessageBox.AcceptRole)
        dropButton = box.addButton("连素材一起删除", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is not keepButton and clicked is not dropButton:
            return
        removed = self._repository.deleteFolder(list(payload), clicked is dropButton)
        self._viewMode = (VIEW_ALL, None)
        self._saveNow()
        self._refreshAll()
        action = "删除" if clicked is dropButton else "上移"
        self.statusBar().showMessage(f"文件夹已删除，处理 {removed} 条素材", styles.STATUS_MESSAGE_MS)

    # ------------------------------------------------------------------ 拖拽

    def eventFilter(self, source, event) -> bool:
        """
        监听网格视口尺寸变化，重算格子宽高。

        :param source: 事件源
        :param event: 事件
        :return: 是否已处理
        """
        if source is getattr(self, "_gridView", None) and source is not None:
            if source is not None and event.type() == QEvent.Resize:
                QTimer.singleShot(0, self._updateGridMetrics)
        if source is None:
            return super().eventFilter(source, event)
        gridView = getattr(self, "_gridView", None)
        tableView = getattr(self, "_tableView", None)
        watched = (
            source is gridView
            or source is tableView
            or source is getattr(self, "_gridViewport", None)
            or source is getattr(self, "_tableViewport", None)
        )
        if watched:
            # Ctrl+滚轮：按图标尺寸逐档缩放（等价于在「视图模式」里上下切换）
            if event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier:
                self._stepViewScale(1 if event.angleDelta().y() > 0 else -1)
                return True
            if event.type() == QEvent.KeyPress:
                if event.key() == Qt.Key_Space and self._reviewWindow is None:
                    self._onReviewMode()
                    return True
                if self._handleNavigationKey(event):
                    return True
        return super().eventFilter(source, event)

    def _stepViewScale(self, direction: int) -> None:
        """
        Ctrl+滚轮缩放图标：在视图档位间移动。

        :param direction: +1 放大、-1 缩小
        """
        order = ["xl", "lg", "grid", "content", "sm", "tiles", "list", "detail"]
        current = str(self._config.get("viewMode", VIEW_MODE_GRID))
        if current not in order:
            current = "grid"
        target = max(0, min(len(order) - 1, order.index(current) - direction))
        if order[target] != current:
            self._setViewMode(order[target])

    def _handleNavigationKey(self, event) -> bool:
        """
        键盘导航：Home/End/翻页 + 首字母跳转。

        `QAbstractItemView` 原生支持方向键与 PageUp/PageDown，但 Home/End
        在图标模式下只到当前行首尾，且没有「按首字符跳转」。这里补齐：
        Home/End 跳到首/末项，输入字母或数字跳到下一个以该字符开头的素材。

        :param event: 键盘事件
        :return: 是否已处理
        """
        key = event.key()
        view = self._getActiveView()
        total = self._model.rowCount()
        if total <= 0:
            return False
        if key in (Qt.Key_Home, Qt.Key_End):
            target = 0 if key == Qt.Key_Home else total - 1
            index = self._model.index(target, 0)
            view.setCurrentIndex(index)
            view.scrollTo(index, QAbstractItemView.PositionAtCenter)
            return True
        text = event.text()
        if not text or not (text.isalpha() or text.isdigit()):
            return False
        prefix = text.lower()
        currentRow = max(-1, view.currentIndex().row())
        # 从当前项之后找起，到末尾后回到开头，形成循环
        for offset in range(1, total + 1):
            row = (currentRow + offset) % total
            material = self._model.materialAt(row)
            if material is not None and material.name.lower().startswith(prefix):
                index = self._model.index(row, 0)
                view.setCurrentIndex(index)
                view.scrollTo(index, QAbstractItemView.PositionAtCenter)
                return True
        return False

    def _onMaterialsDropped(self, materialIds: list, targetPath: list) -> None:
        """
        素材被拖到导航节点：改写分类。

        :param materialIds: 素材编码
        :param targetPath: 目标分类
        """
        moved = self._repository.moveMaterials(list(materialIds), list(targetPath))
        if not moved:
            return
        self._saveNow()
        self._refreshAll()
        targetText = " / ".join(targetPath) if targetPath else appConfig.UNCATEGORIZED_LABEL
        self.statusBar().showMessage(f"已移动 {moved} 条素材到「{targetText}」", styles.STATUS_MESSAGE_MS)

    def _onFilesDropped(self, files: list, targetPath: list) -> None:
        """
        外部文件拖入导航节点：导入到该分类。

        :param files: 文件路径
        :param targetPath: 目标分类
        """
        paths = [Path(item) for item in files]
        plan = scanFiles(paths, appConfig.MAX_FILE_SIZE)
        if not plan.known and not plan.unknown:
            return
        self._startImport(plan.known + plan.unknown, list(targetPath))

    def _onFolderDropped(self, sourcePath: list, targetPath: list) -> None:
        """
        文件夹节点被拖动：整体移动子树。

        :param sourcePath: 源路径
        :param targetPath: 目标父路径
        """
        error = self._repository.moveFolder(list(sourcePath), list(targetPath))
        if error:
            QMessageBox.warning(self, "无法移动", error)
            return
        self._saveNow()
        self._refreshAll()

    def _onDropTargetChanged(self, text: str) -> None:
        """
        拖拽悬停目标提示。

        :param text: 提示文本
        """
        if text:
            self.statusBar().showMessage(text, styles.STATUS_MESSAGE_MS)

    # ------------------------------------------------------------------ 外观

    def _applyTheme(self, themeName: str, persist: bool = True) -> None:
        """
        应用主题并同步各处配色。

        :param themeName: 主题设置值
        :param persist: 是否写入配置
        """
        self._theme = themeName
        themeManager.applyTheme(QApplication.instance(), themeName)
        self._preview.setTheme(themeName)
        self._applyNativeTitleBar()
        self._applyAppIcon()
        self._model.setTheme(themeName)
        self._nav.setData(
            self._repository.getFolderNodes(),
            self._repository.getUncategorizedCount(),
            self._repository.getTagCounts(),
            themeName,
            self._savedSearches,
            self._tagColors,
            self._repository.getFolderStats(),
        )
        if persist:
            self._config["theme"] = themeName
            self._scheduleConfigSave()
        self._styleSplitter()
        self._syncThemeActions()
        self._emptyLabel.setPalette(themeManager.buildPalette(themeName))

    def _styleSplitter(self) -> None:
        """按当前主题给分割条上色，让三区边界清晰可见。"""
        colors = themeManager.getColors(self._theme)
        self.setStyleSheet(
            "QMainWindow::separator { background: %s; width: 5px; height: 5px; }"
            "QMainWindow::separator:hover { background: %s; }"
            "QDockWidget::title { background: %s; padding: 4px 8px; }"
            % (colors["border"], colors["highlight"], colors["altBase"])
        )

    def _syncThemeActions(self) -> None:
        """同步主题菜单的勾选态。"""
        for action in self._actions.themeActions:
            action.setChecked(str(action.data()) == self._theme)

    def _applyFontSize(self, size: int) -> None:
        """
        应用界面字号。

        :param size: 磅值
        """
        font = QFont(styles.FONT_FAMILY, int(size))
        QApplication.instance().setFont(font)
        self.setFont(font)

    def _onPreferences(self) -> None:
        """打开首选项对话框。"""
        dialog = PreferencesDialog(
            self._config,
            self._repository.getFolders(),
            self._repository.getStatistics(),
            str(self._repository.getLibraryRoot()),
            self,
        )
        originalTheme = self._theme
        state = {"applied": False}

        def onApply() -> None:
            """「确定」或「应用」都走这里，保证主题等设置真正生效。"""
            state["applied"] = True
            self._applyPreferences(dialog.getValues())

        # 主题点击即预览（不落盘）；关闭时若未应用则回滚
        dialog.themePreviewRequested.connect(
            lambda theme: self._applyTheme(theme, persist=False)
        )
        dialog.changeLibraryRootRequested.connect(self._onChangeLibraryRoot)
        dialog.applyRequested.connect(onApply)
        dialog.exec_()
        if not state["applied"] and self._theme != originalTheme:
            self._applyTheme(originalTheme)
        dialog.deleteLater()

    def _applyPreferences(self, values: dict) -> None:
        """
        应用首选项设置。

        :param values: 设置字典
        """
        for key, value in values.items():
            self._config[key] = value
        self._repository.setBackupCount(
            int(values.get("backupCount", appConfig.MAX_BACKUP_COUNT))
        )
        self._applyFontSize(int(values.get("fontSize", styles.BASE_FONT_SIZE)))
        self._preview.setPlaybackDefaults(
            float(values.get("playbackRate", 1.0)), int(values.get("volume", 70))
        )
        # 缩略图尺寸是图标类视图的缩放系数（基准 ÷ 160），
        # 统一走视图模式布局，避免两套尺寸来源打架。
        self._applyViewModeLayout(str(self._config.get("viewMode", VIEW_MODE_GRID)))
        self._applyTheme(str(values.get("theme", self._theme)))
        self._scheduleConfigSave()
        self._scheduleSave()

    def _finishPreferences(
        self, needRestart: bool, applied: bool, originalTheme: str, values: dict
    ) -> None:
        """
        关闭首选项后的收尾：未点应用时回滚主题。

        :param needRestart: 是否需要重启
        :param applied: 期间是否点过「应用」
        :param originalTheme: 打开对话框时的主题
        :param values: 最后一次界面值
        """
        if not applied and self._theme != originalTheme:
            self._applyTheme(originalTheme)
        if needRestart:
            QMessageBox.information(
                self, "需要重启", "部分设置需要重启软件后生效。"
            )

    # ------------------------------------------------------------------ 播放

    def _onStopPlayback(self) -> None:
        """停止播放。"""
        self._preview.stopPlayback()

    def _onRateAction(self, rate: float) -> None:
        """
        菜单切换播放倍速。

        :param rate: 倍速
        """
        self._preview.setPlaybackRate(rate)
        for value, action in self._actions.playbackRates.items():
            action.setChecked(abs(value - rate) < 1e-6)
        self._config["playbackRate"] = float(rate)
        self._scheduleConfigSave()

    def _onPlaybackRateChanged(self, rate: float) -> None:
        """
        预览区内部改倍速时同步配置与菜单。

        :param rate: 倍速
        """
        self._config["playbackRate"] = float(rate)
        for value, action in self._actions.playbackRates.items():
            action.setChecked(abs(value - rate) < 1e-6)
        self._scheduleConfigSave()

    def _onVolumeChanged(self, volume: int) -> None:
        """
        音量变化写入配置。

        :param volume: 0–100
        """
        self._config["volume"] = int(volume)
        self._scheduleConfigSave()

    def _onDurationKnown(self, materialId: str, durationMs: int) -> None:
        """
        首次取到时长后落盘。

        :param materialId: 素材编码
        :param durationMs: 时长毫秒
        """
        self._repository.updateDuration(materialId, durationMs)
        self._scheduleSave()

    def _onPositionRemembered(self, materialId: str, positionMs: int) -> None:
        """
        记住播放位置。

        :param materialId: 素材编码
        :param positionMs: 位置毫秒
        """
        positions = dict(self._config.get("playbackPositions") or {})
        positions[materialId] = int(positionMs)
        self._config["playbackPositions"] = positions
        self._scheduleConfigSave()

    # ------------------------------------------------------------------ 保存与关闭

    def _scheduleSave(self) -> None:
        """标记待保存并尽快落盘（导入/删除等结构变更走 _saveNow）。"""
        self._repository.markDirty()

    def _scheduleStorageSave(self) -> None:
        """把落盘推迟 1.2 秒（连续小改动合并成一次写盘）。"""
        self._repository.markDirty()
        self._storageSaveTimer.start()

    def _saveNow(self) -> None:
        """
        把内存改动写入磁盘（快照在主线程，写盘在后台线程）。

        大库写盘含备份复制与 `fsync`，在 Windows 上可达数秒；放在主线程会
        让每次改评分、拖分类都卡住界面，因此只在此处生成快照，实际写入
        交给 `SaveWorker`。
        """
        if not self._repository.isDirty():
            return
        store = self._repository.getStore()
        if store is None:
            return
        try:
            payload = store.buildPayload(self._repository.getData())
        except (LibraryError, OSError, AttributeError) as error:
            logger.error("生成库快照失败：%s", error)
            QMessageBox.critical(self, "保存失败", f"素材库写入失败：\n{error}")
            return
        self._repository.markSaved()
        if self._saver is None:
            self._saver = SaveWorker(store, self)
            self._saver.saved.connect(self._onSaveFinished)
        self._saver.request(payload)

    def _onSaveFinished(self, success: bool, message: str) -> None:
        """
        后台写盘结果回调。

        :param success: 是否成功
        :param message: 失败原因
        """
        if success:
            return
        logger.error("素材库写入失败：%s", message)
        self.statusBar().showMessage(
            f"素材库写入失败：{message}", styles.STATUS_MESSAGE_MS * 3
        )

    def _flushSaves(self, timeoutMs: int = 8000) -> None:
        """
        等待后台保存完成（关闭窗口 / 切换素材库前调用）。

        :param timeoutMs: 最长等待毫秒数
        """
        if self._saver is None:
            return
        self._saver.flushAndWait(timeoutMs)
        self._saver = None

    def _scheduleConfigSave(self) -> None:
        """延迟保存界面配置，避免频繁写盘。"""
        self._configSaveTimer.start()

    def _saveConfigNow(self) -> None:
        """立即把界面配置落盘。"""
        saveConfig(self._config)

    def _rememberWindowState(self) -> None:
        """把窗口尺寸、分割条比例与视图状态写入配置。"""
        rect = self.geometry()
        self._config["windowGeometry"] = [rect.x(), rect.y(), rect.width(), rect.height()]
        self._config["dockState"] = bytes(
            self.saveState().toBase64()
        ).decode("ascii")
        # 预览面板内「预览图 / 信息区」的高度分配也一并记住
        self._config["previewSplit"] = self._preview.getSplitSizes()
        self._config["lastView"] = {"type": self._viewMode[0], "payload": self._viewMode[1]}
        saveConfig(self._config)

    def showEvent(self, event) -> None:
        """
        窗口首次显示后应用原生标题栏样式（此时 winId 才有效）。

        :param event: 显示事件
        """
        super().showEvent(event)
        self._applyNativeTitleBar()
        self._applyAppIcon()

    def closeEvent(self, event) -> None:
        """
        关闭前停止导入线程、落盘并记住窗口状态。

        :param event: 关闭事件
        """
        if self._worker is not None and self._worker.isRunning():
            answer = QMessageBox.question(
                self,
                "导入未完成",
                "正在导入素材，确定要退出吗？已完成的素材会被保留。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self._worker.cancel()
            self._worker.wait(3000)

        # 后台线程必须等它退出，否则窗口销毁后 QThread 仍在跑会 abort（退出码 127）。
        # 启动时会自动补算图片签名（3000 条约 35 秒），用户很可能在它跑完前关闭窗口。
        if self._hashWorker is not None and self._hashWorker.isRunning():
            self._hashWorker.requestInterruption()
            self._hashWorker.wait(3000)
        self._hashWorker = None
        if self._missingWorker is not None and self._missingWorker.isRunning():
            self._missingWorker.requestInterruption()
            self._missingWorker.wait(3000)
        self._missingWorker = None

        self._saveNow()
        self._flushSaves()
        self._rememberWindowState()
        super().closeEvent(event)

    # ------------------------------------------------------------------ 帮助

    def _onShowShortcuts(self) -> None:
        """显示快捷键列表。"""
        lines = [
            "Ctrl+Shift+1..8　切换八种视图",
            "Ctrl+Shift+I　导入文件夹",
            "Ctrl+Shift+E　镜像导出",
            "Ctrl+Shift+C　复制文件",
            "Ctrl+Shift+F　高级筛选",
            "Ctrl+F　聚焦搜索框",
            "Ctrl+,　首选项",
            "F5　重新加载库",
            "空格　播放 / 暂停",
            "← / →　快退 / 快进 5 秒",
        ]
        QMessageBox.information(self, "快捷键", "\n".join(lines))

    def _applyNativeTitleBar(self) -> None:
        """
        让 Windows 系统标题栏跟随应用主题。

        应用是深色主题、而系统标题栏默认是浅色时，深色图标在浅色标题栏上
        像一块黑洞，观感割裂。这里用 DWM 的沉浸式深色模式接口让标题栏同步；
        非 Windows 或调用失败时静默跳过（不影响功能）。
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes

            # DWMWA_USE_IMMERSIVE_DARK_MODE = 20（Win10 2004+ / Win11）
            dark = 1 if self._isDarkTheme() else 0
            value = ctypes.c_int(dark)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                int(self.winId()),
                20,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
        except (AttributeError, OSError):
            logger.debug("设置原生标题栏失败（非 Windows 或系统不支持）")

    def _applyAppIcon(self) -> None:
        """
        按当前主题切换应用图标：深色模式用深底图标，浅色模式用浅底图标。

        深底图标放在浅色任务栏/标题栏上会变成一块黑洞，浅底图标放在深色
        环境里又会发白，因此必须双份并在主题切换时同步（含任务栏按钮）。
        """
        path = (
            appConfig.APP_ICON_DARK
            if self._isDarkTheme()
            else appConfig.APP_ICON_LIGHT
        )
        if not path.exists():
            logger.debug("应用图标缺失：%s", path)
            return
        icon = QIcon(str(path))
        self.setWindowIcon(icon)
        application = QApplication.instance()
        if application is not None:
            application.setWindowIcon(icon)

    def _isDarkTheme(self) -> bool:
        """
        当前主题是否解析为深色。

        :return: 深色返回 True
        """
        resolved = themeManager.resolveTheme(self._theme)
        return resolved == themeManager.THEME_DARK

    def _onAbout(self) -> None:
        """显示关于信息。"""
        QMessageBox.about(
            self,
            f"关于 {appConfig.APP_NAME}",
            f"{appConfig.APP_NAME}\n{appConfig.APP_VERSION_TEXT}\n\n"
            "本地单机多媒体素材库：图片、音视频与代码片段。\n"
            f"库格式 schemaVersion {appConfig.SCHEMA_VERSION}",
        )
