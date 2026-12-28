"""谱面 JSON 读写与音频复制。

音频策略：谱面未保存时只在内存中记录所选音频的绝对路径；保存时把歌曲复制到
谱面文件所在文件夹，并在 JSON 中记录相对文件名，保证谱面可以整体搬迁。
目标文件名冲突时依次使用 ``song-1.mp3``、``song-2.mp3`` 等名称。
"""

from __future__ import annotations

import bisect
import json
import os
import re
import shutil
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Tuple

import config
from model.audio_file import resolve_audio_path
from model.chart import Chart, METADATA_FIELDS
from model.lanes import is_lane_position, is_temporary_lane
from model.notes import NOTE_FORBIDDEN, NOTE_LANE, NOTE_REGION, NOTE_SLIDE


class ChartDataError(ValueError):
    """谱面根结构或可识别内容不足，加载应被拒绝。"""


_ROOT_KEYS = {
    "format", "version", "metadata", "timing", "lane_changes",
    "speed_groups", "lanes", "mouse",
}
_METADATA_KEYS = set(METADATA_FIELDS)
_TIMING_KEYS = {"offset_ms", "bpm_segments"}
_LANE_CHANGES_KEYS = {"events"}
# lane 是旧版逐轨事件的字段；新格式的三条临时轨道共用同一份事件表。
_LANE_CHANGE_EVENT_KEYS = {"lane", "type", "start_beat", "end_beat"}
_BPM_KEYS = {"start_beat", "bpm", "beats_per_bar"}
_GROUP_KEYS = {"id", "name", "segments", "note_ids"}
_SPEED_KEYS = {"start_beat", "multiplier"}
_COMMON_NOTE_KEYS = {"id", "type", "group"}
_NOTE_KEYS_BY_TYPE = {
    NOTE_LANE: {"lane_start", "lane_end", "beat_start", "beat_end"},
    NOTE_REGION: {"beat_start", "beat_end", "left", "right"},
    NOTE_FORBIDDEN: {"beat_start", "beat_end", "left", "right"},
    NOTE_SLIDE: {"beat", "x_start", "x_end"},
}
_CURVE_KEYS = {"start", "end", "ease"}
_NOTE_WARNING_PATH = re.compile(r"^(lanes|mouse)\[(\d+)\](.*)$")


def _json_path_text(path: Tuple[Any, ...]) -> str:
    """把字段路径转为警告使用的文本形式。"""
    if not path:
        return "<root>"
    if len(path) == 1 or path[0] not in _ROOT_KEYS:
        text = "<root>"
    else:
        text = ""
    for part in path:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += ("." if text else "") + str(part)
    return text


def _json_line_numbers(text: str) -> Dict[str, int]:
    """返回每个 JSON 字段路径对应的值起始行号。

    输入文本必须已经通过 ``json.loads`` 校验。对象字段与数组元素分别按
    字段名和下标记入路径，字段值跨行时以值的起始位置为准。
    """
    decoder = json.JSONDecoder()
    line_starts = [0]
    line_starts.extend(match.end() for match in re.finditer("\n", text))
    positions: Dict[Tuple[Any, ...], int] = {}
    length = len(text)

    def skip_space(index: int) -> int:
        while index < length and text[index] in " \t\r\n":
            index += 1
        return index

    def line_at(index: int) -> int:
        return bisect.bisect_right(line_starts, index)

    def scan_value(path: Tuple[Any, ...], index: int) -> int:
        index = skip_space(index)
        positions[path] = line_at(index)
        marker = text[index]
        if marker == "{":
            index = skip_space(index + 1)
            if text[index] == "}":
                return index + 1
            while True:
                index = skip_space(index)
                key, end = decoder.raw_decode(text, index)
                if not isinstance(key, str):
                    raise ValueError("expected object key")
                index = skip_space(end)
                if text[index] != ":":
                    raise ValueError("expected colon")
                index = scan_value(path + (key,), index + 1)
                index = skip_space(index)
                if text[index] == ",":
                    index += 1
                    continue
                if text[index] == "}":
                    return index + 1
                raise ValueError("expected comma or closing brace")
        if marker == "[":
            index = skip_space(index + 1)
            if text[index] == "]":
                return index + 1
            item_index = 0
            while True:
                index = scan_value(path + (item_index,), index)
                item_index += 1
                index = skip_space(index)
                if text[index] == ",":
                    index += 1
                    continue
                if text[index] == "]":
                    return index + 1
                raise ValueError("expected comma or closing bracket")
        _, end = decoder.raw_decode(text, index)
        return end

    scan_value((), 0)
    return {
        _json_path_text(path): line for path, line in positions.items()
    }


