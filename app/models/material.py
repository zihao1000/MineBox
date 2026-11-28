"""
素材模型：字段定义、校验与序列化。

一条素材对应配置文件 `library.json` 中的一个对象；文件型素材另有库内的
媒体文件，代码素材则把正文内联在本对象中。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

import app.config as appConfig


def _safeInt(value, default: int = 0) -> int:
    """
    把任意输入安全转换为整数（索引被外部篡改时不至于让整库无法加载）。

    :param value: 原始值
    :param default: 转换失败时的默认值
    :return: 整数
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safeOptionalInt(value) -> int | None:
    """
    把任意输入安全转换为可选整数。

    :param value: 原始值
    :return: 整数或 None
    """
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def createMaterialId() -> str:
    """
    生成素材唯一编码。

    素材文件的文件名即由该编码加扩展名构成，因此必须先取编码、
    再据其拼出文件名。

    :return: 32 位十六进制字符串
    """
    return uuid.uuid4().hex


def getNowIso() -> str:
    """
    返回当前本地时间的 ISO 8601 字符串，精确到秒。

    :return: 形如 "2026-11-21T08:02:11+08:00" 的时间文本
    """
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Material:
    """
    一条素材。

    字段分为三部分：全部类型共有的公共字段、文件型素材的附加字段、
    代码素材的附加字段。未使用的附加字段保持 None，不写入配置文件。

    :ivar missing: 运行时标记，表示库内文件已丢失；**不写入配置文件**
    """

    id: str
    kind: str
    name: str
    categoryPath: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    favorite: bool = False
    rating: int = 0
    flag: str = ""
    # 图片签名（8×8 RGB 十六进制）；空表示尚未计算
    signature: str = ""
    source: str = ""
    author: str = ""
    note: str = ""
    sizeBytes: int = 0
    createdAt: str = ""
    updatedAt: str = ""
    useCount: int = 0
    lastUsedAt: str | None = None
    file: str | None = None
    ext: str | None = None
    sha256: str | None = None
    width: int | None = None
    height: int | None = None
    durationMs: int | None = None
    thumb: str | None = None
    thumbSource: str = "auto"
    content: str | None = None
    language: str | None = None
    lineCount: int | None = None
    missing: bool = False

    def isFileKind(self) -> bool:
        """
        判断是否为文件型素材。

        :return: 图片/视频/音频返回 True，代码素材返回 False
        """
        return self.kind in appConfig.FILE_KINDS

    def getCategoryText(self) -> str:
        """
        返回用于展示的分类文本。

        :return: 以 " / " 连接的分类路径；未分类时返回「未分类」
        """
        if not self.categoryPath:
            return appConfig.UNCATEGORIZED_LABEL
        return " / ".join(self.categoryPath)

    def getKindLabel(self) -> str:
        """
        返回素材类型的中文名。

        :return: 图片/视频/音频/代码
        """
        return appConfig.KIND_LABELS.get(self.kind, self.kind)

    def matchesKeyword(self, keyword: str) -> bool:
        """
        判断素材是否命中单个关键词。

        匹配名称为子串、标签为任一标签子串、分类路径拼接后子串，
        来源与作者参与匹配；代码素材额外匹配正文。

        :param keyword: 已转小写的关键词
        :return: 命中返回 True
        """
        if keyword in self.name.lower():
            return True
        if any(keyword in tag.lower() for tag in self.tags):
            return True
        if keyword in self.getCategoryText().lower():
            return True
        if self.source and keyword in self.source.lower():
            return True
        if self.author and keyword in self.author.lower():
            return True
        if self.kind == appConfig.KIND_CODE and self.content:
            return keyword in self.content.lower()
        return False

    def touch(self) -> None:
        """刷新更新时间。仅用于素材属性变更，不含分类归属调整。"""
        self.updatedAt = getNowIso()

    def toDict(self) -> dict:
        """
        序列化为配置文件中的对象。

        代码素材与文件型素材的专属字段互不写入，空值不落盘。

        :return: 可直接 json 序列化的字典
        """
        data: dict = {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "categoryPath": list(self.categoryPath),
            "tags": list(self.tags),
            "favorite": self.favorite,
            "rating": self.rating,
            "flag": self.flag,
            "signature": self.signature,
            "source": self.source,
            "author": self.author,
            "note": self.note,
            "sizeBytes": self.sizeBytes,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt,
            "useCount": self.useCount,
            "lastUsedAt": self.lastUsedAt,
        }
        if self.isFileKind():
            data.update({
                "file": self.file,
                "ext": self.ext,
                "sha256": self.sha256,
                "width": self.width,
                "height": self.height,
                "durationMs": self.durationMs,
                "thumb": self.thumb,
                "thumbSource": self.thumbSource,
            })
        else:
            data.update({
                "sha256": self.sha256,
                "content": self.content or "",
                "language": self.language or "text",
                "lineCount": self.lineCount or 0,
            })
        return data

    @classmethod
    def fromDict(cls, data: dict) -> "Material":
        """
        从配置文件的字典构造素材对象。

        缺失字段按类型取默认值补齐；`id` 或 `kind` 非法时抛出异常，
        由调用方计入失败条目，避免单条脏数据阻断整个库的加载。

        :param data: 配置文件中的一条记录
        :return: 素材对象
        :raises ValueError: id 为空或 kind 不在允许集合内
        """
        materialId = str(data.get("id") or "").strip()
        if not materialId:
            raise ValueError("素材缺少 id")
        kind = str(data.get("kind") or "").strip()
        if kind not in appConfig.KIND_LABELS:
            raise ValueError(f"素材 {materialId} 的 kind 非法：{kind!r}")

        categoryPath = data.get("categoryPath") or []
        if not isinstance(categoryPath, list):
            categoryPath = []
        tags = data.get("tags") or []
        if not isinstance(tags, list):
            tags = []

        return cls(
            id=materialId,
            kind=kind,
            name=str(data.get("name") or appConfig.UNCATEGORIZED_LABEL),
            categoryPath=[str(segment) for segment in categoryPath],
            tags=[str(tag) for tag in tags],
            favorite=bool(data.get("favorite", False)),
            rating=max(0, min(5, _safeInt(data.get("rating"), 0))),
            flag=str(data.get("flag") or "") if str(data.get("flag") or "") in ("pick", "reject") else "",
            signature=str(data.get("signature") or ""),
            source=str(data.get("source") or ""),
            author=str(data.get("author") or ""),
            note=str(data.get("note") or ""),
            sizeBytes=max(0, _safeInt(data.get("sizeBytes"), 0)),
            createdAt=str(data.get("createdAt") or ""),
            updatedAt=str(data.get("updatedAt") or data.get("createdAt") or ""),
            useCount=max(0, _safeInt(data.get("useCount"), 0)),
            lastUsedAt=data.get("lastUsedAt"),
            file=data.get("file"),
            ext=data.get("ext"),
            sha256=data.get("sha256"),
            width=_safeOptionalInt(data.get("width")),
            height=_safeOptionalInt(data.get("height")),
            durationMs=_safeOptionalInt(data.get("durationMs")),
            thumb=data.get("thumb"),
            thumbSource=str(data.get("thumbSource") or "auto"),
            content=data.get("content"),
            language=data.get("language"),
            lineCount=_safeOptionalInt(data.get("lineCount")),
        )

    @classmethod
    def createFileMaterial(
        cls,
        materialId: str,
        kind: str,
        name: str,
        fileName: str,
        extension: str,
        sizeBytes: int,
        sha256: str,
        categoryPath: list[str],
        width: int | None = None,
        height: int | None = None,
        durationMs: int | None = None,
        thumb: str | None = None,
    ) -> "Material":
        """
        构造一条新的文件型素材。

        :param materialId: 素材唯一编码，同时也是库内文件名的主体
        :param kind: 素材类型
        :param name: 素材名称
        :param fileName: 库内文件名，形如 "<id>.png"
        :param extension: 小写扩展名
        :param sizeBytes: 文件字节数
        :param sha256: 内容哈希
        :param categoryPath: 所属分类路径
        :return: 尚未落盘的素材对象
        """
        now = getNowIso()
        return cls(
            id=materialId,
            kind=kind,
            name=name,
            categoryPath=list(categoryPath),
            sizeBytes=sizeBytes,
            createdAt=now,
            updatedAt=now,
            file=fileName,
            ext=extension,
            sha256=sha256,
            width=width,
            height=height,
            durationMs=durationMs,
            thumb=thumb,
        )

    @classmethod
    def createCodeMaterial(
        cls,
        materialId: str,
        name: str,
        content: str,
        language: str,
        categoryPath: list[str],
        sha256: str,
    ) -> "Material":
        """
        构造一条新的代码素材（文本内联，不产生库内文件）。

        :param materialId: 素材唯一编码
        :param name: 素材名称，默认取文件名去扩展名
        :param content: 代码正文
        :param language: 语言标识
        :param categoryPath: 所属分类路径
        :param sha256: 正文的哈希，用于去重
        :return: 尚未落盘的素材对象
        """
        now = getNowIso()
        return cls(
            id=materialId,
            kind=appConfig.KIND_CODE,
            name=name,
            categoryPath=list(categoryPath),
            sizeBytes=len(content.encode("utf-8")),
            createdAt=now,
            updatedAt=now,
            sha256=sha256,
            content=content,
            language=language,
            lineCount=content.count("\n") + 1 if content else 0,
        )
