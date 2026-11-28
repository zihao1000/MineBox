"""
菜单结构与 QAction 装配。

菜单项集中在此创建并由 `MenuActions` 持有，主窗口只负责连接信号与刷新状态，
不直接构造 `QAction`，以免快捷键与启用状态散落在各处。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt5.QtWidgets import QAction, QActionGroup, QMenu, QMenuBar

import app.config as appConfig
from app.ui.styles import VIEW_MODES
import app.ui.themeManager as themeManager

KIND_MENU_LABELS = {
    appConfig.KIND_IMAGE: "图片",
    appConfig.KIND_VIDEO: "视频",
    appConfig.KIND_AUDIO: "音频",
    appConfig.KIND_CODE: "代码",
}


@dataclass
class MenuActions:
    """
    主窗口需要连接的菜单项集合。

    :ivar kindActions: 「仅图片 / 仅视频 / 仅音频 / 仅代码」四个单选项
    :ivar themeActions: 主题三个单选项，顺序为跟随系统、浅色、深色
    :ivar playbackRates: 倍速单选项，键为倍速值
    """

    importFiles: QAction
    importFolder: QAction
    newCode: QAction
    importLibrary: QAction
    exportLibrary: QAction
    exportMirror: QAction
    changeLibraryRoot: QAction
    recentLibrariesMenu: QMenu
    openLibraryFolder: QAction
    checkIntegrity: QAction
    findSimilar: QAction
    quitApp: QAction

    save: QAction
    copyMaterial: QAction
    copyFile: QAction
    editMeta: QAction
    moveToFolder: QAction
    replaceContent: QAction
    batchEdit: QAction
    deleteMaterial: QAction
    preferences: QAction

    kindAll: QAction
    kindActions: list[QAction]
    favoriteOnly: QAction
    recentOnly: QAction
    advancedFilter: QAction
    saveSearch: QAction
    manageSearches: QAction
    clearFilter: QAction
    togglePreview: QAction
    toggleNavArea: QAction
    toggleStatusBar: QAction
    layoutBrowse: QAction
    layoutReview: QAction
    layoutCompact: QAction
    reviewMode: QAction
    themeActions: list[QAction]
    reloadLibrary: QAction

    newTopFolder: QAction
    newSubFolder: QAction
    renameFolder: QAction
    deleteFolder: QAction

    playPause: QAction
    stopPlayback: QAction
    restartPlayback: QAction
    setCover: QAction
    openExternal: QAction
    playbackRates: dict[float, QAction] = field(default_factory=dict)
    viewModeActions: dict[str, QAction] = field(default_factory=dict)
    sortModeActions: dict[str, QAction] = field(default_factory=dict)

    shortcutList: QAction = None
    aboutApp: QAction = None


class MenuBuilder:
    """按规格装配菜单栏。"""

    def __init__(self, window) -> None:
        """
        绑定主窗口。

        :param window: QMainWindow 实例
        """
        self._window = window

    def build(self) -> MenuActions:
        """
        创建全部菜单项并挂到菜单栏。

        :return: 菜单项集合
        """
        menuBar: QMenuBar = self._window.menuBar()
        actions = MenuActions(
            importFiles=self._action("导入文件…", "Ctrl+I"),
            importFolder=self._action("导入文件夹…", "Ctrl+Shift+I"),
            newCode=self._action("新建代码素材…", "Ctrl+N"),
            importLibrary=self._action("导入素材库…"),
            exportLibrary=self._action("导出素材库…", "Ctrl+E"),
            exportMirror=self._action("镜像导出…", "Ctrl+Shift+E"),
            changeLibraryRoot=self._action("更改素材库位置…"),
            recentLibrariesMenu=self._buildRecentLibrariesMenu(),
            openLibraryFolder=self._action("打开素材库目录"),
            checkIntegrity=self._action("检查库完整性…"),
            findSimilar=self._action("查找相似素材…", "Ctrl+Shift+D"),
            quitApp=self._action("退出", "Ctrl+Q"),
            save=self._action("保存", "Ctrl+S"),
            copyMaterial=self._action("复制", "Ctrl+C"),
            copyFile=self._action("复制文件", "Ctrl+Shift+C"),
            editMeta=self._action("编辑元信息…", "F2"),
            moveToFolder=self._action("移动到文件夹…"),
            replaceContent=self._action("替换内容…"),
            batchEdit=self._action("批量编辑…"),
            deleteMaterial=self._action("删除", "Delete"),
            preferences=self._action("首选项…", "Ctrl+,"),

            kindAll=self._action("显示全部素材"),
            kindActions=[],
            favoriteOnly=self._action("仅看收藏"),
            recentOnly=self._action("最近使用"),
            advancedFilter=self._action("高级筛选…", "Ctrl+Shift+F"),
            saveSearch=self._action("保存当前搜索为智能集合…"),
            manageSearches=self._action("管理智能集合…"),
            clearFilter=self._action("清除筛选"),
            togglePreview=self._action("显示预览区", checkable=True),
            toggleNavArea=self._action("显示导航区", checkable=True),
            toggleStatusBar=self._action("显示状态栏", checkable=True),
            layoutBrowse=self._action("浏览布局（全开）"),
            layoutReview=self._action("阅览布局（隐藏导航）"),
            layoutCompact=self._action("紧凑布局（只留素材区）"),
            reviewMode=self._action("阅览模式(空格)"),
            themeActions=[],
            reloadLibrary=self._action("重新加载库", "F5"),
            newTopFolder=self._action("新建顶层文件夹…"),
            newSubFolder=self._action("新建子文件夹…"),
            renameFolder=self._action("重命名文件夹…"),
            deleteFolder=self._action("删除文件夹…"),
            playPause=self._action("播放 / 暂停（预览区焦点按空格）"),
            stopPlayback=self._action("停止"),
            restartPlayback=self._action("从头播放"),
            setCover=self._action("将当前画面设为封面"),
            openExternal=self._action("用系统播放器打开"),
            shortcutList=self._action("快捷键一览"),
            aboutApp=self._action("关于"),
        )
        self._buildFileMenu(menuBar, actions)
        self._buildEditMenu(menuBar, actions)
        self._buildViewMenu(menuBar, actions)
        self._buildFolderMenu(menuBar, actions)
        self._buildPlaybackMenu(menuBar, actions)
        self._buildHelpMenu(menuBar, actions)
        return actions

    def _buildFileMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「文件」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("文件(F)")
        menu.addAction(actions.importFiles)
        menu.addAction(actions.importFolder)
        menu.addSeparator()
        menu.addAction(actions.newCode)
        menu.addSeparator()
        menu.addAction(actions.importLibrary)
        menu.addAction(actions.exportLibrary)
        menu.addAction(actions.exportMirror)
        menu.addSeparator()
        menu.addMenu(actions.recentLibrariesMenu)
        menu.addAction(actions.changeLibraryRoot)
        menu.addAction(actions.openLibraryFolder)
        menu.addAction(actions.checkIntegrity)
        menu.addAction(actions.findSimilar)
        menu.addSeparator()
        menu.addAction(actions.quitApp)

    def _buildEditMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「编辑」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("编辑(E)")
        menu.addAction(actions.save)
        menu.addSeparator()
        menu.addAction(actions.copyMaterial)
        menu.addAction(actions.copyFile)
        menu.addSeparator()
        menu.addAction(actions.editMeta)
        menu.addAction(actions.moveToFolder)
        menu.addAction(actions.replaceContent)
        menu.addAction(actions.batchEdit)
        menu.addSeparator()
        menu.addAction(actions.deleteMaterial)
        menu.addSeparator()
        menu.addAction(actions.preferences)

    def _buildViewMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「视图」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("视图(V)")

        # 八种视图模式（对齐资源管理器）：互斥单选。
        viewGroup = QActionGroup(self._window)
        viewGroup.setExclusive(True)
        # 每种视图一个快捷键，按菜单顺序 Ctrl+Shift+1..8
        shortcuts = {
            "xl": "Ctrl+Shift+1",
            "lg": "Ctrl+Shift+2",
            "grid": "Ctrl+Shift+3",
            "sm": "Ctrl+Shift+4",
            "list": "Ctrl+Shift+5",
            "detail": "Ctrl+Shift+6",
            "tiles": "Ctrl+Shift+7",
            "content": "Ctrl+Shift+8",
        }
        for modeId, (label, _kind, _size) in VIEW_MODES.items():
            action = self._action(label, shortcuts.get(modeId, ""))
            action.setCheckable(True)
            action.setData(modeId)
            viewGroup.addAction(action)
            actions.viewModeActions[modeId] = action
            menu.addAction(action)
        actions.viewModeActions["grid"].setChecked(True)
        menu.addSeparator()

        # 类型、收藏、最近都属于「视图」，必须共用一个互斥组：
        # 分成两个组时会出现「图片」和「收藏」同时打勾的矛盾状态。
        kindGroup = QActionGroup(self._window)
        kindGroup.setExclusive(True)
        actions.kindAll.setCheckable(True)
        actions.kindAll.setChecked(True)
        kindGroup.addAction(actions.kindAll)
        menu.addAction(actions.kindAll)
        for kind, label in KIND_MENU_LABELS.items():
            action = self._action(label)
            action.setCheckable(True)
            action.setData(kind)
            kindGroup.addAction(action)
            actions.kindActions.append(action)
            menu.addAction(action)
        menu.addSeparator()

        for action in (actions.favoriteOnly, actions.recentOnly):
            action.setCheckable(True)
            kindGroup.addAction(action)
        menu.addAction(actions.favoriteOnly)
        menu.addAction(actions.recentOnly)
        menu.addSeparator()

        # 排序方式：决定筛选结果的默认顺序（表头点击是临时排序）。
        sortMenu = menu.addMenu("排序方式")
        sortGroup = QActionGroup(self._window)
        sortGroup.setExclusive(True)
        sortLabels = [
            ("updated", "最近更新"),
            ("name", "名称"),
            ("rating", "评分"),
            ("usage", "取用次数"),
            ("size", "文件大小"),
            ("dimension", "图片尺寸"),
            ("duration", "时长"),
        ]
        for sortKey, label in sortLabels:
            action = self._action(label)
            action.setCheckable(True)
            action.setData(sortKey)
            sortGroup.addAction(action)
            sortMenu.addAction(action)
            actions.sortModeActions[sortKey] = action
        actions.sortModeActions["updated"].setChecked(True)
        menu.addSeparator()

        menu.addAction(actions.advancedFilter)
        menu.addAction(actions.saveSearch)
        menu.addAction(actions.manageSearches)
        menu.addAction(actions.clearFilter)
        menu.addSeparator()
        actions.togglePreview.setCheckable(True)
        actions.togglePreview.setChecked(True)
        menu.addAction(actions.togglePreview)

        panelMenu = menu.addMenu("面板")
        panelMenu.addAction(actions.toggleNavArea)
        panelMenu.addAction(actions.togglePreview)
        panelMenu.addAction(actions.toggleStatusBar)
        panelMenu.addSeparator()
        panelMenu.addAction(actions.layoutBrowse)
        panelMenu.addAction(actions.layoutReview)
        panelMenu.addAction(actions.layoutCompact)
        menu.addSeparator()
        menu.addAction(actions.reviewMode)
        menu.addSeparator()

        themeMenu = menu.addMenu("主题")
        themeGroup = QActionGroup(self._window)
        themeGroup.setExclusive(True)
        for value, label in (
            (themeManager.THEME_SYSTEM, "跟随系统"),
            (themeManager.THEME_LIGHT, "浅色"),
            (themeManager.THEME_DARK, "深色"),
        ):
            action = self._action(label)
            action.setCheckable(True)
            action.setData(value)
            themeGroup.addAction(action)
            actions.themeActions.append(action)
            themeMenu.addAction(action)
        actions.themeActions[0].setChecked(True)

        menu.addSeparator()
        menu.addAction(actions.reloadLibrary)

    def _buildFolderMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「分类」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("分类(C)")
        menu.addAction(actions.newTopFolder)
        menu.addAction(actions.newSubFolder)
        menu.addSeparator()
        menu.addAction(actions.renameFolder)
        menu.addAction(actions.deleteFolder)

    def _buildPlaybackMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「播放」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("播放(P)")
        menu.addAction(actions.playPause)
        menu.addAction(actions.stopPlayback)
        menu.addAction(actions.restartPlayback)
        menu.addSeparator()

        speedMenu = menu.addMenu("播放速度")
        speedGroup = QActionGroup(self._window)
        speedGroup.setExclusive(True)
        for rate in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
            action = self._action(f"{rate:g}×")
            action.setCheckable(True)
            action.setData(rate)
            speedGroup.addAction(action)
            actions.playbackRates[rate] = action
            speedMenu.addAction(action)
        actions.playbackRates[1.0].setChecked(True)

        menu.addSeparator()
        menu.addAction(actions.setCover)
        menu.addAction(actions.openExternal)

    def _buildHelpMenu(self, menuBar: QMenuBar, actions: MenuActions) -> None:
        """
        构造「帮助」菜单。

        :param menuBar: 菜单栏
        :param actions: 菜单项集合
        """
        menu = menuBar.addMenu("帮助(H)")
        menu.addAction(actions.shortcutList)
        menu.addAction(actions.aboutApp)

    def _buildRecentLibrariesMenu(self) -> QMenu:
        """
        创建「最近素材库」子菜单（条目由主窗口按配置动态填充）。

        :return: 空子菜单
        """
        menu = QMenu("最近素材库", self._window)
        menu.setObjectName("recentLibrariesMenu")
        return menu

    def _action(
        self, text: str, shortcut: str | None = None, checkable: bool = False
    ) -> QAction:
        """
        创建一个菜单项。

        :param text: 显示文本
        :param shortcut: 快捷键字符串
        :param checkable: 是否为可勾选项
        :return: QAction 实例
        """
        action = QAction(text, self._window)
        if shortcut:
            action.setShortcut(shortcut)
        if checkable:
            action.setCheckable(True)
        return action
