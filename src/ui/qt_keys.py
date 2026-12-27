"""把设置中的规范快捷键字符串与 Qt 的 QKeySequence 相互转换。

快捷键设置文件仍保存人类可读的规范字符串（例如 Ctrl Shift O、←、+）；
主窗口用 QAction.setShortcut / setShortcuts 注册，快捷键对话框用
QKeySequenceEdit 录制，冲突判断沿用 shortcuts.py 的 signature 规则。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from shortcuts import (
    modifier_only_token,
    normalize_shortcut,
    shortcut_signature,
    split_shortcut,
)

_QT_KEYS = {
    "Esc": "Esc",
    "Enter": "Enter",
    "Backspace": "Backspace",
    "Delete": "Del",
    "PageUp": "PgUp",
    "PageDown": "PgDown",
    "←": "Left",
    "→": "Right",
    "↑": "Up",
    "↓": "Down",
    "`": "`",
    "+": "+",
    "-": "-",
    "=": "=",
    ",": ",",
    ".": ".",
    "/": "/",
    ";": ";",
    "'": "'",
    "[": "[",
    "]": "]",
    "\\": "\\",
}

_KEY_TO_TOKEN = {
    int(Qt.Key.Key_Escape): "Esc",
    int(Qt.Key.Key_Return): "Enter",
    int(Qt.Key.Key_Enter): "Enter",
    int(Qt.Key.Key_Backspace): "Backspace",
    int(Qt.Key.Key_Delete): "Delete",
    int(Qt.Key.Key_PageUp): "PageUp",
    int(Qt.Key.Key_PageDown): "PageDown",
    int(Qt.Key.Key_Left): "←",
    int(Qt.Key.Key_Right): "→",
    int(Qt.Key.Key_Up): "↑",
    int(Qt.Key.Key_Down): "↓",
    int(Qt.Key.Key_Space): "Space",
    int(Qt.Key.Key_Alt): "Alt",
    int(Qt.Key.Key_Control): "Ctrl",
    int(Qt.Key.Key_Shift): "Shift",
    int(Qt.Key.Key_Plus): "+",
    int(Qt.Key.Key_Minus): "-",
    int(Qt.Key.Key_Equal): "=",
    int(Qt.Key.Key_QuoteLeft): "`",
    int(Qt.Key.Key_Comma): ",",
    int(Qt.Key.Key_Period): ".",
    int(Qt.Key.Key_Slash): "/",
    int(Qt.Key.Key_Semicolon): ";",
    int(Qt.Key.Key_Apostrophe): "'",
    int(Qt.Key.Key_BracketLeft): "[",
    int(Qt.Key.Key_BracketRight): "]",
    int(Qt.Key.Key_Backslash): "\\",
}

MODIFIER_SEQUENCE_TEXT = {"Alt": "Alt", "Ctrl": "Control", "Shift": "Shift"}


def to_qt_key_sequence(value: object) -> Optional[QKeySequence]:
    """规范字符串 -> QKeySequence；无效 / 空配置返回 None。"""
    modifiers, main = split_shortcut(value)
    if main is None:
        # 单按修饰键（Alt 等）也生成 QKeySequence，只用于在菜单与设置里显示；
        # 实际触发由 EditorApp 的按键事件筛选完成，QShortcutMap 不处理这种序列。
        token = modifier_only_token(value)
        if token is None:
            return None
        sequence = QKeySequence.fromString(
            MODIFIER_SEQUENCE_TEXT.get(token, token),
            QKeySequence.SequenceFormat.PortableText,
        )
        if sequence.isEmpty() or sequence.count() == 0:
            return None
        return sequence
    if not str(value).strip():
        return None
    main_text = _QT_KEYS.get(main, main)
    text = "+".join([*modifiers, main_text])
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    if sequence.isEmpty() or sequence.count() == 0:
        return None
    return sequence


def from_qt_key_sequence(sequence: QKeySequence) -> str:
    """QKeySequenceEdit 录制的第一组按键 -> 规范字符串；清空返回空串。"""
    if sequence.isEmpty() or sequence.count() == 0:
        return ""
    combination = sequence[0]
    modifiers = combination.keyboardModifiers()
    tokens: list[str] = []
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        tokens.append("Ctrl")
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        tokens.append("Shift")
    if modifiers & Qt.KeyboardModifier.AltModifier:
        tokens.append("Alt")
    key_value = int(combination.key())
    token = _KEY_TO_TOKEN.get(key_value)
    if token is None:
        if int(Qt.Key.Key_A) <= key_value <= int(Qt.Key.Key_Z):
            token = chr(ord("A") + key_value - int(Qt.Key.Key_A))
        elif int(Qt.Key.Key_0) <= key_value <= int(Qt.Key.Key_9):
            token = chr(ord("0") + key_value - int(Qt.Key.Key_0))
        elif int(Qt.Key.Key_F1) <= key_value <= int(Qt.Key.Key_F35):
            token = f"F{key_value - int(Qt.Key.Key_F1) + 1}"
        else:
            # 未知符号交给 Qt 的 portable text；去掉分隔符后交给统一规范化。
            text = sequence.toString(QKeySequence.SequenceFormat.PortableText)
            return normalize_shortcut(text.replace("+", " "))
    return normalize_shortcut(" ".join([*tokens, token]))


def has_conflict_signature(left: object, right: object) -> bool:
    a = shortcut_signature(left)
    return a is not None and a == shortcut_signature(right)
