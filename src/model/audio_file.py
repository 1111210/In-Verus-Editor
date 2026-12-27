"""音频文件定位与可读性检查（只依赖标准库，供数据层和读写层共用）。"""

from __future__ import annotations

import os
from typing import Optional


def resolve_audio_path(audio_file: Optional[str], chart_path: Optional[str]) -> Optional[str]:
    """定位谱面引用的音频，返回存在的文件绝对路径；找不到时返回 None。

    相对路径依次按谱面所在目录、当前工作目录、谱面目录下的 ``audio/`` 子目录查找。
    这套顺序与读档、播放和保存时使用的定位方式一致。
    """

    rel = (audio_file or "").strip()
    if not rel:
        return None
    chart_dir = os.path.dirname(os.path.abspath(chart_path)) if chart_path else ""
    candidates = []
    if os.path.isabs(rel):
        candidates.append(rel)
    else:
        if chart_dir:
            candidates.append(os.path.join(chart_dir, rel))
        candidates.append(os.path.abspath(rel))
        if chart_dir:
            # 谱面内的音频也可以只写文件名，实际文件位于谱面目录的 audio/ 下。
            candidates.append(os.path.join(chart_dir, "audio", os.path.basename(rel)))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


def audio_file_problem(path: str) -> Optional[str]:
    """尝试以二进制方式打开并读取音频文件；正常时返回 None，否则返回原因。"""

    try:
        with open(path, "rb") as handle:
            head = handle.read(1)
    except OSError as exc:
        return str(exc) or exc.__class__.__name__
    if not head:
        return "文件为空"
    return None
