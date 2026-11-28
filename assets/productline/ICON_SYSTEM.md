# 图标规范（已迁移）

本产品的图标规范已迁移到**产品线通用标准**，作为产品线唯一事实来源：

```
../../../产品线通用标准/01-图标规范.md
```

本目录只保留**产物**（各产品的 PNG / ICO 与全家福、对比图），不再保留规范正文，
避免标准出现两份而各自演化。

## 本产品专用信息

- 生成脚本：`scripts/makeIconSystem.py`（双主题 + 邻近色彩虹 + 三段过渡）
- 实装文件：`assets/app-dark.ico`、`assets/app-light.ico`（16–256 七档）
- 图标路径常量：`app/config.py` 的 `APP_ICON_DARK` / `APP_ICON_LIGHT`
- 主题切换接线：`app/ui/mainWindow.py` 的 `_applyAppIcon()`
- Windows 标题栏跟随主题：`_applyNativeTitleBar()`
