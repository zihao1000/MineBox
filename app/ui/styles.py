"""
界面的字体、间距与尺寸常量。

颜色不在此处定义：所有色值由 `ui/themeManager.py` 按当前主题提供，
以免出现写死色值导致深色模式只生效一半的问题。
"""

from __future__ import annotations

FONT_FAMILY = "Microsoft YaHei UI"
CODE_FONT_FAMILY = "Consolas"
BASE_FONT_SIZE = 9
CODE_FONT_SIZE = 11

MARGIN_BLOCK = 8
MARGIN_CONTROL = 4

NAV_INITIAL_WIDTH = 180
LIST_INITIAL_WIDTH = 760
PREVIEW_INITIAL_WIDTH = 420
PANE_MIN_WIDTH = 160

GRID_CELL_WIDTH = 176
GRID_CELL_HEIGHT = 168
GRID_ICON_WIDTH = 160
GRID_ICON_HEIGHT = 120
GRID_ICON_DEFAULT_SIZE = 160
# QListView 在 IconMode 下自带的左右边距，实测为 10px
GRID_VIEW_MARGIN = 10

TABLE_THUMB_WIDTH = 44
TABLE_ROW_HEIGHT = 48
TABLE_NAME_STRETCH = True
TABLE_KIND_WIDTH = 52
TABLE_CATEGORY_WIDTH = 132
TABLE_SIZE_WIDTH = 72
TABLE_DURATION_WIDTH = 52
TABLE_RATING_WIDTH = 88
TABLE_TIME_WIDTH = 80

ICON_CACHE_LIMIT = 200
# 图标缓存的像素内存预算（字节）：按最大尺寸 ARGB 估算。
# 64MB ≈ 中图标（160×120）下约 850 张，或超大图标（256×192）下约 130 张。
ICON_CACHE_BUDGET_BYTES = 64 * 1024 * 1024
ICON_BATCH_SIZE = 4
ICON_FLUSH_INTERVAL_MS = 120

SEARCH_BOX_WIDTH = 220
BREADCRUMB_MIN_WIDTH = 220
SEARCH_DEBOUNCE_MS = 300
SAVE_DEBOUNCE_MS = 1500
STATUS_MESSAGE_MS = 2000


# 视图模式表：id -> (菜单名, 呈现方式, 基准图标尺寸)
# 呈现方式：icon=图标网格（自绘委托）、list=单列列表、
#           tile=平铺（图标左 + 两行文字）、content=内容（大图标 + 多行元信息）、
#           detail=详细信息表格。
# 基准尺寸按首选项「缩略图尺寸」缩放（160 为默认档）。
VIEW_MODES = {
    "xl": ("超大图标", "icon", 256),
    "lg": ("大图标", "icon", 200),
    "grid": ("中图标", "icon", 160),
    "sm": ("小图标", "icon", 64),
    "list": ("列表", "list", 32),
    "detail": ("详细信息", "detail", 0),
    "tiles": ("平铺", "tile", 48),
    "content": ("内容", "content", 120),
}

# 兼容旧配置里的视图标识
VIEW_MODE_ALIASES = {"list_detail": "detail"}

# 状态栏固定的三个常用视图（与 VIEW_MODES 的键对应）
SORT_LABELS = {
    "updated": "最近更新",
    "name": "名称",
    "rating": "评分",
    "usage": "取用次数",
    "size": "文件大小",
    "dimension": "图片尺寸",
    "duration": "时长",
}

QUICK_VIEW_MODES = ("grid", "list", "detail")
