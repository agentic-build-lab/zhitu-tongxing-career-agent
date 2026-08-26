"""Isolated, preview-first browser executor for candidate applications."""

from .models import ExecutionRequest, ExecutionResult
from .safety import (
    element_snapshot,
    is_final_external_action,
    is_sensitive_input,
    page_snapshot,
)

__all__ = [
    "ExecutionRequest",
    "ExecutionResult",
    "element_snapshot",
    "is_final_external_action",
    "is_sensitive_input",
    "page_snapshot",
]
