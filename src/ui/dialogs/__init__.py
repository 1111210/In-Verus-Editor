"""编辑器的 Qt 对话框。"""

from __future__ import annotations

from .bpm_wizard import BpmWizardDialog
from .common import (
    BaseDialog,
    HelpDialog,
    SaveChangesDialog,
    ShortcutCaptureEdit,
    TextInputDialog,
    ask_open_file,
    ask_open_settings_for_error,
    ask_save_file,
    ask_yes_no,
    dim_label,
    heading_label,
    parse_float,
    parse_int,
    run_dialog,
    show_error,
    show_info,
    show_warning,
)
from .notes import MetadataDialog, NoteEditDialog
from .plugin import PluginErrorDialog, PluginParameterDialog, PluginRunningDialog
from .preferences import SettingsDialog, ShortcutDialog, VolumeDialog
from .timeline import BpmDialog, LaneChangeDialog, SpeedGroupDialog

__all__ = [
    "BaseDialog",
    "BpmDialog",
    "BpmWizardDialog",
    "HelpDialog",
    "LaneChangeDialog",
    "MetadataDialog",
    "NoteEditDialog",
    "PluginErrorDialog",
    "PluginParameterDialog",
    "PluginRunningDialog",
    "SaveChangesDialog",
    "SettingsDialog",
    "ShortcutCaptureEdit",
    "ShortcutDialog",
    "SpeedGroupDialog",
    "TextInputDialog",
    "VolumeDialog",
    "ask_open_file",
    "ask_open_settings_for_error",
    "ask_save_file",
    "ask_yes_no",
    "dim_label",
    "heading_label",
    "parse_float",
    "parse_int",
    "run_dialog",
    "show_error",
    "show_info",
    "show_warning",
]
