"""全局常量、默认值与枚举字符串。"""

from __future__ import annotations

import math
from typing import Any, Optional

APP_TITLE = "In Falsus 社区谱面编辑器"
APP_SUBTITLE = "《In Falsus》的社区谱面编辑器"
VERSION = "0.3.0"

# 谱面文件格式
CHART_FORMAT = "infalsus.chart"
CHART_FORMAT_VERSION = 1
CHART_EXTENSION = ".json"          # 默认保存为普通 JSON 文件

# 玩法布局
LANE_COUNT = 6
# 6K 的轨道编号为 0..5；临时轨道插在第 1/2、2/3、3/4 条轨道之间（0 基），
# 谱面文件中按 1.5 / 2.5 / 3.5 记录。9K 显示时共 9 条轨道。
TEMPORARY_LANE_POSITIONS = (1.5, 2.5, 3.5)
LANE_POSITIONS = (
    0.0, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0,
)
NINE_KEY_LANE_COUNT = 9

# 视图轨道数：固定 6K / 固定 9K / 自动确定（临时轨道开始淡入到结束淡出之间显示 9K）
LANE_COUNT_MODE_6K = "6k"
LANE_COUNT_MODE_9K = "9k"
LANE_COUNT_MODE_AUTO = "auto"
LANE_COUNT_MODES = (
    LANE_COUNT_MODE_6K,
    LANE_COUNT_MODE_9K,
    LANE_COUNT_MODE_AUTO,
)
LANE_COUNT_MODE_LABELS = {
    LANE_COUNT_MODE_6K: "6K",
    LANE_COUNT_MODE_9K: "9K",
    LANE_COUNT_MODE_AUTO: "自动确定",
}
DEFAULT_LANE_COUNT_MODE = LANE_COUNT_MODE_6K

# 轨道数改变：三条临时轨道共同的淡入 / 淡出事件与显示状态
LANE_CHANGE_IN = "fade_in"
LANE_CHANGE_OUT = "fade_out"
LANE_CHANGE_TYPES = (LANE_CHANGE_IN, LANE_CHANGE_OUT)
LANE_CHANGE_TYPE_LABELS = {
    LANE_CHANGE_IN: "淡入",
    LANE_CHANGE_OUT: "淡出",
}
LANE_CHANGE_STATE_ABSENT = "absent"
LANE_CHANGE_STATE_FADING = "fading"
LANE_CHANGE_STATE_PRESENT = "present"
LANE_CHANGE_STATE_LABELS = {
    LANE_CHANGE_STATE_ABSENT: "不存在",
    LANE_CHANGE_STATE_FADING: "淡入淡出",
    LANE_CHANGE_STATE_PRESENT: "已出现",
}

# 布局：编辑器里两个区域左右分开
SPLIT_6K_RATIO = 0.25         # 6K 区域只占约四分之一宽度，其余给鼠标平面
SPLIT_RATIO_MIN = 0.01        # 保存到设置的 6K 区域占比安全下限
SPLIT_RATIO_MAX = 0.99        # 保存到设置的 6K 区域占比安全上限
PANE_GAP = 16                 # 两个区域之间的间隔（像素）
SPLIT_MIN_PANE_PX = 150.0     # 拖动分界线时两边各自的最小宽度
DIVIDER_GRAB_PX = 7.0         # 分界线的“可抓取”半径（像素）
# 空域 / 禁区填充不透明度（0..1），各自保存在全局设置中
DEFAULT_REGION_OPACITY = 0.34
DEFAULT_FORBIDDEN_OPACITY = 0.34
# 鼠标平面在合法区域之外额外显示的范围（归一化坐标）：
# 合法区域是 0..1，这里两侧各多显示 0.45，方便看清超出 0..1 的区域边界
MOUSE_OVERFLOW_NORM = 0.45

# 叠加视图：6K 居中显示，鼠标平面合法区域 0..1 对齐 6K 中间轨道。
# 左右最外侧各让出 1 条轨道，于是 6K 为中间 4 条、9K 为中间 7 条。
OVERLAY_LEGAL_LANE_INSET = 1

# 焦点图层（叠加视图的图层选择与弱化显示规则）
FOCUS_ALL = "all"
FOCUS_LANE = "lane"
FOCUS_MOUSE = "mouse"
FOCUS_ORDER = (FOCUS_ALL, FOCUS_LANE, FOCUS_MOUSE)
FOCUS_LABELS = {
    FOCUS_ALL: "全部",
    FOCUS_LANE: "仅 6K",
    FOCUS_MOUSE: "仅空域",
}
DEFAULT_FOCUS_LAYER = FOCUS_ALL

