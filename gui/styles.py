"""
集中式设计 Token 与轻量双主题壳层样式引擎（Microsoft Fluent 2 + Atlassian Design System）

严格遵循根目录 DESIGN.md：
- 主体系：Microsoft Fluent 2（全面交由 PyQt6-Fluent-Widgets 原生绘制控件，绝不覆写 CheckBox/ComboBox/PushButton）
- 辅体系：Atlassian 4/8/12/16/20/24/32 px 语义间距刻度
- 双主题：PRTS 深色（默认 #141820 / #23ade5）与 莱茵浅色（#f6f4f0 / #d96b27）
"""

from __future__ import annotations

from dataclasses import dataclass
from qfluentwidgets import Theme, isDarkTheme, setCustomStyleSheet, setTheme, setThemeColor, themeColor


# ============================================================================
# Atlassian 4px 间距刻度 & Fluent 2 几何尺寸 Token
# ============================================================================

SPACE_XXS = 2
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 20
SPACE_XXL = 24
SPACE_XXXL = 32

RADIUS_NONE = 0
RADIUS_SM = 4   # Fluent 2 控件圆角
RADIUS_MD = 8   # Fluent 2 卡片圆角

CTRL_H_SM = 28
CTRL_H_MD = 32
CTRL_H_LG = 36
CTRL_H_XL = 40

FONT_XS = 10
FONT_SM = 11
FONT_BASE = 12
FONT_MD = 13
FONT_LG = 15
FONT_XL = 18

FONT_SANS = '"Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", sans-serif'
FONT_MONO = '"Cascadia Mono", "Consolas", "JetBrains Mono", monospace'

# 兼容旧代码别名
SPACING_SM = SPACE_SM
SPACING_MD = SPACE_MD
SPACING_LG = SPACE_LG


# ============================================================================
# 双主题语义色板（PRTS 深色默认 / 莱茵浅色可选）
# ============================================================================

@dataclass(frozen=True)
class ThemePalette:
    name: str
    label: str
    is_dark: bool
    bg: str
    sidebar: str
    titlebar: str
    surface: str
    surface_sub: str
    surface_hover: str
    border: str
    border_strong: str
    text: str
    muted: str
    dim: str
    accent: str
    accent_soft: str
    accent_hover: str
    on_accent: str
    sec: str
    sec_soft: str
    ok: str
    ok_soft: str
    warn: str
    warn_soft: str
    danger: str
    danger_soft: str
    term_bg: str
    term_text: str


PALETTE_PRTS = ThemePalette(
    name="prts",
    label="PRTS 深色",
    is_dark=True,
    bg="#141820",
    sidebar="#10131a",
    titlebar="#10131a",
    surface="#1c212b",
    surface_sub="#171b24",
    surface_hover="#242b38",
    border="rgba(255, 255, 255, 0.07)",
    border_strong="rgba(255, 255, 255, 0.14)",
    text="#edf2f7",
    muted="#94a3b8",
    dim="#64748b",
    accent="#23ade5",
    accent_soft="rgba(35, 173, 229, 0.14)",
    accent_hover="#38bff5",
    on_accent="#071018",
    sec="#f0b429",
    sec_soft="rgba(240, 180, 41, 0.15)",
    ok="#2ecc71",
    ok_soft="rgba(46, 204, 113, 0.15)",
    warn="#f0b429",
    warn_soft="rgba(240, 180, 41, 0.15)",
    danger="#e74c3c",
    danger_soft="rgba(231, 76, 60, 0.16)",
    term_bg="#0b0f16",
    term_text="#cbd5e1",
)

PALETTE_RHINE = ThemePalette(
    name="rhine",
    label="莱茵浅色",
    is_dark=False,
    bg="#f6f4f0",
    sidebar="#eeebe4",
    titlebar="#eeebe4",
    surface="#ffffff",
    surface_sub="#f1eee7",
    surface_hover="#ebe6dc",
    border="rgba(0, 0, 0, 0.07)",
    border_strong="rgba(0, 0, 0, 0.14)",
    text="#1a1816",
    muted="#5c564e",
    dim="#8a8278",
    accent="#d96b27",
    accent_soft="rgba(217, 107, 39, 0.12)",
    accent_hover="#e87a35",
    on_accent="#ffffff",
    sec="#3a6a8c",
    sec_soft="rgba(58, 106, 140, 0.12)",
    ok="#2a744d",
    ok_soft="rgba(42, 116, 77, 0.12)",
    warn="#b4690e",
    warn_soft="rgba(180, 105, 14, 0.13)",
    danger="#b83227",
    danger_soft="rgba(184, 50, 39, 0.12)",
    term_bg="#181714",
    term_text="#ece7dc",
)