def _warning_with_location(
    warning: str, data: Dict[str, Any], line_by_path: Mapping[str, int]
) -> str:
    """在警告前附上文件行号，并为物件路径补充原始 JSON 中定义的 id。"""
    prefix, separator, detail = warning.partition("：")
    if not separator:
        return warning
    line = line_by_path.get(prefix)
    note_match = _NOTE_WARNING_PATH.fullmatch(prefix)
    if note_match is not None:
        section, index_text, suffix = note_match.groups()
        index = int(index_text)
        extras: List[str] = []
        notes = data.get(section)
        note = notes[index] if isinstance(notes, list) and index < len(notes) else None
        if isinstance(note, dict):
            note_id = note.get("id")
            if isinstance(note_id, str) and note_id:
                extras.append(f"id={note_id}")
        if line is not None:
            extras.append(f"第 {line} 行")
        if extras:
            prefix = f"{section}[{index}]（{'，'.join(extras)}）{suffix}"
    elif line is not None:
        prefix = f"{prefix}（第 {line} 行）"
    return f"{prefix}：{detail}"


def _unknown_keys(
    mapping: Mapping[str, Any], allowed: set[str], path: str, warnings: List[str]
) -> None:
    for key in mapping:
        if key not in allowed:
            warnings.append(f"{path}.{key}：未识别字段，保存时保留。")


def _inspect_root_fields(data: Dict[str, Any], warnings: List[str]) -> None:
    if "format" in data and not isinstance(data.get("format"), str):
        warnings.append("<root>.format：预期字符串，保存时使用规范值。")
    elif "format" in data and data.get("format") != config.CHART_FORMAT:
        warnings.append("<root>.format：不是当前谱面格式，按可识别 JSON 继续加载。")
    if "version" in data and not isinstance(data.get("version"), (int, float)):
        warnings.append("<root>.version：预期数字，保存时使用规范值。")


def _inspect_metadata_section(data: Dict[str, Any], warnings: List[str]) -> None:
    metadata = data.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            warnings.append("<root>.metadata：预期对象，已使用默认元数据。")
        else:
            _unknown_keys(metadata, _METADATA_KEYS, "metadata", warnings)
            for key in _METADATA_KEYS:
                if key in metadata and not isinstance(metadata[key], str):
                    warnings.append(f"metadata.{key}：预期字符串，加载时会转换。")


