"""自动检查结果的可读报告。"""

from __future__ import annotations
from typing import Sequence
from ..chart import Chart
from ..lanes import lane_covers_original
from ..notes import (
    NOTE_FORBIDDEN,
    NOTE_LANE,
    NOTE_REGION,
    NOTE_SLIDE,
)
from .common import (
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
)


def format_report(chart: Chart, issues: Sequence[Issue]) -> str:
    """把检查结果整理成可读文本（用于弹窗展示）。"""
    counts = chart.note_counts()
    temporary_lane_count = sum(
        1 for note in chart.lane_notes
        if not lane_covers_original(note.lane_start, note.lane_end)
    )
    lines = [
        "自动检查范围：",
        f"  · 6K 下落式：{counts[NOTE_LANE]} 个物件"
        f"（其中只位于临时轨道：{temporary_lane_count} 个）",
        f"  · 空域：{counts[NOTE_REGION]} 个   禁区：{counts[NOTE_FORBIDDEN]} 个   "
        f"滑键：{counts[NOTE_SLIDE]} 个",
        f"  · 元数据、BPM / 偏移、速度组（{len(chart.speed_groups)} 组）、"
        f"轨道数改变（{len(chart.lane_changes)} 项）及音频引用",
        "",
        "检查规则：",
        "  · BPM 和流速在同一时刻只能有一个值；时间轴与每个速度组都必须从第 0 拍开始",
        "  · 速度组编号不能重复，必须包含默认组；物件与速度组的归属关系必须双向一致",
        "  · 轨道数改变不能重叠，必须从淡入开始并交替出现；每项结束拍必须大于开始拍",
        "  · 非空音频引用必须能定位到可打开且非空的文件",
        "  · 任意轨道在任意时刻只能存在一个按键；长按 / 多轨按键与其它按键重叠都算冲突",
        "  · 同轨两个按键的时间范围至少间隔 EPS；端点相接或更近都算重叠",
        "  · 轨道范围包含临时轨道时同样按编号判断；临时轨道当时是否出现不影响重叠结果",
        "  · 只位于临时轨道上的按键不能在临时轨道完全不出现时存在；淡入淡出期间允许",
        "  · 滑键所在时刻若落在空域内部，则滑键横向范围必须与该空域相交或紧贴",
        "  · 滑键与空域的任意时刻都不能被禁区完全覆盖；多个禁区的横向范围会合并计算",
        "",
    ]
    lane_issues = [i for i in issues if i.kind == ISSUE_LANE]
    temp_lane_issues = [i for i in issues if i.kind == ISSUE_TEMP_LANE]
    slide_issues = [i for i in issues if i.kind == ISSUE_SLIDE]
    forbidden_issues = [i for i in issues if i.kind == ISSUE_FORBIDDEN]
    metadata_sections = (
        ("【元数据】", [i for i in issues if i.kind == ISSUE_METADATA]),
        ("【BPM 与偏移】", [i for i in issues if i.kind == ISSUE_BPM]),
        ("【速度组】", [i for i in issues if i.kind == ISSUE_SPEED_GROUP]),
        ("【轨道数改变】", [i for i in issues if i.kind == ISSUE_LANE_CHANGE]),
        ("【音频文件】", [i for i in issues if i.kind == ISSUE_AUDIO]),
    )
    if not issues:
        lines.append("检查结果：未发现问题 ✓")
        return "\n".join(lines)
    lines.append(f"检查结果：共发现 {len(issues)} 处问题")
    lines.append("")
    for heading, section_issues in metadata_sections:
        if section_issues:
            lines.append(f"{heading}共 {len(section_issues)} 处")
            for index, issue in enumerate(section_issues, 1):
                lines.append(f"  {index}. {issue.message}")
            lines.append("")
    if lane_issues:
        lines.append(f"【6K 轨道冲突】共 {len(lane_issues)} 处")
        for index, issue in enumerate(lane_issues, 1):
            lines.append(f"  {index}. {issue.message}")
        lines.append("")
    if temp_lane_issues:
        lines.append(f"【临时轨道】共 {len(temp_lane_issues)} 处")
        for index, issue in enumerate(temp_lane_issues, 1):
            lines.append(f"  {index}. {issue.message}")
        lines.append("")
    if slide_issues:
        lines.append(f"【滑键与空域】共 {len(slide_issues)} 处")
        for index, issue in enumerate(slide_issues, 1):
            lines.append(f"  {index}. {issue.message}")
        lines.append("")
    if forbidden_issues:
        lines.append(f"【禁区覆盖】共 {len(forbidden_issues)} 处")
        for index, issue in enumerate(forbidden_issues, 1):
            lines.append(f"  {index}. {issue.message}")
        lines.append("")
    return "\n".join(lines)
