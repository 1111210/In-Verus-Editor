"""把已检查的插件改动提交到文档，供界面和测试共用。"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Tuple

from model.document import Document
from model.lanes import LaneChangeMap
from model.notes import Note

from .changes import prepare_changes
from .errors import PluginError, STAGE_COMMIT


def document_state_key(document: Document) -> tuple:
    """判断插件运行期间当前文档、内容和选择是否变化。"""

    return (
        id(document.chart),
        int(document.revision),
        tuple(sorted(document.selection)),
    )


@dataclass(frozen=True)
class PluginApplyResult:
    metadata_fields: Tuple[str, ...]
    removed_ids: Tuple[str, ...]
    added_notes: Tuple[Note, ...]
    timing_changed: bool = False
    speed_groups_changed: bool = False
    lane_changes_changed: bool = False
    audio_changed: bool = False

    @property
    def changed(self) -> bool:
        return bool(
            self.metadata_fields
            or self.removed_ids
            or self.added_notes
            or self.timing_changed
            or self.speed_groups_changed
            or self.lane_changes_changed
        )

    def summary(self) -> str:
        parts = []
        if self.metadata_fields:
            parts.append(f"修改 {len(self.metadata_fields)} 项元数据")
        if self.timing_changed:
            parts.append("修改时间轴")
        if self.speed_groups_changed:
            parts.append("修改速度组")
        if self.lane_changes_changed:
            parts.append("修改轨道数改变")
        if self.removed_ids:
            parts.append(f"删除 {len(self.removed_ids)} 个物件")
        if self.added_notes:
            parts.append(f"新增 {len(self.added_notes)} 个物件")
        return "，".join(parts) if parts else "未修改谱面"


def apply_plugin_changes(
    document: Document,
    snapshot: Mapping[str, Any],
    changes: Any,
    *,
    expected_state: Optional[tuple] = None,
    label: str = "插件",
) -> PluginApplyResult:
    """检查并一次性提交返回值；任何异常都不会留下部分修改。"""

    plan = prepare_changes(snapshot, changes, document.path)
    if expected_state is not None and document_state_key(document) != expected_state:
        raise PluginError(STAGE_COMMIT, "插件执行期间谱面或选择已发生变化，结果未应用。")
    metadata_update = None
    if (
        plan.metadata
        or plan.timing is not None
        or plan.speed_groups is not None
        or plan.lane_changes is not None
    ):
        def metadata_update() -> None:
            for key, value in plan.metadata.items():
                setattr(document.chart.metadata, key, value)
            if plan.timing is not None:
                document.chart.timing = plan.timing
            if plan.speed_groups is not None:
                removed = set(plan.remove_ids)
                groups = [group.clone(group.id, group.name) for group in plan.speed_groups]
                by_id = {group.id: group for group in groups}
                for note in document.chart.all_notes():
                    if note.id in removed:
                        continue
                    target = by_id.get(note.group)
                    if target is not None:
                        target.add_notes([note.id])
                document.chart.replace_speed_groups(groups)
            if plan.lane_changes is not None:
                document.chart.lane_changes = LaneChangeMap(list(plan.lane_changes.events))
                document.chart.invalidate_order()

    try:
        created = document.apply_combined(
            label,
            metadata_update=metadata_update,
            remove_ids=plan.remove_ids,
            add_notes=plan.add_notes,
            select_added=True,
        )
    except PluginError:
        raise
    except Exception as exc:  # pragma: no cover - 防御性边界
        raise PluginError(
            STAGE_COMMIT,
            f"写入谱面失败：{exc}",
            traceback.format_exc(),
        ) from exc
    return PluginApplyResult(
        metadata_fields=tuple(plan.metadata),
        removed_ids=tuple(plan.remove_ids),
        added_notes=tuple(created),
        timing_changed=plan.timing is not None,
        speed_groups_changed=plan.speed_groups is not None,
        lane_changes_changed=plan.lane_changes is not None,
        audio_changed="audio_file" in plan.metadata,
    )