def _inspect_timing_section(data: Dict[str, Any], warnings: List[str]) -> None:
    timing = data.get("timing")
    if timing is not None:
        if not isinstance(timing, dict):
            warnings.append("<root>.timing：预期对象，已使用默认时间轴。")
        else:
            _unknown_keys(timing, _TIMING_KEYS, "timing", warnings)
            if "offset_ms" in timing and not isinstance(timing.get("offset_ms"), (int, float)):
                warnings.append("timing.offset_ms：预期数字。")
            segments = timing.get("bpm_segments")
            if segments is not None and not isinstance(segments, list):
                warnings.append("timing.bpm_segments：预期数组。")
            elif isinstance(segments, list):
                for index, segment in enumerate(segments):
                    if not isinstance(segment, dict):
                        warnings.append(f"timing.bpm_segments[{index}]：预期对象，已跳过。")
                        continue
                    _unknown_keys(
                        segment, _BPM_KEYS, f"timing.bpm_segments[{index}]", warnings
                    )
                    for key in ("start_beat", "bpm", "beats_per_bar"):
                        if key in segment and not isinstance(segment.get(key), (int, float)):
                            warnings.append(
                                f"timing.bpm_segments[{index}].{key}：预期数字。"
                            )
                    bpm = segment.get("bpm")
                    if (
                        isinstance(bpm, bool)
                        or (
                            isinstance(bpm, (int, float))
                            and not config.is_valid_bpm(bpm)
                        )
                    ):
                        warnings.append(
                            f"timing.bpm_segments[{index}].bpm：必须是大于 "
                            f"{config.BPM_MIN:g} 且不超过 {config.BPM_MAX:g} 的有限数值。"
                        )


def _inspect_lane_changes_section(data: Dict[str, Any], warnings: List[str]) -> None:
    lane_changes = data.get("lane_changes")
    if lane_changes is not None:
        if not isinstance(lane_changes, dict):
            warnings.append("<root>.lane_changes：预期对象，已忽略。")
        else:
            _unknown_keys(lane_changes, _LANE_CHANGES_KEYS, "lane_changes", warnings)
            events = lane_changes.get("events")
            if events is not None and not isinstance(events, list):
                warnings.append("lane_changes.events：预期数组，已忽略。")
            elif isinstance(events, list):
                for index, event in enumerate(events):
                    path = f"lane_changes.events[{index}]"
                    if not isinstance(event, dict):
                        warnings.append(f"{path}：预期对象，已跳过。")
                        continue
                    _unknown_keys(event, _LANE_CHANGE_EVENT_KEYS, path, warnings)
                    lane = event.get("lane")
                    if "lane" in event and not isinstance(lane, (int, float)):
                        warnings.append(f"{path}.lane：预期数字。")
                    elif isinstance(lane, (int, float)) and not is_temporary_lane(float(lane)):
                        warnings.append(
                            f"{path}.lane：不是临时轨道编号（1.5 / 2.5 / 3.5）。"
                        )
                    kind = event.get("type")
                    if "type" in event and not isinstance(kind, str):
                        warnings.append(f"{path}.type：预期字符串。")
                    elif isinstance(kind, str) and kind not in config.LANE_CHANGE_TYPES:
                        warnings.append(f"{path}.type：未识别的事件类型。")
                    for key in ("start_beat", "end_beat"):
                        if key in event and not isinstance(event.get(key), (int, float)):
                            warnings.append(f"{path}.{key}：预期数字。")
                    start = event.get("start_beat")
                    end = event.get("end_beat")
                    if isinstance(start, (int, float)) and isinstance(end, (int, float)):
                        if float(end) <= float(start):
                            warnings.append(f"{path}：结束拍必须大于开始拍。")


def _inspect_speed_groups_section(data: Dict[str, Any], warnings: List[str]) -> None:
    groups = data.get("speed_groups")
    if groups is not None and not isinstance(groups, list):
        warnings.append("<root>.speed_groups：预期数组，已使用默认速度组。")
    elif isinstance(groups, list):
        for index, group in enumerate(groups):
            if not isinstance(group, dict):
                warnings.append(f"speed_groups[{index}]：预期对象，已跳过。")
                continue
            _unknown_keys(group, _GROUP_KEYS, f"speed_groups[{index}]", warnings)
            if "id" in group and not isinstance(group.get("id"), int):
                warnings.append(f"speed_groups[{index}].id：预期整数。")
            if "name" in group and not isinstance(group.get("name"), str):
                warnings.append(f"speed_groups[{index}].name：预期字符串。")
            if "note_ids" in group and not isinstance(group.get("note_ids"), list):
                warnings.append(f"speed_groups[{index}].note_ids：预期数组。")
            segments = group.get("segments")
            if segments is not None and not isinstance(segments, list):
                warnings.append(f"speed_groups[{index}].segments：预期数组。")
            elif isinstance(segments, list):
                for seg_index, segment in enumerate(segments):
                    if not isinstance(segment, dict):
                        warnings.append(
                            f"speed_groups[{index}].segments[{seg_index}]：预期对象，已跳过。"
                        )
                        continue
                    _unknown_keys(
                        segment,
                        _SPEED_KEYS,
                        f"speed_groups[{index}].segments[{seg_index}]",
                        warnings,
                    )
                    for key in _SPEED_KEYS:
                        if key in segment and not isinstance(segment.get(key), (int, float)):
                            warnings.append(
                                f"speed_groups[{index}].segments[{seg_index}].{key}：预期数字。"
                            )