# 默认值：BPM 列表 / 偏移 / 网格 / 缩放 / 延迟
DEFAULT_BPM = 120.0
# 谱面 BPM 必须大于 0 且不超过此上限；上限同时限制时间网格的展开范围。
BPM_MIN = 0.0
BPM_MAX = 100_000_000.0
DEFAULT_BEATS_PER_BAR = 4
# 自动测定 BPM（向导）：频域谐波求和 + 动态规划拍点追踪 + 短窗相位
BPM_DETECT_MIN = 30.0
BPM_DETECT_MAX = 600.0
BPM_DETECT_CANDIDATES = 16
# 分析直接使用原生采样率；窗长与帧移以秒定义，各采样率只换算为样本数。
# 这组默认值在 44.1 kHz 下对应 1152 点窗与 513 点帧移（约 26.1 / 11.6 ms）。
BPM_DETECT_WINDOW_SECONDS = 1152 / 44100
BPM_DETECT_HOP_SECONDS = 513 / 44100
BPM_DETECT_BLOCK_FRAMES = 512
# 包络去趋势的滑动均值窗长（秒）：去掉响度慢变，只保留瞬态
BPM_DETECT_TREND_SECONDS = 0.5
# 包络幅度谱的补零倍数：只影响谱峰插值密度，不增加分辨率
BPM_DETECT_SPECTRUM_PAD = 4
# 谱通量的 dB 下限（相对全曲峰值）：低于此值的 mel 带视为静音，避免 dB 噪声变成起音
BPM_DETECT_DB_FLOOR = -40.0
# 短窗宽带能量包络：窗长 / 帧移（毫秒），只用于测相位
BPM_DETECT_PHASE_WINDOW_MS = 8.0
BPM_DETECT_PHASE_HOP_MS = 2.0
# 短窗包络的峰值门限（相对峰值）与最小间隔（毫秒）
BPM_DETECT_PHASE_MIN_HEIGHT = 0.12
BPM_DETECT_PHASE_MIN_GAP_MS = 30.0
# 最终梳状模板的高斯宽度（秒）：与包络做最小二乘回归，取相关系数作为周期强度
BPM_DETECT_COMB_SIGMA = 0.02
# 周期强度相差不超过此值视为并列，并列时优先较低 BPM，避免采样率/编码导致排序翻转
BPM_DETECT_SCORE_TOLERANCE = 0.01
# 谐波求和权重：f、2f、3f、4f 处的幅度
BPM_DETECT_HARMONIC_WEIGHTS = (1.0, 0.6, 0.3, 0.15)
# 拍点追踪的等距惩罚；取大值表示假定整首歌 BPM 不变
BPM_DETECT_DP_TIGHTNESS = 400.0
BPM_DETECT_MIN_BEATS = 8
# 拍点上的平均包络至少要是全曲平均的多少倍：拍点整体偏弱时判为不可靠
BPM_DETECT_MIN_BEAT_RATIO = 1.2
# 过短 / 全静音 / 谐波强度过低时直接判为失败，避免把噪声当成 BPM
BPM_DETECT_MIN_DURATION = 4.0
# 频域谐波强度阈值：只用于候选过滤，不是显示用的周期强度
BPM_DETECT_MIN_HARMONIC = 5.0
# 候选的频域谐波强度低于最高谐波强度这个比例时不再列出：切掉谱峰里的噪声尾巴
BPM_DETECT_CANDIDATE_RATIO = 0.3
# 三个频段（Hz）：低频（底鼓/贝斯）、中频（旋律/人声）、高频（镲片）
BPM_DETECT_BANDS = ((20.0, 250.0), (250.0, 2000.0), (2000.0, 11000.0))
# 锐度加权：各频段在局部窗口内相对中位数的凸显度；局部尺度带有一个相对
# 该频段全曲峰值的保护下限，避免把近似静音频段的数值噪声归一化为满强度。
BPM_DETECT_SHARPNESS_WINDOW = 4.0
BPM_DETECT_SHARPNESS_FLOOR_RATIO = 0.001
DEFAULT_GRID_DIVISION = 4      # 一拍细分 4 份
DEFAULT_HORIZONTAL_DIVISIONS = 0   # 0 = 不启用横向辅助网格
DEFAULT_AUDIO_LATENCY_MS = 0.0
DEFAULT_ZOOM_SECONDS = 4.0

