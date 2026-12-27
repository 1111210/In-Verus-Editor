"""谱面数据编辑、自动检查与撤销重做命令。"""

from __future__ import annotations
import os
from typing import (
    Dict,
    Optional,
    Tuple,
)
import config
from chart_io import (
    chart_audio_path,
    copy_audio_into_chart_dir,
    paths_refer_to_same_file,
)
from model.notes import (
    BoundaryCurve,
    ForbiddenRegion,
    MouseRegion,
)
from model.timing import TimingMap
from model.validate import (
    format_report,
    validate_chart,
)
from ui.dialogs import (
    BpmDialog,
    HelpDialog,
    LaneChangeDialog,
    MetadataDialog,
    NoteEditDialog,
    SpeedGroupDialog,
    show_error,
    run_dialog,
)


class EditCommandsMixin:
    """谱面数据编辑、自动检查与撤销重做命令。"""

    def cancel_pending(self) -> None:
        self.controller.cancel_pending()
        self.status("已取消当前放置流程")


    def clear_selection(self) -> None:
        self.document.clear_selection()
        self.status("已清空选择")


    def edit_metadata(self) -> None:
        result = run_dialog(
            MetadataDialog, self, self.theme, self.document.chart.metadata, self.document.path
        )
        if not result:
            return
        audio_source = result.pop("audio_source", None)
        metadata = self.document.chart.metadata
        status_message = ""
        audio_files_changed = False
        if audio_source:
            source = os.path.abspath(audio_source)
            if not self.document.path:
                result["audio_file"] = source
                status_message = "已记录音频，保存谱面时会复制到谱面目录"
            else:
                previous = chart_audio_path(self.document.path, self.document.chart)
                if previous and paths_refer_to_same_file(source, previous):
                    result["audio_file"] = metadata.audio_file
                    status_message = "音频未变化"
                else:
                    self.audio.unload()
                    try:
                        result["audio_file"] = copy_audio_into_chart_dir(
                            source, self.document.path, replace_audio_path=previous
                        )
                    except Exception as exc:  # pragma: no cover - 依赖外部文件
                        result["audio_file"] = metadata.audio_file
                        show_error(self, "复制音频失败", str(exc))
                    else:
                        audio_files_changed = True
                        status_message = f"已更新音频：{result['audio_file']}"

        def _apply() -> None:
            for key, value in result.items():
                setattr(metadata, key, value)

        self.document.apply("修改元数据", _apply)
        if audio_files_changed and not self.document.dirty:
            self.document.dirty = True
            self.document.revision += 1
        if status_message:
            self.status(status_message)
        self._load_audio()


    def edit_timing(self) -> None:
        audio_path = self.audio.path or chart_audio_path(self.document.path, self.document.chart)
        timing: Optional[TimingMap] = run_dialog(
            BpmDialog,
            self,
            self.theme,
            self.document.chart.timing,
            self._beat_hint(),
            audio_path,
        )
        if timing is None:
            return
        self.document.apply("修改 BPM/偏移", lambda: setattr(self.document.chart, "timing", timing))
        self.view.set_beat(self.view.current_beat)
        self.status(f"BPM 列表已更新（{len(timing.segments)} 项），偏移 {timing.offset_ms:g} ms")


    def edit_lane_changes(self) -> None:
        chart = self.document.chart
        changes = run_dialog(
            LaneChangeDialog, self, self.theme, chart.lane_changes, self._beat_hint()
        )
        if changes is None:
            return
        if list(changes.events) == list(chart.lane_changes.events):
            self.status("轨道数改变设置未变化")
            return

        def _apply() -> None:
            chart.lane_changes = changes
            chart.invalidate_order()

        self.document.apply("修改轨道数改变", _apply)
        self.view.sync_lane_count_mode()
        self.status(f"轨道数改变设置已更新（{len(changes)} 个事件）")


    def edit_speed_groups(self) -> None:
        changed = run_dialog(
            SpeedGroupDialog, self, self.theme, self.document, self._beat_hint()
        )
        if changed:
            self.status("速度组已更新")


    def _beat_hint(self) -> str:
        timing = self.document.chart.timing
        beat = self.view.current_beat
        bar, in_bar = timing.bar_index_at(beat)
        bars_note = "" if timing.has_bars_at(beat) else "段内小节线已关闭 · "
        return (
            f"当前判定线：第 {beat:.3f} 拍"
            f"（小节 {bar + 1} 第 {in_bar + 1:.2f} 拍 · {bars_note}"
            f"{self.view.time_label(beat)}）"
        )


    def auto_check_issues(self):
        return validate_chart(self.document.chart, self.document.path)


    def run_auto_check(self) -> None:
        issues = self.auto_check_issues()
        if issues:
            note_ids = [nid for issue in issues for nid in issue.note_ids]
            if note_ids:
                self.document.select_only(note_ids)
                self.status(f"自动检查：发现 {len(issues)} 处问题（相关物件已选中）")
            else:
                self.status(f"自动检查：发现 {len(issues)} 处问题")
        else:
            self.document.clear_selection()
            self.status("自动检查：未发现问题")
        report = format_report(self.document.chart, issues)
        run_dialog(HelpDialog, self, self.theme, "自动检查报告", report)


    def _region_editor(
        self,
        beat_start: float,
        beat_end: float,
        left: Tuple[float, float],
        right: Tuple[float, float],
    ) -> Optional[Dict]:
        template_class = (
            ForbiddenRegion
            if self.controller.tool == config.TOOL_MOUSE_FORBIDDEN
            else MouseRegion
        )
        template = template_class(
            "temp",
            beat_start,
            beat_end,
            BoundaryCurve(float(left[0]), float(left[1])),
            BoundaryCurve(float(right[0]), float(right[1])),
        )
        return run_dialog(
            NoteEditDialog,
            self,
            self.theme,
            template,
            self._beat_hint(),
            speed_groups=self.document.chart.speed_groups,
        )


    def edit_selected(self) -> None:
        note = self.document.single_selected()
        if note is None:
            self.status("编辑功能需要只选择 1 个物件")
            return
        data = run_dialog(
            NoteEditDialog,
            self,
            self.theme,
            note,
            self._beat_hint(),
            speed_groups=self.document.chart.speed_groups,
        )
        if not data:
            return
        self.document.replace_note(note.id, data)
        self.status(f"已更新 {note.id}")


    def set_tool(self, tool: str) -> None:
        self.controller.set_tool(tool)


    def copy_selection(self) -> None:
        count = self.document.copy_selection()
        self.status(f"已复制 {count} 个物件" if count else "未选择任何物件")


    def cut_selection(self) -> None:
        if not self.document.selection:
            self.status("未选择任何物件")
            return
        count = self.document.cut_selection()
        if self.controller.paste_mode:
            self.controller.cancel_pending()
        self.status(f"已剪切 {count} 个物件" if count else "未选择任何物件")


    def begin_paste(self) -> None:
        self.controller.begin_paste()


    def mirror_selection(self) -> None:
        if not self.document.selection:
            self.status("请先选择要镜像的物件")
            return
        count = self.document.mirror_notes(self.document.selection)
        self.status(f"已镜像 {count} 个物件")


    def delete_selection(self) -> None:
        if not self.document.selection:
            return
        count = len(self.document.selection)
        self.document.delete_notes(list(self.document.selection))
        self.status(f"已删除 {count} 个物件")


    def select_all(self) -> None:
        self.document.select_all()
        self.status(f"已选择 {len(self.document.selection)} 个物件")


    def undo(self) -> None:
        label = self.document.undo_label()
        if self.document.undo():
            self.status(f"已撤销：{label}")


    def redo(self) -> None:
        label = self.document.redo_label()
        if self.document.redo():
            self.status(f"已重做：{label}")