def _inspect_note_sections(data: Dict[str, Any], warnings: List[str]) -> None:
    for section in ("lanes", "mouse"):
        notes = data.get(section)
        if notes is not None and not isinstance(notes, list):
            warnings.append(f"<root>.{section}：预期数组，已跳过。")
            continue
        if not isinstance(notes, list):
            continue
        for index, note in enumerate(notes):
            path = f"{section}[{index}]"
            if not isinstance(note, dict):
                warnings.append(f"{path}：预期对象，已跳过。")
                continue
            note_type = note.get("type")
            allowed = _COMMON_NOTE_KEYS | _NOTE_KEYS_BY_TYPE.get(str(note_type), set())
            if note_type not in _NOTE_KEYS_BY_TYPE:
                warnings.append(f"{path}.type：未识别物件类型，已跳过。")
            _unknown_keys(note, allowed, path, warnings)
            if "id" in note and not isinstance(note.get("id"), str):
                warnings.append(f"{path}.id：预期字符串。")
            if "group" in note and not isinstance(note.get("group"), int):
                warnings.append(f"{path}.group：预期整数。")
            numeric_keys = {
                NOTE_LANE: ("lane_start", "lane_end", "beat_start", "beat_end"),
                NOTE_REGION: ("beat_start", "beat_end"),
                NOTE_FORBIDDEN: ("beat_start", "beat_end"),
                NOTE_SLIDE: ("beat", "x_start", "x_end"),
            }.get(str(note_type), ())
            for key in numeric_keys:
                if key in note and not isinstance(note.get(key), (int, float)):
                    warnings.append(f"{path}.{key}：预期数字。")
            if note_type == NOTE_LANE:
                for key in ("lane_start", "lane_end"):
                    value = note.get(key)
                    if not isinstance(value, (int, float)):
                        continue
                    if not is_lane_position(float(value)):
                        warnings.append(
                            f"{path}.{key}：不是合法轨道编号"
                            f"（0..5 或 1.5 / 2.5 / 3.5），加载时会吸附到最近轨道。"
                        )
            for curve_key in ("left", "right"):
                curve = note.get(curve_key)
                if curve is None:
                    continue
                if not isinstance(curve, dict):
                    warnings.append(f"{path}.{curve_key}：预期对象。")
                else:
                    _unknown_keys(curve, _CURVE_KEYS, f"{path}.{curve_key}", warnings)
                    for key in ("start", "end"):
                        if key in curve and not isinstance(curve.get(key), (int, float)):
                            warnings.append(f"{path}.{curve_key}.{key}：预期数字。")
                    if "ease" in curve and not isinstance(curve.get("ease"), str):
                        warnings.append(f"{path}.{curve_key}.ease：预期字符串。")


def _inspect_chart_data(data: Dict[str, Any]) -> List[str]:
    """收集未识别字段和明显的类型异常，不阻止可能的物件继续加载。"""
    warnings: List[str] = []
    _unknown_keys(data, _ROOT_KEYS, "<root>", warnings)
    _inspect_root_fields(data, warnings)
    _inspect_metadata_section(data, warnings)
    _inspect_timing_section(data, warnings)
    _inspect_lane_changes_section(data, warnings)
    _inspect_speed_groups_section(data, warnings)
    _inspect_note_sections(data, warnings)
    return warnings



