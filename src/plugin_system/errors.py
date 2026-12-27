"""插件系统异常：统一携带出错环节、给用户看的信息和折叠详情。"""

from __future__ import annotations


STAGE_MANIFEST = "读取插件清单"
STAGE_PARAMETERS = "参数校验"
STAGE_EXECUTION = "执行插件"
STAGE_RESULT = "检查插件返回值"
STAGE_COMMIT = "提交修改"


class PluginError(Exception):
    """插件流程中可预期的异常；``stage`` 指出发生环节。"""

    def __init__(self, stage: str, message: str, details: str = "") -> None:
        super().__init__(message)
        self.stage = str(stage)
        self.message = str(message)
        self.details = str(details or "")


class PluginCancelled(Exception):
    """用户取消了正在执行的插件，不属于错误，不弹错误窗口。"""
