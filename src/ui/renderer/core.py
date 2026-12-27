"""Renderer 组合入口：把各绘制职责组合成一个画布门面。"""

from __future__ import annotations

from .background import BackgroundMixin
from .base import RendererCore
from .frames import FrameMixin
from .mouse import MouseMixin
from .notes import LaneNotesMixin
from .preview import PreviewMixin


class Renderer(
    FrameMixin,
    BackgroundMixin,
    LaneNotesMixin,
    MouseMixin,
    PreviewMixin,
    RendererCore,
):
    """画布渲染门面；绘制实现按职责位于同包各 Mixin 中。"""
