from __future__ import annotations

from copy import deepcopy
from typing import Any


class CodexStaticInterviewReasoner:
    """One-shot adapter for structured interview results supplied by Codex.

    The adapter never calls a model.  It only lets ``InterviewLabService`` run
    its normal reference, fact, score, freshness, and persistence validation
    around a payload that arrived through the local control plane.
    """

    def __init__(
        self,
        *,
        question_set: dict[str, Any] | None = None,
        candidate_answer: dict[str, Any] | None = None,
        evaluation: dict[str, Any] | None = None,
        session_report: dict[str, Any] | None = None,
    ) -> None:
        self._question_set = deepcopy(question_set)
        self._candidate_answer = deepcopy(candidate_answer)
        self._evaluation = deepcopy(evaluation)
        self._session_report = deepcopy(session_report)

    @staticmethod
    def _required(payload: dict[str, Any] | None, operation: str) -> dict[str, Any]:
        if payload is None:
            raise RuntimeError(f"Codex 未为本次{operation}提交结构化结果")
        if not isinstance(payload, dict):
            raise ValueError(f"Codex {operation}结果必须是 JSON 对象")
        return deepcopy(payload)

    def generate_question_set(
        self,
        *,
        context: dict[str, Any],
        request: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, request, model
        return self._required(self._question_set, "题库")

    def generate_candidate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, question, model
        return self._required(self._candidate_answer, "AI 示范回答")

    def evaluate_answer(
        self,
        *,
        context: dict[str, Any],
        question: dict[str, Any],
        answer: dict[str, Any],
        model: str,
    ) -> dict[str, Any]:
        del context, question, answer, model
        return self._required(self._evaluation, "评分")

    def generate_session_report(
        self,
        *,
        context: dict[str, Any],
        session: dict[str, Any],
        evaluations: list[dict[str, Any]],
        model: str,
    ) -> dict[str, Any]:
        del context, session, evaluations, model
        return self._required(self._session_report, "复盘报告")
