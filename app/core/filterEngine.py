"""
高级筛选条件的表示与求值。

条件对象同时被导航的「类型快捷视图」与筛选面板使用：两处操作同一份状态，
因此不会出现两个互相矛盾的筛选入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

ORIENTATION_HORIZONTAL = "horizontal"
ORIENTATION_VERTICAL = "vertical"
ORIENTATION_SQUARE = "square"

FAVORITE_ONLY = "only"
FAVORITE_NONE = "none"

ORIENTATION_LABELS = {
    ORIENTATION_HORIZONTAL: "横版",
    ORIENTATION_VERTICAL: "竖版",
    ORIENTATION_SQUARE: "方形",
}

SQUARE_TOLERANCE = 0.05


@dataclass
class FilterCondition:
    """
    一组可叠加的筛选条件。

    每个字段为 None 或空集合时表示该维度不施加限制；时间字段存放
    ISO 日期字符串（`YYYY-MM-DD`），比较时按日期而非时刻处理。

    :ivar kinds: 允许的素材类型；空集合表示不限
    :ivar favorite: `only` 只看收藏、`none` 只看未收藏、None 不限
    """

    kinds: set[str] = field(default_factory=set)
    minSizeBytes: int | None = None
    maxSizeBytes: int | None = None
    minWidth: int | None = None
    maxWidth: int | None = None
    minHeight: int | None = None
    maxHeight: int | None = None
    orientation: str | None = None
    minDurationMs: int | None = None
    maxDurationMs: int | None = None
    createdAfter: str | None = None
    createdBefore: str | None = None
    updatedAfter: str | None = None
    updatedBefore: str | None = None
    favorite: str | None = None
    minRating: int | None = None

    def toDict(self) -> dict:
        """
        序列化为可存入配置的字典（用于智能集合）。

        :return: 字典
        """
        return {
            "kinds": sorted(self.kinds),
            "minSizeBytes": self.minSizeBytes,
            "maxSizeBytes": self.maxSizeBytes,
            "minWidth": self.minWidth,
            "maxWidth": self.maxWidth,
            "minHeight": self.minHeight,
            "maxHeight": self.maxHeight,
            "orientation": self.orientation,
            "minDurationMs": self.minDurationMs,
            "maxDurationMs": self.maxDurationMs,
            "createdAfter": self.createdAfter,
            "createdBefore": self.createdBefore,
            "updatedAfter": self.updatedAfter,
            "updatedBefore": self.updatedBefore,
            "favorite": self.favorite,
            "minRating": self.minRating,
        }

    @classmethod
    def fromDict(cls, data: dict) -> "FilterCondition":
        """
        从配置字典还原条件；缺失字段按「不限」处理。

        :param data: 字典
        :return: 条件对象
        """
        condition = cls()
        if not isinstance(data, dict):
            return condition
        condition.kinds = {str(item) for item in data.get("kinds") or []}
        for key in (
            "minSizeBytes", "maxSizeBytes", "minWidth", "maxWidth",
            "minHeight", "maxHeight", "minDurationMs", "maxDurationMs",
            "minRating",
        ):
            value = data.get(key)
            if isinstance(value, (int, float)):
                setattr(condition, key, int(value))
        for key in (
            "orientation", "createdAfter", "createdBefore",
            "updatedAfter", "updatedBefore", "favorite",
        ):
            value = data.get(key)
            if isinstance(value, str) and value:
                setattr(condition, key, value)
        return condition

    def isActive(self) -> bool:
        """
        判断是否存在任何生效条件。

        :return: 至少一项条件生效返回 True
        """
        return self.getActiveCount() > 0

    def getActiveCount(self) -> int:
        """
        统计生效的条件维度数量，用于状态栏提示。

        :return: 维度数量
        """
        count = 0
        if self.kinds:
            count += 1
        if self.minSizeBytes is not None or self.maxSizeBytes is not None:
            count += 1
        if any(
            value is not None
            for value in (
                self.minWidth, self.maxWidth, self.minHeight, self.maxHeight, self.orientation,
            )
        ):
            count += 1
        if self.minDurationMs is not None or self.maxDurationMs is not None:
            count += 1
        if self.createdAfter or self.createdBefore:
            count += 1
        if self.updatedAfter or self.updatedBefore:
            count += 1
        if self.favorite:
            count += 1
        if self.minRating is not None:
            count += 1
        return count

    def reset(self) -> None:
        """清空全部条件，恢复为「不限」。"""
        self.kinds = set()
        self.minRating = None
        self.minSizeBytes = None
        self.maxSizeBytes = None
        self.minWidth = None
        self.maxWidth = None
        self.minHeight = None
        self.maxHeight = None
        self.orientation = None
        self.minDurationMs = None
        self.maxDurationMs = None
        self.createdAfter = None
        self.createdBefore = None
        self.updatedAfter = None
        self.updatedBefore = None
        self.favorite = None

    def matches(self, material) -> bool:
        """
        判断素材是否满足全部条件。

        维度之间取交集；某维度为「不限」时不参与比较，**不得**按 0 处理。

        :param material: 待判断的素材
        :return: 满足返回 True
        """
        if self.kinds and material.kind not in self.kinds:
            return False

        if self.minSizeBytes is not None and material.sizeBytes < self.minSizeBytes:
            return False
        if self.maxSizeBytes is not None and material.sizeBytes > self.maxSizeBytes:
            return False

        if not self._matchesSize(material):
            return False

        if not self._matchesDuration(material):
            return False

        if not self._matchesDate(material.createdAt, self.createdAfter, self.createdBefore):
            return False
        if not self._matchesDate(material.updatedAt, self.updatedAfter, self.updatedBefore):
            return False

        if self.minRating is not None and material.rating < self.minRating:
            return False

        if self.favorite == FAVORITE_ONLY and not material.favorite:
            return False
        if self.favorite == FAVORITE_NONE and material.favorite:
            return False
        return True

    def _matchesSize(self, material) -> bool:
        """
        判断像素尺寸条件。

        宽高未知（如音频）或未取到时一律不命中，避免被当作 0 通过筛选。

        :param material: 素材
        :return: 满足返回 True
        """
        sizeActive = any(
            value is not None
            for value in (self.minWidth, self.maxWidth, self.minHeight, self.maxHeight)
        )
        if not sizeActive and self.orientation is None:
            return True
        if not material.width or not material.height:
            return False

        if self.minWidth is not None and material.width < self.minWidth:
            return False
        if self.maxWidth is not None and material.width > self.maxWidth:
            return False
        if self.minHeight is not None and material.height < self.minHeight:
            return False
        if self.maxHeight is not None and material.height > self.maxHeight:
            return False

        if self.orientation is None:
            return True
        ratio = material.width / material.height
        if self.orientation == ORIENTATION_HORIZONTAL:
            return ratio > 1 + SQUARE_TOLERANCE
        if self.orientation == ORIENTATION_VERTICAL:
            return ratio < 1 - SQUARE_TOLERANCE
        return abs(ratio - 1) <= SQUARE_TOLERANCE

    def _matchesDuration(self, material) -> bool:
        """
        判断时长条件，音频时长未取到时不命中。

        :param material: 素材
        :return: 满足返回 True
        """
        if self.minDurationMs is None and self.maxDurationMs is None:
            return True
        if material.durationMs is None:
            return False
        if self.minDurationMs is not None and material.durationMs < self.minDurationMs:
            return False
        if self.maxDurationMs is not None and material.durationMs > self.maxDurationMs:
            return False
        return True

    def _matchesDate(self, isoText: str, after: str | None, before: str | None) -> bool:
        """
        判断时间条件。

        :param isoText: 素材上的 ISO 时间文本
        :param after: 起始日期（含）
        :param before: 结束日期（含）
        :return: 满足返回 True
        """
        if not after and not before:
            return True
        moment = _toDate(isoText)
        if moment is None:
            return False
        if after and moment < _toDate(after):
            return False
        if before and moment > _toDate(before):
            return False
        return True


def _toDate(text: str | None) -> date | None:
    """
    把 ISO 时间或日期文本转为 `date`。

    :param text: 时间文本
    :return: 日期对象，无法解析时返回 None
    """
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None


def buildDateRange(days: int, today: date | None = None) -> tuple[str, str]:
    """
    生成「最近 N 天」的日期区间。

    :param days: 天数，含今天
    :param today: 基准日期，默认取今天
    :return: (起始日期, 结束日期)，格式为 YYYY-MM-DD
    """
    end = today or date.today()
    start = date.fromordinal(end.toordinal() - max(0, days - 1))
    return start.isoformat(), end.isoformat()