# 缩放范围：最大放大到 0.02 秒（当前最大放大程度的 10 倍），
# 最缩小到 4 秒（= 默认缩放，时间网格最稀疏）
ZOOM_MIN_SECONDS = 0.02
ZOOM_MAX_SECONDS = 4.0
ZOOM_STEP = 1.25
GRID_DIVISION_MIN = 1
# 界面数值控件可安全承载的网格细分上限；读档时超出此范围按损坏处理。
GRID_DIVISION_MAX = 99_999
HORIZONTAL_DIVISIONS_MAX = 1_000_000
# 视图菜单与右上角 +/- 共用的时间网格档位。
GRID_DIVISION_CHOICES = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64)

# 判定线位置（占游玩区高度的比例，0 = 顶部，1 = 底部）
JUDGMENT_LINE_RATIO = 0.80

# 交互
MIN_SLIDE_SPAN = 0.06
HIT_PADDING_PX = 3
SCROLL_WHEEL_SNAP = True          # 滚轮滚动后仍然吸附到时间网格（更保险）
SCROLL_WHEEL_FAST_BEATS = 1.0     # Shift + 滚轮：一次滚动 1 拍
PENDING_COLOR = "#ffd166"

# 播放倍速：0.01 ~ 1.0（慢放用重采样，音调随之变低）。
# ≥ RATE_FINE_MAX 时每 0.1 一档；从 0.1x 继续减速进入 0.01 一档的细档（0.09 … 0.01）。
# 音频引擎本身允许到 RATE_LIMIT_MAX（给未来的加速播放留的余量）。
RATE_MIN = 0.01
RATE_MAX = 1.0
RATE_LIMIT_MAX = 3.0
RATE_STEP = 0.1
RATE_FINE_STEP = 0.01
RATE_FINE_MAX = 0.1
DEFAULT_RATE = 1.0

# 全局音量默认值（0..1）
DEFAULT_MUSIC_VOLUME = 1.0
DEFAULT_METRONOME_VOLUME = 0.6
DEFAULT_HIT_VOLUME = 0.6

# 测试谱面：本机设置与播放器启动协议；测试倍速沿用编辑器当前播放倍速
CHART_TEST_PROTOCOL_VERSION = 1
CHART_TEST_SESSION_PREFIX = "inverus-editor-chart-test-"
CHART_TEST_CHART_FILENAME = "chart.json"
CHART_TEST_MANIFEST_FILENAME = "manifest.json"
CHART_TEST_ARGUMENT_PREFIX = "--chart-test="
CHART_TEST_READY_LINE = "INFALSUS_CHART_TEST_READY 1"
CHART_TEST_ERROR_PREFIX = "INFALSUS_CHART_TEST_ERROR"
CHART_TEST_START_TIMEOUT_SECONDS = 15.0
CHART_TEST_STOP_GRACE_SECONDS = 1.0
CHART_TEST_STALE_SESSION_SECONDS = 24 * 60 * 60
CHART_TEST_DIAGNOSTIC_LINES = 60
CHART_TEST_DIAGNOSTIC_CHARS = 4000
CHART_TEST_LINE_BUFFER_LIMIT = 64 * 1024


def clamp_rate(rate: float) -> float:
    """夹进编辑器范围并保留至多两位小数，不量化到预设档位。"""
    return round(max(RATE_MIN, min(RATE_MAX, float(rate))), 2)


def step_rate(rate: float, direction: int) -> float:
    """步进一档；手动输入的任意倍速也以当前值为中心步进。"""
    value = clamp_rate(rate)
    if direction < 0:
        if value > RATE_FINE_MAX + 1e-9:
            candidate = round(value - RATE_STEP, 2)
            if candidate < RATE_FINE_MAX and value < 0.2:
                candidate = RATE_FINE_MAX
            return clamp_rate(candidate)
        return clamp_rate(value - RATE_FINE_STEP)
    if value < RATE_FINE_MAX - 1e-9:
        return clamp_rate(min(RATE_FINE_MAX, value + RATE_FINE_STEP))
    return clamp_rate(value + RATE_STEP)


def format_rate_value(rate: float) -> str:
    """倍速输入框中的数字部分：至少一位、至多两位小数。"""
    text = f"{clamp_rate(rate):.2f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def format_rate(rate: float) -> str:
    return format_rate_value(rate) + "x"


