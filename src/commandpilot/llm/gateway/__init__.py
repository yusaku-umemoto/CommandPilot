"""LLM の関所（ADR-0018）。部品が LLM を呼ぶ唯一の口。入口の名前を並べるだけ。

使い方：``Gateway.ask(依頼, profile_id=…, permission=…, task=…)`` が、送ってよいかの確認・伏せ字・データの区切り・長さの確認・
呼び出しの数え上げ・型のそろえ・作業記録・トークンと料金の目安を順に行い、答えた／送らなかった／上限に来た／失敗 のどれかを返す。
"""

from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.connect import CUSTOM_COST_NOTICE, ProfileInfo, build_client, cost_notice, endpoint_of
from commandpilot.llm.gateway.connection_check import CONNECTION_CHECK_PROMPT, ConnectionOutcome, check_connection
from commandpilot.llm.gateway.gateway import Gateway, ProfileUsage, preview_request
from commandpilot.llm.gateway.length import HEAD_CHARS, MAX_INPUT_CHARS, TAIL_CHARS, cut_middle
from commandpilot.llm.gateway.permission import FolderGrant, FolderPermission, PermissionSource, UserChoice
from commandpilot.llm.gateway.prompt import GATEWAY_TEXT_VERSION
from commandpilot.llm.gateway.request import (
    Answered,
    AttachmentMark,
    ConfirmedDeviceList,
    DataBlock,
    Failed,
    GatewayRequest,
    GatewayResult,
    ImagePart,
    LimitReached,
    NotSent,
    Preview,
    PreviewAttachment,
    TaskLog,
    TaskTotals,
    TextAnswered,
    TextRequest,
    TextResult,
    TruncatedData,
    Value,
    task_totals,
)
from commandpilot.llm.gateway.schema import FieldError
from commandpilot.llm.gateway.usage import MonthTotals, UsageFileError, UsageStore, usage_file_path

__all__ = [
    "CONNECTION_CHECK_PROMPT",
    "CUSTOM_COST_NOTICE",
    "GATEWAY_TEXT_VERSION",
    "HEAD_CHARS",
    "MAX_INPUT_CHARS",
    "TAIL_CHARS",
    "Answered",
    "AttachmentMark",
    "ConfirmedDeviceList",
    "ConnectionOutcome",
    "DataBlock",
    "FieldError",
    "Failed",
    "FolderGrant",
    "FolderPermission",
    "Gateway",
    "GatewayRequest",
    "GatewayResult",
    "ImagePart",
    "LimitReached",
    "MonthTotals",
    "NotSent",
    "PermissionSource",
    "Preview",
    "PreviewAttachment",
    "ProfileInfo",
    "ProfileUsage",
    "TaskLog",
    "TaskTotals",
    "TextAnswered",
    "TextRequest",
    "TextResult",
    "TruncatedData",
    "Value",
    "UsageFileError",
    "UsageStore",
    "UserChoice",
    "build_client",
    "check_connection",
    "cost_notice",
    "cut_middle",
    "endpoint_of",
    "preview_request",
    "reasons",
    "task_totals",
    "usage_file_path",
]
