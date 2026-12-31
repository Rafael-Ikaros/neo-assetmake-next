# ArkEPass Studio & Toolbox v3.0 — 设计系统规范（DESIGN.md）

> 本规范为 `neo-assetmake-next` 的唯一视觉与交互真源，覆盖全部 5 个主页面（`01 设备中心`、`02 资源与文件`、`03 固件与刷机`、`04 素材工坊`、`05 系统设置`）。所有界面修改必须严格遵循本规范中的 Token、控件选型与反线框铁律。

---

## 1. 设计体系定调

- **主体系：Microsoft Fluent 2**
  - 与本项目核心 UI 库 `PyQt6-Fluent-Widgets`（v1.11.1）1:1 原生对齐；
  - 对标 Windows 11 设置、Microsoft PowerToys、Bambu Studio、PyQt-Fluent-Widgets Gallery 的克制原生桌面质感；
  - 与既有 `04 素材工坊` 原生 Fluent 2 控件彻底融为一体，消除视觉割裂。
- **辅体系：Atlassian Design System**
  - 严格 `4 / 8 / 12 / 16 / 20 / 24 / 32 px` 语义间距刻度；
  - 统一页面 4 层结构解剖（精简页头 → 关键状态/分段导航 → 主体卡片工作区 → 克制底部反馈），留白与呼吸感清晰可控。

---

## 2. 核心反线框铁律（禁止再犯）

1. **全面使用原生 `PyQt6-Fluent-Widgets` 控件与 `FluentIcon`**
   - 必须使用：`PushButton`、`PrimaryPushButton`、`ToolButton`、`TransparentToolButton`、`ComboBox`、`EditableComboBox`、`CheckBox`、`SwitchButton`、`LineEdit`、`SearchLineEdit`、`PasswordLineEdit`、`SegmentedWidget`、`CardWidget`、`SimpleCardWidget`、`ProgressBar`、`Slider`、`InfoBar`、`TitleLabel`、`SubtitleLabel`、`StrongBodyLabel`、`BodyLabel`、`CaptionLabel`。
   - **严禁**对全局 `QCheckBox`、`QComboBox`、`QPushButton`、`QLineEdit`、`QProgressBar`、`QSlider` 手写裸 Qt QSS 覆盖绘制，避免破坏原生勾选图标 `✓`、下拉箭头 `▾`、图标间距与悬停微交互。
   - **严禁**在主题切换时循环遍历子按钮逐个调用 `setStyleSheet`。统一交由 `setTheme(..., save=False, lazy=True)` + `setThemeColor(..., save=False, lazy=True)` 与轻量壳层 `build_shell_qss(pal)` 瞬时驱动。
2. **克制表面层级，消灭「框套框」硬线框**
   - 用**柔和表面色差**（底色 → 侧栏 → 卡片表面 → 悬停）区分层级，描边保持极淡（`rgba(255,255,255,0.07)` / `rgba(0,0,0,0.07)`），禁止粗边框嵌套；
   - 主强调色仅用于每屏唯一的主 CTA、当前导航指示条与进度条，不滥用高饱和色块。
3. **简洁顶栏与带图标侧栏**
   - **顶栏（`44px`）**：左 `[EP 徽标] ArkEPass Studio`，右仅保留轻量设备连接状态文本（无硬框）、主题切换图标按钮（`FluentIcon.CONSTRACT` / `BRIGHTNESS`）与干净的最小化/最大化/关闭按钮；
   - **左侧导航栏（`208px`）**：5 项均带真实 `FluentIcon`（`HOME`、`APPLICATION`、`DOWNLOAD`、`VIDEO`、`SETTING`），选中项为柔和底色 + 左侧 `3px` 圆角强调条，底部一行极简 Sidecar 状态指示点。

---

## 3. Token 锁定表

### 3.1 双主题语义色板