def _has_recognized_root(data: Dict[str, Any]) -> bool:
    """判断文件是否至少有一个符合预期类型的顶层结构。"""
    return (
        isinstance(data.get("format"), str)
        or isinstance(data.get("version"), (int, float))
        or isinstance(data.get("metadata"), dict)
        or isinstance(data.get("timing"), dict)
        or isinstance(data.get("lane_changes"), dict)
        or isinstance(data.get("speed_groups"), list)
        or isinstance(data.get("lanes"), list)
        or isinstance(data.get("mouse"), list)
    )


def ensure_chart_suffix(path: str) -> str:
    """保证谱面文件名以 .json 结尾（只支持 JSON 格式）。"""
    root, ext = os.path.splitext(path)
    if ext.lower() == config.CHART_EXTENSION:
        return path
    # 其它后缀（含 .ivchart）统一写成 .json
    return root + config.CHART_EXTENSION


def default_chart_dir(path: str) -> str:
    return os.path.dirname(os.path.abspath(path)) or os.getcwd()


def paths_refer_to_same_file(path_a: Optional[str], path_b: Optional[str]) -> bool:
    """判断两个路径是否指向同一个文件（文件不存在时退回绝对路径比较）。"""
    if not path_a or not path_b:
        return False
    try:
        return os.path.samefile(path_a, path_b)
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path_a)) == os.path.normcase(
            os.path.abspath(path_b)
        )


def _path_is_inside(path: str, folder: str) -> bool:
    """路径是否位于目标目录内（用于避免误删谱面目录外的原始音频）。"""
    try:
        candidate = os.path.normcase(os.path.abspath(path))
        root = os.path.normcase(os.path.abspath(folder))
        return os.path.commonpath((candidate, root)) == root
    except (OSError, ValueError):
        return False


def _unique_audio_target(folder: str, filename: str) -> str:
    """返回不存在的目标路径：``name.ext``、``name-1.ext``、``name-2.ext``……"""
    stem, extension = os.path.splitext(filename)
    candidate = os.path.join(folder, filename)
    index = 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem}-{index}{extension}")
        index += 1
    return candidate


