"""谱面自动检查（纯数据层，便于单元测试）。

检查规则：
6K 下落式（单轨 / 多轨 / 长按，含它们之间的任意组合）：

* 同一轨道在任意时刻只能存在一个按键；
* 两条物件的轨道范围相交、且时间范围相交即视为冲突：
  按键互相重叠、长按/多轨按键覆盖别的按键、长按之间相交、多轨按键相交、
  长按与多轨按键相交…… 全部由这一条规则覆盖；
* 轨道范围包含临时轨道时同样按编号判断；临时轨道当时是否出现不影响重叠结果；
* 两个物件的时间范围必须至少间隔 ``config.EPS``：端点相接或间距小于
  ``config.EPS`` 都算冲突。

临时轨道：

* 只落在临时轨道上的瞬时按键，在临时轨道完全不出现的时刻报错；
* 只落在临时轨道上的长按，存在时间与临时轨道完全不出现的时间有正长度交集时报错；
* 临时轨道正在淡入 / 淡出时不算“完全不出现”，不报错。

鼠标平面：滑键与空域，外加禁区覆盖检查。

* 滑键所在时刻如果没有任何空域 —— 通过；
* 如果该时刻存在空域（空域的开始 / 结束时刻不算“同时存在”），
  则滑键的横向范围必须与该空域的横向范围相交或紧贴，否则报错。

禁区（与滑键 / 空域相对）：

* 滑键与空域的任意时刻都不能被禁区完全覆盖（横向范围整段被盖住）；
* 覆盖按并集计算：多个禁区在同一时刻的横向范围拼起来也算数；
* 禁区的开始 / 结束时刻同样计入（那一刻禁区已经生效）。

说明：规则的判定对象是“判定时刻”，速度组只影响视觉表现，不影响判定时间。
"""

from __future__ import annotations

from .common import (
    REGION_BUCKET_BEATS,
    FORBIDDEN_SAMPLES_PER_BEAT,
    FORBIDDEN_MAX_SAMPLES,
    ISSUE_LANE,
    ISSUE_TEMP_LANE,
    ISSUE_SLIDE,
    ISSUE_FORBIDDEN,
    ISSUE_METADATA,
    ISSUE_BPM,
    ISSUE_SPEED_GROUP,
    ISSUE_LANE_CHANGE,
    ISSUE_AUDIO,
    Issue,
    intervals_conflict,
    ranges_touch_or_overlap,
    intervals_cover,
    region_active_at,
    lane_range_overlap,
)
from .chart import (
    validate_chart_metadata,
    validate_chart,
)
from .notes import (
    check_lane_notes,
    check_temporary_lane_notes,
    check_slides,
    check_forbidden,
)
from .report import (
    format_report,
)

__all__ = [
    "REGION_BUCKET_BEATS",
    "FORBIDDEN_SAMPLES_PER_BEAT",
    "FORBIDDEN_MAX_SAMPLES",
    "ISSUE_LANE",
    "ISSUE_TEMP_LANE",
    "ISSUE_SLIDE",
    "ISSUE_FORBIDDEN",
    "ISSUE_METADATA",
    "ISSUE_BPM",
    "ISSUE_SPEED_GROUP",
    "ISSUE_LANE_CHANGE",
    "ISSUE_AUDIO",
    "Issue",
    "intervals_conflict",
    "ranges_touch_or_overlap",
    "intervals_cover",
    "region_active_at",
    "lane_range_overlap",
    "check_lane_notes",
    "check_temporary_lane_notes",
    "check_slides",
    "validate_chart_metadata",
    "validate_chart",
    "check_forbidden",
    "format_report",
]
