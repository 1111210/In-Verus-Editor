"""新建、打开、保存、关闭等文件命令。"""

from __future__ import annotations
import os
from PySide6.QtGui import QCloseEvent
from chart_io import (
    ChartDataError,
    ensure_chart_suffix,
    load_chart,
    prepare_audio_for_chart_save,
    save_chart as write_chart,
)
from model.chart import Chart
from ui.dialogs import (
    SaveChangesDialog,
    ask_open_file,
    ask_save_file,
    show_error,
    show_warning,
    run_dialog,
)


class FileCommandsMixin:
    """新建、打开、保存、关闭等文件命令。"""

    def new_chart(self) -> None:
        if not self._confirm_discard():
            return
        chart = Chart()
        chart.settings = self.editor_settings
        self.document.set_chart(chart)
        self.view.set_chart(self.document.chart, self.editor_settings)
        self.view.set_beat(0.0)
        self.audio.load(None)
        self.controller.cancel_pending()
        self.status("已新建谱面")


    def open_chart(self) -> None:
        if not self._confirm_discard():
            return
        path = ask_open_file(
            self, "打开谱面", "JSON 谱面 (*.json);;全部文件 (*.*)"
        )
        if not path:
            return
        self.load_chart_file(path)


    def open_last_chart(self) -> None:
        path = str(self.editor_settings.last_chart_path or "").strip()
        if not path:
            self.status("还没有上次打开的谱面")
            return
        if not os.path.isfile(path):
            show_error(self, "打开失败", f"上次谱面已不存在：\n{path}")
            return
        if not self._confirm_discard():
            return
        self.load_chart_file(path)


    def load_chart_file(self, path: str) -> None:
        try:
            chart, _raw = load_chart(path)
        except FileNotFoundError as exc:
            show_error(self, "打开失败", str(exc))
            return
        except ChartDataError as exc:
            show_error(self, "打开失败", f"无法读取谱面：\n{exc}")
            return
        except Exception as exc:  # pragma: no cover - 依赖外部文件
            show_error(self, "打开失败", f"无法读取谱面：\n{exc}")
            return
        chart.settings = self.editor_settings
        self.document.set_chart(chart, path)
        self.view.set_chart(chart, self.editor_settings)
        self.view.set_beat(0.0)
        self.controller.cancel_pending()
        self._load_audio()
        self.editor_settings.last_chart_path = os.path.abspath(path)
        self._maybe_save_settings()
        self.status(f"已打开谱面：{os.path.basename(path)}")
        if chart.load_warnings:
            shown = chart.load_warnings[:12]
            extra = len(chart.load_warnings) - len(shown)
            detail = "\n".join(f"· {item}" for item in shown)
            if extra > 0:
                detail += f"\n…另有 {extra} 项未显示。"
            show_warning(
                self,
                "谱面可能有脏数据",
                "已继续加载可识别的物件和数据，保存时会保留未识别字段。\n\n" + detail,
            )


    def save_chart(self, save_as: bool = False) -> bool:
        path = self.document.path
        if save_as or not path:
            path = ask_save_file(
                self,
                "保存谱面",
                (os.path.basename(self.document.path) if self.document.path else "chart.json"),
                "JSON 谱面 (*.json);;全部文件 (*.*)",
            )
            if not path:
                return False
        path = ensure_chart_suffix(path)
        try:
            prepare_audio_for_chart_save(self.document.chart, self.document.path, path)
            written = write_chart(self.document.chart, path)
        except Exception as exc:  # pragma: no cover - 依赖外部文件
            show_error(self, "保存失败", f"无法保存谱面或音频：\n{exc}")
            return False
        self.document.path = written
        self.document.dirty = False
        self.editor_settings.last_chart_path = os.path.abspath(written)
        self._maybe_save_settings()
        self.status(f"已保存：{written}")
        self._load_audio()
        return True


    def _confirm_discard(self) -> bool:
        if not self.document.dirty:
            return True
        answer = run_dialog(SaveChangesDialog, self, self.theme)
        if answer is None:
            return False
        if answer:
            return self.save_chart(False)
        return True


    def on_close(self) -> None:
        self.close()


    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._confirm_discard():
            event.ignore()
            return
        self._closed = True
        self.chart_test.shutdown()
        if hasattr(self, "_timer"):
            self._timer.stop()
        self.qt_app.removeEventFilter(self)
        self._persist_split()
        event.accept()
