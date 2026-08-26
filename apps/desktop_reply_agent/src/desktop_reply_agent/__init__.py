"""Reusable local desktop reply automation engine."""

from .conversation_summary import RollingSummaryCoordinator
from .hybrid_memory_reader import (
    DisabledEmbeddingProvider,
    EmbeddingProvider,
    HybridMemoryReader,
)
from .memory_fact_management import FactManagementService
from .memory_models import ConversationIdentity, MemoryFact
from .memory_store import MemoryStore
from .models import ChatMessage, MessageDirection, OcrToken, Point, Rect
from .reply_context import ReplyGenerationRequest

__all__ = [
    "ChatMessage",
    "ConversationIdentity",
    "DisabledEmbeddingProvider",
    "EmbeddingProvider",
    "FactManagementService",
    "HybridMemoryReader",
    "MemoryFact",
    "MemoryStore",
    "MessageDirection",
    "OcrToken",
    "Point",
    "Rect",
    "ReplyGenerationRequest",
    "RollingSummaryCoordinator",
]