_ACTIVE_THEME_ID = "prts"


# 兼容旧组件 (light, dark) 元组常量
COLOR_TEXT_PRIMARY = (PALETTE_RHINE.text, PALETTE_PRTS.text)
COLOR_TEXT_SECONDARY = (PALETTE_RHINE.muted, PALETTE_PRTS.muted)
COLOR_TEXT_MUTED = (PALETTE_RHINE.dim, PALETTE_PRTS.dim)
COLOR_BG_SURFACE = (PALETTE_RHINE.surface, PALETTE_PRTS.surface)
COLOR_BG_INSET = (PALETTE_RHINE.surface_sub, PALETTE_PRTS.surface_sub)
COLOR_BG_ELEVATED = (PALETTE_RHINE.surface, PALETTE_PRTS.surface_hover)
COLOR_BORDER = ("#e2ddd3", "#252c39")
COLOR_SUCCESS = (PALETTE_RHINE.ok, PALETTE_PRTS.ok)
COLOR_ERROR = (PALETTE_RHINE.danger, PALETTE_PRTS.danger)
COLOR_WARNING = (PALETTE_RHINE.warn, PALETTE_PRTS.warn)
COLOR_ACCENT = (PALETTE_RHINE.accent, PALETTE_PRTS.accent)
COLOR_PREVIEW_BG = ("#181714", "#06090f")
COLOR_PREVIEW_TEXT = ("#8a8278", "#64748b")


def get_theme_id() -> str:
    return _ACTIVE_THEME_ID


def get_palette(theme_id: str | None = None) -> ThemePalette:
    tid = (theme_id or _ACTIVE_THEME_ID).strip().lower()
    if tid == "rhine":
        return PALETTE_RHINE
    return PALETTE_PRTS


def apply_app_theme(theme_id: str = "prts") -> ThemePalette:
    """应用 Fluent 2 全局主题（使用 lazy=True 加速主题切换并驱动所有原生 Fluent 控件）。"""
    import gc

    global _ACTIVE_THEME_ID
    pal = get_palette(theme_id)
    _ACTIVE_THEME_ID = pal.name
    # 先回收已销毁但仍挂在 qfluentwidgets WeakKeyDictionary 中的弱引用，避免切换主题时偶发
    # RuntimeError: dictionary changed size during iteration
    gc.collect()
    target_theme = Theme.DARK if pal.is_dark else Theme.LIGHT
    for attempt in range(2):
        try:
            setTheme(target_theme, save=False, lazy=True)
            setThemeColor(pal.accent, save=False, lazy=True)
            break
        except RuntimeError:
            if attempt == 0:
                gc.collect()
            else:
                raise
    return pal


def pick(color_pair: tuple[str, str]) -> str:
    return color_pair[1] if get_palette().is_dark else color_pair[0]


def get_accent_color() -> str:
    return get_palette().accent or themeColor().name()


def hex_with_alpha(hex_color: str, alpha: int) -> str:
    hex_color = hex_color.lstrip("#")
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"


def apply_themed_style(widget, light_qss: str, dark_qss: str) -> None:
    setCustomStyleSheet(widget, light_qss, dark_qss)


