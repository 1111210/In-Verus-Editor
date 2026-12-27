"""插件系统的公共数据契约、执行隔离与事务提交。"""

from __future__ import annotations

from .errors import (
    STAGE_COMMIT,
    STAGE_EXECUTION,
    STAGE_MANIFEST,
    STAGE_PARAMETERS,
    STAGE_RESULT,
    PluginCancelled,
    PluginError,
)

API_VERSION = 1
MANIFEST_VERSION = 1

__all__ = [
    "API_VERSION",
    "MANIFEST_VERSION",
    "PluginCancelled",
    "PluginError",
    "STAGE_COMMIT",
    "STAGE_EXECUTION",
    "STAGE_MANIFEST",
    "STAGE_PARAMETERS",
    "STAGE_RESULT",
]