| 语义 Token | PRTS 深色（默认） | 莱茵浅色（可选） | 用途 |
|---|---|---|---|
| `bg` | `#141820` | `#f6f4f0` | 主窗口底层画布 |
| `sidebar` / `titlebar` | `#10131a` | `#eeebe4` | 左侧导航栏与顶栏 |
| `surface` | `#1c212b` | `#ffffff` | 卡片主表面 |
| `surface_sub` | `#171b24` | `#f1eee7` | 次级表面 / 嵌套底槽 |
| `surface_hover` | `#242b38` | `#ebe6dc` | 导航与列表项悬停态 |
| `border` | `rgba(255, 255, 255, 0.07)` | `rgba(0, 0, 0, 0.07)` | 克制极淡分隔线 |
| `border_strong` | `rgba(255, 255, 255, 0.14)` | `rgba(0, 0, 0, 0.14)` | 强调态边框 |
| `text` | `#edf2f7` | `#1a1816` | 正文与主标题 |
| `muted` | `#94a3b8` | `#5c564e` | 副标题与辅助说明 |
| `dim` | `#64748b` | `#8a8278` | 弱化标签与次级元信息 |
| `accent` | `#23ade5`（PRTS 青） | `#d96b27`（莱茵橙） | 主 CTA / 选中指示 / 进度条 |
| `ok` | `#2ecc71` | `#2a744d` | 在线 / 成功 / 固化态 |
| `warn` | `#f0b429` | `#b4690e` | 警告 / 试启动 / 离线提示 |
| `danger` | `#e74c3c` | `#b83227` | 危险操作 / 删除 / 失败 |
| `term_bg` / `term_text` | `#0b0f16` / `#cbd5e1` | `#181714` / `#ece7dc` | 诊断日志终端高对比度配色 |

### 3.2 几何、间距与字体刻度

- **间距刻度（Atlassian 4px 栅格）**：`SPACE_XS=4`、`SPACE_SM=8`、`SPACE_MD=12`、`SPACE_LG=16`、`SPACE_XL=20`、`SPACE_XXL=24`、`SPACE_XXXL=32`
- **圆角刻度（Fluent 2 统一）**：控件 `RADIUS_SM = 4px`、卡片 `RADIUS_MD = 8px`（与 `04 素材工坊` 一致）
- **控件高度**：`CTRL_H_SM = 28`、`CTRL_H_MD = 32`、`CTRL_H_LG = 36`、`CTRL_H_XL = 40`
- **字体栈**：
  - 正文：`Segoe UI Variable`, `Segoe UI`, `Microsoft YaHei UI`, sans-serif
  - 等宽：`Cascadia Mono`, `Consolas`, `JetBrains Mono`, monospace

---

## 4. 真 · 实时画面流契约（零闪存写入）

- `01 设备中心` 实时画布优先使用 Go Sidecar `GET /api/epm/screen_frame?w=180&h=320`（底层调用固件纯内存 `EPM_MSG_SCREEN_FRAME = 31`），响应头携带 `X-Frame-Width` / `X-Frame-Height` / `X-Frame-Seq`，Body 为原始 RGB565 LE 字节流；
- 独立后台线程仅在 `01 设备中心` 可见、EPM 已连接且未暂停时以 ~12 FPS 节流拉帧，通过 `QImage(..., Format_RGB16).copy()` 渲染并在右上角显示实时 FPS；切离页面或暂停时立即释放 USB 带宽；旧固件返回 `501` 时自动降级单次 `fetch_screenshot_bytes()`。

---

## 5. 6 点视觉验收清单

1. **双主题零断裂**：PRTS 深色与莱茵浅色切换无黑底黑字、无白底白字，诊断终端保持高对比度可读；
2. **原生控件完好**：所有 `CheckBox` 有清晰 `✓`、`SwitchButton` 有圆润滑块、`ComboBox` 有清晰 `▾` 箭头；
3. **无框套框噪音**：顶栏简洁克制，卡片采用柔和层级与极淡描边；
4. **侧栏图标与对齐**：5 项导航均带 `FluentIcon`，选中态有柔和底色与左侧 3px 圆角指示条；
5. **切换响应流畅**：设置页切页 `< 30 ms`，双主题切换不遍历重绘；
6. **文字零裁剪**：按钮、徽章、说明文字均自适应不裁字、不异常纵向拉伸。
