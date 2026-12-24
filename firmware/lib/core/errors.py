# -*- coding: utf-8 -*-
"""领域异常。API 层把它们映射为 400/404，而不是 500。"""


class RobotError(Exception):
    status = 400


class BadRequest(RobotError):
    status = 400


class NotFound(RobotError):
    status = 404