def save_chart(chart: Chart, path: str) -> str:
    """保存谱面，返回实际写入的路径。"""
    path = ensure_chart_suffix(path)
    folder = default_chart_dir(path)
    os.makedirs(folder, exist_ok=True)
    data = chart.to_dict()
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def load_chart(path: str) -> Tuple[Chart, Dict[str, Any]]:
    """容错读取谱面，返回 (谱面, 原始字典)。

    可识别内容会继续加载；脏字段和跳过的对象记录在 ``chart.load_warnings``，
    并附上原始 JSON 中的物件 id 与文件行号。
    文件不存在、JSON 无效或完全无法识别时抛出异常。
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(f"文件未找到：{path}")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ChartDataError(
            f"不是有效的 JSON：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ChartDataError("谱面文件格式错误：根节点必须是 JSON 对象。")
    if data and not _has_recognized_root(data):
        raise ChartDataError(
            "没有识别到任何谱面字段、物件、BPM、速度组或元数据；文件可能不是本编辑器谱面。"
        )
    chart = Chart.from_dict(data)
    warnings = _inspect_chart_data(data)
    if chart.load_warnings or warnings:
        try:
            line_by_path = _json_line_numbers(text)
        except (IndexError, RecursionError, TypeError, ValueError):
            line_by_path = {}
        chart.load_warnings = [
            _warning_with_location(warning, data, line_by_path)
            for warning in chart.load_warnings
        ]
        warnings = [
            _warning_with_location(warning, data, line_by_path)
            for warning in warnings
        ]
    for warning in warnings:
        if warning not in chart.load_warnings:
            chart.load_warnings.append(warning)
    if data and not _has_recognized_root(data) and not chart.all_notes():
        raise ChartDataError(
            "所有字段都不符合预期，且没有加载到任何物件、BPM、速度组或元数据。"
        )
    return chart, data


def choose_audio_relative_path(audio_path: str) -> str:
    """返回复制到谱面目录后的音频文件名。"""
    return os.path.basename(audio_path)


def copy_audio_into_chart_dir(
    audio_path: str,
    chart_path: str,
    replace_audio_path: Optional[str] = None,
) -> str:
    """复制歌曲到谱面文件所在文件夹，返回谱面内记录的文件名。

    如果谱面尚未保存（chart_path 为空），不写磁盘，返回源音频的绝对路径。
    ``replace_audio_path`` 是当前谱面正在使用的音频；更换音频时只删除谱面
    目录内的旧副本，目录外的原始文件不会被删除。
    """
    if not audio_path:
        return ""
    source = os.path.abspath(audio_path)
    if not os.path.isfile(source):
        raise FileNotFoundError(source)
    if not chart_path:
        return source

    folder = default_chart_dir(chart_path)
    os.makedirs(folder, exist_ok=True)

    # 重新选择当前音频时完全不做文件操作。
    if replace_audio_path and paths_refer_to_same_file(source, replace_audio_path):
        return choose_audio_relative_path(source)

    source_folder = os.path.normcase(os.path.dirname(source))
    if source_folder == os.path.normcase(folder):
        if (
            replace_audio_path
            and _path_is_inside(replace_audio_path, folder)
            and os.path.isfile(replace_audio_path)
        ):
            os.remove(replace_audio_path)
        return choose_audio_relative_path(source)

    desired = os.path.join(folder, os.path.basename(source))
    if paths_refer_to_same_file(source, desired):
        return choose_audio_relative_path(source)

    temp_path: Optional[str] = None
    try:
        # 先完整复制到同目录的临时文件，再删除旧音频并定名。这样新音频复制失败时
        # 不会提前破坏当前谱面仍在使用的旧文件。
        if (
            replace_audio_path
            and _path_is_inside(replace_audio_path, folder)
            and os.path.isfile(replace_audio_path)
        ):
            suffix = os.path.splitext(source)[1]
            fd, temp_path = tempfile.mkstemp(
                prefix=".inverus-audio-", suffix=suffix, dir=folder
            )
            os.close(fd)
            shutil.copy2(source, temp_path)
            os.remove(replace_audio_path)

        target = _unique_audio_target(folder, os.path.basename(source))
        if temp_path:
            os.replace(temp_path, target)
            temp_path = None
        else:
            shutil.copy2(source, target)
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
    return choose_audio_relative_path(target)


def chart_audio_path(chart_path: Optional[str], chart: Chart) -> Optional[str]:
    """返回谱面对应音频的绝对路径（不存在时返回 None）。"""
    return resolve_audio_path(chart.metadata.audio_file, chart_path)


def prepare_audio_for_chart_save(
    chart: Chart, source_chart_path: Optional[str], target_chart_path: str
) -> bool:
    """保存前把音频定稿到目标谱面目录，并更新谱面内的音频路径。"""
    audio_path = chart_audio_path(source_chart_path, chart)
    if audio_path is None:
        return False
    if (
        source_chart_path
        and os.path.normcase(default_chart_dir(source_chart_path))
        == os.path.normcase(default_chart_dir(target_chart_path))
        and _path_is_inside(audio_path, default_chart_dir(target_chart_path))
    ):
        # 普通保存不迁移已有的 audio/ 子目录等目录内布局；另存到新目录时才复制。
        return True
    chart.metadata.audio_file = copy_audio_into_chart_dir(
        audio_path, target_chart_path
    )
    return True