def build_shell_qss(pal: ThemePalette) -> str:
    """生成轻量壳层 QSS：只负责窗口结构、侧栏导航、文字层级、纯黑画布与终端。

    严格遵守 DESIGN.md 反线框铁律：绝不对通用 QPushButton / QCheckBox / QComboBox /
    QLineEdit / QProgressBar / QSlider 覆写样式，完整保留 PyQt6-Fluent-Widgets 原生绘制。
    """
    return f"""
QWidget#ark_root {{
    background-color: {pal.bg};
    color: {pal.text};
    font-family: {FONT_SANS};
    font-size: {FONT_MD}px;
}}
QWidget#content_stack {{
    background-color: {pal.bg};
}}
QWidget#header_bar {{
    background-color: {pal.titlebar};
    border-bottom: 1px solid {pal.border};
}}
QLabel#logo_label {{
    background-color: {pal.accent};
    color: {pal.on_accent};
    border-radius: {RADIUS_SM}px;
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 800;
    padding: 3px 7px;
}}
QLabel#logo_icon_label {{
    background: transparent;
    border-radius: {RADIUS_SM}px;
    padding: 0;
}}
QLabel#app_title_label {{
    color: {pal.text};
    font-size: {FONT_MD}px;
    font-weight: 600;
}}
QLabel#header_status_label {{
    color: {pal.muted};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    padding: 0 {SPACE_SM}px;
}}
QLabel#header_status_label[state="ok"] {{
    color: {pal.ok};
}}
QLabel#header_status_label[state="fel"] {{
    color: {pal.warn};
}}

/* 左侧 Fluent 2 导航栏 (208px) */
QWidget#sidebar {{
    background-color: {pal.sidebar};
    border-right: 1px solid {pal.border};
}}
QWidget#ark_root QLabel.nav-section {{
    color: {pal.dim};
    font-family: {FONT_MONO};
    font-size: {FONT_XS}px;
    padding: {SPACE_MD}px {SPACE_MD}px {SPACE_XS}px {SPACE_MD}px;
}}
QWidget#ark_root QPushButton.nav-btn {{
    text-align: left;
    height: {CTRL_H_LG}px;
    padding: 0 {SPACE_MD}px;
    border-radius: {RADIUS_SM}px;
    border: none;
    border-left: 3px solid transparent;
    background-color: transparent;
    color: {pal.muted};
    font-size: {FONT_MD}px;
    font-weight: 500;
}}
QWidget#ark_root QPushButton.nav-btn:hover {{
    background-color: {pal.surface_hover};
    color: {pal.text};
}}
QWidget#ark_root QPushButton.nav-btn:checked {{
    background-color: {pal.surface};
    color: {pal.text};
    border-left: 3px solid {pal.accent};
    font-weight: 600;
}}
QWidget#ark_root QLabel#sidebar_sidecar_dot {{
    color: {pal.muted};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    padding: {SPACE_SM}px {SPACE_MD}px;
}}

/* 顶栏最小化 / 最大化 / 关闭按钮 */
QWidget#ark_root QPushButton.win-ctrl-btn,
QWidget#ark_root QPushButton.win-close-btn {{
    background-color: transparent;
    border: none;
    border-radius: {RADIUS_SM}px;
    color: {pal.muted};
    padding: 0;
    font-family: {FONT_MONO};
    font-size: 13px;
    font-weight: 600;
}}
QWidget#ark_root QPushButton.win-ctrl-btn:hover {{
    background-color: {pal.surface_hover};
    color: {pal.text};
}}
QWidget#ark_root QPushButton.win-close-btn:hover {{
    background-color: {pal.danger};
    color: #ffffff;
}}

/* 统一 Atlassian 风格克制页头 */
QWidget#ark_root QWidget.page-header {{
    background-color: {pal.bg};
    border-bottom: 1px solid {pal.border};
}}
QWidget#ark_root QLabel.page-num {{
    color: {pal.accent};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 700;
}}
QWidget#ark_root QLabel.page-title {{
    color: {pal.text};
    font-size: {FONT_XL}px;
    font-weight: 600;
}}
QWidget#ark_root QLabel.page-sub {{
    color: {pal.muted};
    font-size: {FONT_BASE}px;
}}
QWidget#ark_root QLabel.sec-title {{
    color: {pal.text};
    font-size: {FONT_MD}px;
    font-weight: 600;
}}
QWidget#ark_root QLabel.field-label {{
    color: {pal.muted};
    font-size: {FONT_BASE}px;
    font-weight: 500;
}}

/* 轻量 KPI 与状态徽章（克制无厚重框线） */
QWidget#ark_root QLabel.kpi-label {{
    color: {pal.dim};
    font-family: {FONT_MONO};
    font-size: {FONT_XS}px;
}}
QWidget#ark_root QLabel.kpi-val {{
    color: {pal.text};
    font-family: {FONT_MONO};
    font-size: {FONT_LG}px;
    font-weight: 700;
}}
QWidget#ark_root QLabel.kpi-val-accent {{
    color: {pal.accent};
    font-family: {FONT_MONO};
    font-size: {FONT_LG}px;
    font-weight: 700;
}}
QWidget#ark_root QLabel.kpi-val-ok {{
    color: {pal.ok};
    font-family: {FONT_MONO};
    font-size: {FONT_LG}px;
    font-weight: 700;
}}
QWidget#ark_root QLabel.pill {{
    background-color: {pal.surface_sub};
    border-radius: {RADIUS_SM}px;
    color: {pal.muted};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    padding: 3px {SPACE_SM}px;
}}
QWidget#ark_root QLabel.pill-ok {{
    background-color: {pal.ok_soft};
    border-radius: {RADIUS_SM}px;
    color: {pal.ok};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 600;
    padding: 3px {SPACE_SM}px;
}}
QWidget#ark_root QLabel.pill-accent {{
    background-color: {pal.accent_soft};
    border-radius: {RADIUS_SM}px;
    color: {pal.accent};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 600;
    padding: 3px {SPACE_SM}px;
}}
QWidget#ark_root QLabel.pill-sec {{
    background-color: {pal.sec_soft};
    border-radius: {RADIUS_SM}px;
    color: {pal.sec};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 600;
    padding: 3px {SPACE_SM}px;
}}
QWidget#ark_root QLabel.pill-warn {{
    background-color: {pal.warn_soft};
    border-radius: {RADIUS_SM}px;
    color: {pal.warn};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 600;
    padding: 3px {SPACE_SM}px;
}}
QWidget#ark_root QLabel.pill-danger {{
    background-color: {pal.danger_soft};
    border-radius: {RADIUS_SM}px;
    color: {pal.danger};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    font-weight: 600;
    padding: 3px {SPACE_SM}px;
}}

/* 轻盈卡片辅助类（用于工坊子容器与时间轴，保持 8px 圆角 + 极淡描边） */
QFrame.ark-card,
QFrame.ark-card-sub {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: {RADIUS_MD}px;
}}

/* 04 素材工坊容器自然融入 Fluent 2 壳层（与主画布同底色，消除双层侧栏割裂感） */
QWidget#studio_config_container, QWidget#studio_export_container {{
    background-color: {pal.bg};
}}
QWidget#studio_config_container QLabel {{
    color: {pal.text};
}}
QWidget#preview_container {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: {RADIUS_MD}px;
}}

/* 滚动区透明底与纤细滚动条 */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {pal.border_strong};
    min-height: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: {pal.accent};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    height: 0;
    width: 0;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 6px;
    margin: 0 2px;
}}
QScrollBar::handle:horizontal {{
    background: {pal.border_strong};
    min-width: 28px;
    border-radius: 3px;
}}
QSplitter::handle {{
    background-color: {pal.border};
}}
QSplitter::handle:horizontal {{
    width: 1px;
}}
QSplitter::handle:vertical {{
    height: 1px;
}}

/* 高对比度诊断终端与纯黑画布（显式 QWidget#ark_root 前缀） */
QWidget#ark_root QPlainTextEdit.ark-term,
QWidget#ark_root QTextEdit.ark-term {{
    background-color: {pal.term_bg};
    color: {pal.term_text};
    border: 1px solid {pal.border};
    border-radius: {RADIUS_SM}px;
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
    padding: {SPACE_SM}px;
}}
QWidget#ark_root QLabel.ark-preview-box {{
    background-color: #06090f;
    color: {pal.term_text};
    border: 1px solid {pal.border};
    border-radius: {RADIUS_MD}px;
    font-family: {FONT_MONO};
    font-size: {FONT_BASE}px;
    padding: {SPACE_SM}px;
}}
QStatusBar {{
    background-color: {pal.titlebar};
    color: {pal.muted};
    border-top: 1px solid {pal.border};
    font-family: {FONT_MONO};
    font-size: {FONT_SM}px;
}}
"""
