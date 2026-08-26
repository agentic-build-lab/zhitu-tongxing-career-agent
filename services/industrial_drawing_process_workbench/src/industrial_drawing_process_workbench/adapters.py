from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True, slots=True)
class AdapterOperation:
    adapter: str
    idempotency_key: str
    payload: dict[str, Any]
    status: str


class MockEnterpriseAdapter:
    """Explicit in-memory simulation; it cannot connect to CAD/PLM/MES/ERP systems."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.operations: dict[str, AdapterOperation] = {}

    def apply(self, idempotency_key: str, payload: dict[str, Any], *, fail: bool = False) -> AdapterOperation:
        existing = self.operations.get(idempotency_key)
        if existing:
            if existing.payload != payload:
                raise ValueError("idempotency key reused with different payload")
            return existing
        if fail:
            operation = AdapterOperation(self.name, idempotency_key, payload, "retry_pending")
            self.operations[idempotency_key] = operation
            raise RuntimeError(f"synthetic {self.name} failure")
        operation = AdapterOperation(self.name, idempotency_key, payload, "applied_to_mock")
        self.operations[idempotency_key] = operation
        return operation

    def compensate(self, idempotency_key: str) -> AdapterOperation:
        operation = self.operations[idempotency_key]
        compensated = replace(operation, status="compensated_in_mock")
        self.operations[idempotency_key] = compensated
        return compensated


class IntegrationCoordinator:
    def __init__(self, adapters: tuple[MockEnterpriseAdapter, ...]) -> None:
        self.adapters = adapters
        self.outbox: list[AdapterOperation] = []

    def publish(self, plan_fingerprint: str, payload: dict[str, Any], *, fail_at: str | None = None) -> str:
        applied: list[tuple[MockEnterpriseAdapter, str]] = []
        for adapter in self.adapters:
            key = f"{plan_fingerprint}:{adapter.name}"
            try:
                operation = adapter.apply(key, payload, fail=adapter.name == fail_at)
                self.outbox.append(operation)
                applied.append((adapter, key))
            except RuntimeError:
                self.outbox.append(adapter.operations[key])
                for previous_adapter, previous_key in reversed(applied):
                    self.outbox.append(previous_adapter.compensate(previous_key))
                return "partial_failure_compensated"
        return "published_to_mock_connectors"