def step_grid_division(division: int, direction: int) -> int:
    """在共享网格档位间步进；自定义值与预设值也按数值大小衔接。"""
    value = max(GRID_DIVISION_MIN, int(division))
    if direction > 0:
        return next(
            (choice for choice in GRID_DIVISION_CHOICES if choice > value),
            value,
        )
    if direction < 0:
        return next(
            (choice for choice in reversed(GRID_DIVISION_CHOICES) if choice < value),
            value,
        )
    return value


def ease_value(ease: str, progress: float) -> float:
    """把 0..1 的进度映射到 0..1 的缓动插值系数。"""
    value = min(1.0, max(0.0, float(progress)))
    if ease == EASE_IN:
        return value * value
    if ease == EASE_OUT:
        return 1.0 - (1.0 - value) * (1.0 - value)
    return value


def finite_number(value: Any) -> Optional[float]:
    """把有限数值转换为浮点数；布尔值、其他类型和 NaN/无穷返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def is_valid_bpm(value: Any) -> bool:
    """BPM 是否为大于 0 且不超过 BPM_MAX 的有限数值。"""

    number = finite_number(value)
    return number is not None and BPM_MIN < number <= BPM_MAX


def strict_int(value: Any) -> Optional[int]:
    """仅接受整数并排除布尔值；其他输入返回 None。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)

# 系统音频延迟允许为负（负值 = 声音比软件位置更早），这里给出合理范围防止误填
AUDIO_LATENCY_MIN_MS = -5000.0
AUDIO_LATENCY_MAX_MS = 5000.0

# 缓动类型
EASE_LINEAR = "linear"
EASE_IN = "ease_in"
EASE_OUT = "ease_out"
EASE_CHOICES = (EASE_LINEAR, EASE_IN, EASE_OUT)
EASE_LABELS = {
    EASE_LINEAR: "线性",
    EASE_IN: "缓入",
    EASE_OUT: "缓出",
}
EASE_LABEL_TO_VALUE = {v: k for k, v in EASE_LABELS.items()}

# 速度组
DEFAULT_GROUP_ID = 0
DEFAULT_GROUP_NAME = "默认组"
DEFAULT_SPEED_MULTIPLIER = 1.0

# 工具栏：放置工具
TOOL_SELECT = "select"
TOOL_LANE_TAP = "lane_tap"
TOOL_LANE_MULTI = "lane_multi"
TOOL_LANE_HOLD = "lane_hold"
TOOL_MOUSE_REGION = "mouse_region"
TOOL_MOUSE_FORBIDDEN = "mouse_forbidden"
TOOL_MOUSE_SLIDE = "mouse_slide"

TOOL_LABELS = {
    TOOL_SELECT: "选择/区域选择",
    TOOL_LANE_TAP: "单轨按键",
    TOOL_LANE_MULTI: "多轨按键",
    # 长按工具同时支持单轨与多轨
    TOOL_LANE_HOLD: "长按",
    TOOL_MOUSE_REGION: "空域",
    TOOL_MOUSE_FORBIDDEN: "禁区",
    TOOL_MOUSE_SLIDE: "左右滑键",
}

TOOL_HINTS = {
    TOOL_SELECT: "选择：点击物件选择，拖动调整；Ctrl 可多选",
    TOOL_LANE_TAP: "单轨按键：点击轨道与时间",
    TOOL_LANE_MULTI: "多轨按键：点击起点轨道",
    TOOL_LANE_HOLD: "长按：点击起点",
    TOOL_MOUSE_REGION: "空域：点击开始时间",
    TOOL_MOUSE_FORBIDDEN: "禁区：点击开始时间",
    TOOL_MOUSE_SLIDE: "滑键：点击时间与起始位置",
}

TOOL_ORDER = (
    TOOL_SELECT,
    TOOL_LANE_TAP,
    TOOL_LANE_MULTI,
    TOOL_LANE_HOLD,
    TOOL_MOUSE_REGION,
    TOOL_MOUSE_FORBIDDEN,
    TOOL_MOUSE_SLIDE,
)

# 空域 / 禁区放置过程中：尚未点击的边界点按默认值渲染（左边界 0、右边界 1）
REGION_PENDING_LEFT_DEFAULT = 0.0
REGION_PENDING_RIGHT_DEFAULT = 1.0

# 数值容差
EPS = 1e-7

# 播放自动停止的余量（秒）：音乐与谱面都播完这么久之后才停
PLAY_END_MARGIN_SECONDS = 3.0

# 插件在独立工作进程中运行的时限，以及允许读回的结果文件大小
PLUGIN_TIMEOUT_SECONDS = 15.0
PLUGIN_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
