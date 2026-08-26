from __future__ import annotations

import secrets
import sqlite3
from typing import Annotated, Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException
from desktop_reply_agent.career_agent_gateway import CareerAgentGateway
from desktop_reply_agent.candidate_preference_service import (
    CandidatePreferenceConflictError,
    CandidatePreferenceDraftNotFoundError,
)

from .api_models import (
    ArtifactCreateRequest,
    CandidateLocationAnchorUpsertRequest,
    CandidatePrivateLocationPurgeRequest,
    CandidatePrivateLocationSaveRequest,
    CandidatePreferenceDraftApplyRequest,
    CandidatePreferenceDraftCreateRequest,
    CandidatePreferenceReassessmentRequest,
    CommuteAssessmentCreateRequest,
    CommutePreferenceUpsertRequest,
    CandidateDocumentProposalRequest,
    InterviewAiAnswerCreateRequest,
    InterviewEvaluationCreateRequest,
    InterviewQuestionSetCreateRequest,
    InterviewReportCreateRequest,
    InterviewSessionCreateRequest,
    HrRequirementRecordRequest,
    JobDetailRecordRequest,
    JobFilterPresetUpsertRequest,
    JobQueryRequest,
    LocationStorageAuthorizationCreateRequest,
    LearningBriefQuery,
    LearningPlanCreateRequest,
    LearningPlanListQuery,
    LearningTaskProposalRequest,
    OfferClaimCreateRequest,
    OfferComparisonRequest,
    OfferDocumentProposalRequest,
    OfferDraftCreateRequest,
    OpportunityLocationUpsertRequest,
    PreferredRegionUpsertRequest,
    RecruitmentProcessPreferenceUpsertRequest,
    ResumeMasterCreateRequest,
    ResumeRevisionCreateRequest,
    ResumeVariantCreateRequest,
    RouteAuthorizationCreateRequest,
    SourceDocumentContextQuery,
    SourceDocumentListQuery,
    WorkItemCancelRequest,
    WorkItemClaimRequest,
    WorkItemCompleteRequest,
    WorkItemCreateRequest,
    WorkItemFailureRequest,
    WorkItemRenewRequest,
)
from .runtime_config import CareerAgentApiSettings


MAX_REQUEST_BODY_BYTES = 1_048_576


class RequestBodyLimitMiddleware:
    """Buffer at most one bounded local request body before FastAPI parses it."""

    def __init__(self, app, max_bytes: int = MAX_REQUEST_BODY_BYTES):  # type: ignore[no-untyped-def]
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope.get("type") != "http" or scope.get("method") not in {
            "POST",
            "PUT",
            "PATCH",
        }:
            await self.app(scope, receive, send)
            return
        messages: list[dict[str, Any]] = []
        total_size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message.get("type") != "http.request":
                break
            total_size += len(message.get("body", b""))
            if total_size > self.max_bytes:
                request_id = uuid4().hex
                response = JSONResponse(
                    status_code=413,
                    content={
                        "ok": False,
                        "error": {
                            "code": "request_too_large",
                            "message": "请求体不能超过1MB",
                        },
                        "meta": {
                            "requestId": request_id,
                            "liveExternalWritesEnabled": False,
                        },
                    },
                    headers={
                        "X-Request-Id": request_id,
                        "Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff",
                    },
                )
                await response(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        index = 0

        async def replay_receive() -> dict[str, Any]:
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, replay_receive, send)


def _success(data: Any, request: Request) -> dict[str, Any]:
    return {
        "ok": True,
        "data": data,
        "meta": {
            "requestId": request.state.request_id,
            "contractVersion": "1.0",
            "liveExternalWritesEnabled": False,
        },
    }


def _build_access_guard(expected_token: str):  # type: ignore[no-untyped-def]
    bearer = HTTPBearer(auto_error=False)

    def require_access_token(credentials=Depends(bearer)) -> None:  # type: ignore[no-untyped-def]
        if (
            credentials is None
            or credentials.scheme.casefold() != "bearer"
            or not secrets.compare_digest(credentials.credentials, expected_token)
        ):
            raise HTTPException(status_code=401, detail="访问令牌无效")

    return require_access_token


def create_http_application(
    settings: CareerAgentApiSettings | None = None,
    gateway: CareerAgentGateway | None = None,
) -> FastAPI:
    resolved_settings = settings or CareerAgentApiSettings.from_environment()
    resolved_settings.validate()
    resolved_gateway = gateway or CareerAgentGateway(
        resolved_settings.career_database_path
    )
    authorize = _build_access_guard(resolved_settings.access_token)

    application = FastAPI(
        title="AI职业代理本地API",
        description=(
            "供本地前端、Codex和现有MCP适配器复用的职业代理接口。"
            "当前版本不提供真实投递或真实消息发送接口。"
        ),
        version="0.1.0",
    )
    application.state.settings = resolved_settings
    application.state.gateway = resolved_gateway
    application.add_middleware(
        RequestBodyLimitMiddleware,
        max_bytes=MAX_REQUEST_BODY_BYTES,
    )

    @application.middleware("http")
    async def add_request_id(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.request_id = uuid4().hex
        response: Any
        if request.method in {"POST", "PUT", "PATCH"}:
            content_length = request.headers.get("content-length", "").strip()
            try:
                declared_size = int(content_length) if content_length else 0
            except ValueError:
                declared_size = -1
            if declared_size < 0:
                response = JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": {
                            "code": "invalid_content_length",
                            "message": "请求体长度无效",
                        },
                        "meta": {
                            "requestId": request.state.request_id,
                            "liveExternalWritesEnabled": False,
                        },
                    },
                )
            elif declared_size > MAX_REQUEST_BODY_BYTES:
                response = JSONResponse(
                    status_code=413,
                    content={
                        "ok": False,
                        "error": {
                            "code": "request_too_large",
                            "message": "请求体不能超过1MB",
                        },
                        "meta": {
                            "requestId": request.state.request_id,
                            "liveExternalWritesEnabled": False,
                        },
                    },
                )
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @application.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError) -> JSONResponse:
        preset_conflict = exc.__class__.__name__ == "JobFilterPresetConflictError"
        location_conflict = exc.__class__.__name__ in {
            "CandidateLocationConflictError",
            "CandidateLocationVersionConflictError",
        }
        conflict = preset_conflict or location_conflict
        if location_conflict:
            details = {
                "domain": getattr(exc, "domain", ""),
                "expectedFingerprint": getattr(
                    exc,
                    "expected_fingerprint",
                    None,
                ),
                "currentFingerprint": getattr(
                    exc,
                    "current_fingerprint",
                    None,
                ),
                "expectedVersion": getattr(exc, "expected_version", None),
                "currentVersion": getattr(exc, "current_version", None),
            }
        elif preset_conflict:
            details = {
                "expectedVersion": getattr(exc, "expected_version", None),
                "currentVersion": getattr(exc, "current_version", None),
            }
        else:
            details = None
        return JSONResponse(
            status_code=409 if conflict else 400,
            content={
                "ok": False,
                "error": {
                    "code": (
                        "job_filter_preset_conflict"
                        if preset_conflict
                        else "candidate_location_conflict"
                        if location_conflict
                        else "invalid_request"
                    ),
                    "message": str(exc),
                    **({"details": details} if details is not None else {}),
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(KeyError)
    async def handle_key_error(request: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": str(exc).strip("'\""),
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(CandidatePreferenceConflictError)
    async def handle_preference_conflict(
        request: Request,
        exc: CandidatePreferenceConflictError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": {
                    "code": "preference_conflict",
                    "message": "偏好已变化，请刷新后重试",
                    "details": {
                        "expectedPreferenceFingerprint": (
                            exc.expected_fingerprint
                        ),
                        "currentPreferenceFingerprint": exc.current_fingerprint,
                    },
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(CandidatePreferenceDraftNotFoundError)
    async def handle_preference_draft_not_found(
        request: Request,
        exc: CandidatePreferenceDraftNotFoundError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "error": {
                    "code": "preference_draft_not_found",
                    "message": str(exc),
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(PermissionError)
    async def handle_permission_error(
        request: Request,
        exc: PermissionError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={
                "ok": False,
                "error": {"code": "forbidden", "message": str(exc)},
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": {
                    "code": "unauthorized" if exc.status_code == 401 else "http_error",
                    "message": str(exc.detail),
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        # Pydantic's raw error payload can contain the rejected input value.
        # Keep only contract diagnostics so API keys, profile text, and chat
        # content are never reflected back by the validation handler.
        safe_details = [
            {
                "type": error.get("type", "validation_error"),
                "location": list(error.get("loc", ())),
                "message": error.get("msg", "字段无效"),
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "error": {
                    "code": "validation_error",
                    "message": "请求字段或结构不符合接口契约",
                    "details": safe_details,
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(sqlite3.OperationalError)
    async def handle_database_operational_error(
        request: Request,
        exc: sqlite3.OperationalError,
    ) -> JSONResponse:
        busy = "locked" in str(exc).casefold() or "busy" in str(exc).casefold()
        return JSONResponse(
            status_code=503 if busy else 500,
            content={
                "ok": False,
                "error": {
                    "code": "database_busy" if busy else "database_error",
                    "message": (
                        "本地数据库正忙，请稍后重试"
                        if busy
                        else "本地数据库操作失败"
                    ),
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        _ = exc
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": {
                    "code": "internal_error",
                    "message": "本地职业代理发生未预期错误",
                },
                "meta": {
                    "requestId": request.state.request_id,
                    "liveExternalWritesEnabled": False,
                },
            },
        )

    @application.get("/healthz", tags=["系统"])
    def health(request: Request) -> dict[str, Any]:
        return _success(
            {
                "status": "ok",
                "service": "career_agent_api",
                "loopbackOnly": True,
                "authenticationRequired": True,
                "liveExternalWritesEnabled": False,
            },
            request,
        )

    protected_dependencies = [Depends(authorize)]

    @application.get(
        "/api/profile/preferences",
        tags=["候选人偏好"],
        dependencies=protected_dependencies,
    )
    def candidate_preferences(
        request: Request,
        profile_id: str = Query(
            default="primary",
            alias="profileId",
            min_length=1,
            max_length=128,
        ),
        history_limit: int = Query(
            default=20,
            alias="historyLimit",
            ge=1,
            le=100,
        ),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_preferences(
                profile_id,
                history_limit=history_limit,
            ),
            request,
        )

    @application.post(
        "/api/profile/preference_drafts",
        tags=["候选人偏好"],
        dependencies=protected_dependencies,
    )
    def create_candidate_preference_draft(
        payload: CandidatePreferenceDraftCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_create_preference_draft(
                expected_preference_fingerprint=(
                    payload.expected_preference_fingerprint
                ),
                patch=payload.patch,
                profile_id=payload.profile_id,
                source="local_api",
                undo_previous_version=payload.undo_previous_version,
            ),
            request,
        )

    @application.get(
        "/api/profile/preference_drafts/{draft_id}",
        tags=["候选人偏好"],
        dependencies=protected_dependencies,
    )
    def get_candidate_preference_draft(
        request: Request,
        draft_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_get_preference_draft(draft_id),
            request,
        )

    @application.post(
        "/api/profile/preference_drafts/{draft_id}/apply",
        tags=["候选人偏好"],
        dependencies=protected_dependencies,
    )
    def apply_candidate_preference_draft(
        payload: CandidatePreferenceDraftApplyRequest,
        request: Request,
        draft_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_apply_user_preference_draft(
                draft_id,
                expected_preference_fingerprint=(
                    payload.expected_preference_fingerprint
                ),
                confirmed=payload.confirmed,
                authorization_note=payload.authorization_note,
                source="local_api",
                profile_id=payload.profile_id,
            ),
            request,
        )

    @application.post(
        "/api/profile/preferences/reassess",
        tags=["候选人偏好"],
        dependencies=protected_dependencies,
    )
    def retry_candidate_preference_reassessment(
        payload: CandidatePreferenceReassessmentRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_retry_preference_reassessment(
                profile_id=payload.profile_id,
            ),
            request,
        )

    # Local source documents: paths are intentionally absent from every
    # request contract.  Reads require prior user consent in the document
    # repository; model writes can create drafts or unreviewed claims only.

    @application.get(
        "/api/v1/source-documents",
        tags=["本地资料"],
        dependencies=protected_dependencies,
    )
    def source_documents(
        request: Request,
        filters: Annotated[SourceDocumentListQuery, Query()],
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.source_documents(
                owner_type=filters.owner_type,
                owner_id=filters.owner_id,
                document_kind=filters.document_kind,
                limit=filters.limit,
            ),
            request,
        )

    @application.get(
        "/api/v1/source-documents/{document_id}/context",
        tags=["本地资料"],
        dependencies=protected_dependencies,
    )
    def source_document_context(
        request: Request,
        filters: Annotated[SourceDocumentContextQuery, Query()],
        document_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.source_document_context(
                document_id,
                query=filters.query,
                term_codes=filters.term_codes,
                max_chars=filters.max_chars,
                if_none_match=filters.if_none_match,
            ),
            request,
        )

    @application.post(
        "/api/v1/source-documents/{document_id}/candidate-evidence-drafts",
        tags=["本地资料"],
        dependencies=protected_dependencies,
    )
    def create_candidate_evidence_drafts_from_document(
        payload: CandidateDocumentProposalRequest,
        request: Request,
        document_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_submit_document_proposal(
                document_id=document_id,
                expected_document_fingerprint=(
                    payload.expected_document_fingerprint
                ),
                proposal=payload.gateway_proposal(),
                profile_id=payload.profile_id,
            ),
            request,
        )

    @application.post(
        (
            "/api/v1/source-documents/{document_id}/offer-versions/"
            "{offer_version_id}/term-claim-drafts"
        ),
        tags=["本地资料"],
        dependencies=protected_dependencies,
    )
    def create_offer_term_claim_drafts_from_document(
        payload: OfferDocumentProposalRequest,
        request: Request,
        document_id: str = ApiPath(min_length=1, max_length=160),
        offer_version_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_submit_document_proposal(
                offer_version_id=offer_version_id,
                document_id=document_id,
                expected_document_fingerprint=(
                    payload.expected_document_fingerprint
                ),
                claims=[claim.model_dump() for claim in payload.claims],
                document_source_type=payload.document_source_type,
            ),
            request,
        )

    # Learning Center: Codex may create plans and task proposals only while
    # they remain drafts.  Activation, confirmation and completion are local
    # user actions and intentionally have no HTTP routes.

    @application.get(
        "/api/v1/learning-plans",
        tags=["学习中心"],
        dependencies=protected_dependencies,
    )
    def learning_plans(
        request: Request,
        filters: Annotated[LearningPlanListQuery, Query()],
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_plans(filters.profile_id),
            request,
        )

    @application.post(
        "/api/v1/learning-plans",
        tags=["学习中心"],
        dependencies=protected_dependencies,
    )
    def create_learning_plan_draft(
        payload: LearningPlanCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_create_codex_plan(
                profile_id=payload.profile_id,
                opportunity_id=payload.opportunity_id,
                weekly_minutes=payload.weekly_minutes,
                duration_days=payload.duration_days,
            ),
            request,
        )

    @application.get(
        "/api/v1/learning-plans/{plan_id}/brief",
        tags=["学习中心"],
        dependencies=protected_dependencies,
    )
    def learning_plan_brief(
        request: Request,
        filters: Annotated[LearningBriefQuery, Query()],
        plan_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_brief(
                plan_id,
                known_fingerprint=filters.known_fingerprint,
                known_section_fingerprints=filters.section_fingerprints(),
            ),
            request,
        )

    @application.get(
        "/api/v1/learning-plans/{plan_id}/details/{kind}/{entity_id}",
        tags=["学习中心"],
        dependencies=protected_dependencies,
    )
    def learning_plan_detail(
        request: Request,
        plan_id: str = ApiPath(min_length=1, max_length=160),
        kind: str = ApiPath(pattern=r"^(?:gap|task|attempt)$"),
        entity_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_detail(
                plan_id=plan_id,
                kind=kind,
                entity_id=entity_id,
            ),
            request,
        )

    @application.post(
        "/api/v1/learning-plans/{plan_id}/task-drafts",
        tags=["学习中心"],
        dependencies=protected_dependencies,
    )
    def create_learning_task_draft(
        payload: LearningTaskProposalRequest,
        request: Request,
        plan_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_submit_codex_task_proposal(
                plan_id=plan_id,
                gap_id=payload.gap_id,
                task_type=payload.task_type,
                title=payload.title,
                objective=payload.objective,
                steps=payload.steps,
                success_criteria=payload.success_criteria,
                estimated_minutes=payload.estimated_minutes,
                expected_plan_revision=payload.expected_plan_revision,
            ),
            request,
        )

    @application.get(
        "/api/v1/status",
        tags=["系统"],
        dependencies=protected_dependencies,
    )
    def status(request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.status(), request)

    @application.get(
        "/api/v1/database/health",
        tags=["系统"],
        dependencies=protected_dependencies,
    )
    def database_health(request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.database_health(), request)

    @application.post(
        "/api/v1/database/backups",
        tags=["系统"],
        dependencies=protected_dependencies,
    )
    def create_database_backup(request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.create_database_backup(), request)

    @application.get(
        "/api/v1/profile",
        tags=["画像"],
        dependencies=protected_dependencies,
    )
    def profile(request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.profile(), request)

    @application.get(
        "/api/v1/candidate/location-workspace",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def candidate_location_workspace(
        request: Request,
        profile_id: str = Query(
            default="primary",
            alias="profileId",
            min_length=1,
            max_length=128,
        ),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.candidate_location_snapshot(profile_id),
            request,
        )

    @application.put(
        "/api/v1/candidate/recruitment-process-preference",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_recruitment_process_preference(
        payload: RecruitmentProcessPreferenceUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        values = payload.model_dump(
            by_alias=True,
            exclude={"expected_fingerprint"},
        )
        return _success(
            resolved_gateway.save_candidate_recruitment_process_preference(
                payload=values,
                expected_fingerprint=payload.expected_fingerprint,
            ),
            request,
        )

    @application.put(
        "/api/v1/candidate/commute-preference",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_commute_preference(
        payload: CommutePreferenceUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        values = payload.model_dump(
            by_alias=True,
            exclude={"expected_fingerprint"},
        )
        return _success(
            resolved_gateway.save_candidate_commute_preference(
                payload=values,
                expected_fingerprint=payload.expected_fingerprint,
            ),
            request,
        )

    @application.put(
        "/api/v1/candidate/location-anchors/{anchor_id}",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_candidate_location_anchor(
        anchor_id: str,
        payload: CandidateLocationAnchorUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        values = payload.model_dump(
            by_alias=True,
            exclude={"expected_version", "expected_collection_fingerprint"},
        )
        return _success(
            resolved_gateway.save_candidate_location_anchor(
                anchor_id=anchor_id,
                payload=values,
                expected_version=payload.expected_version,
                expected_collection_fingerprint=(
                    payload.expected_collection_fingerprint
                ),
            ),
            request,
        )

    @application.put(
        "/api/v1/candidate/preferred-regions/{region_id}",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_candidate_preferred_region(
        region_id: str,
        payload: PreferredRegionUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        values = payload.model_dump(
            by_alias=True,
            exclude={"expected_version", "expected_collection_fingerprint"},
        )
        return _success(
            resolved_gateway.save_candidate_preferred_region(
                region_id=region_id,
                payload=values,
                expected_version=payload.expected_version,
                expected_collection_fingerprint=(
                    payload.expected_collection_fingerprint
                ),
            ),
            request,
        )

    @application.post(
        "/api/v1/candidate/location-storage-authorizations",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def grant_location_storage_authorization(
        payload: LocationStorageAuthorizationCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.grant_candidate_location_storage_authorization(
                profile_id=payload.profile_id,
                max_precision=payload.max_precision,
                purpose=payload.purpose,
                confirmed=payload.confirmed,
            ),
            request,
        )

    @application.put(
        "/api/v1/candidate/location-anchors/{anchor_id}/private-location",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_candidate_private_location(
        anchor_id: str,
        payload: CandidatePrivateLocationSaveRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.save_candidate_private_location(
                anchor_id=anchor_id,
                payload=payload.private_location.model_dump(by_alias=True),
                storage_authorization_id=payload.storage_authorization_id,
                expected_anchor_version=payload.expected_anchor_version,
            ),
            request,
        )

    @application.post(
        "/api/v1/candidate/location-anchors/{anchor_id}/private-location/purge",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def purge_candidate_private_location(
        anchor_id: str,
        payload: CandidatePrivateLocationPurgeRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.purge_candidate_private_location(
                anchor_id,
                expected_anchor_version=payload.expected_anchor_version,
                storage_authorization_id=payload.storage_authorization_id,
            ),
            request,
        )

    @application.delete(
        "/api/v1/candidate/location-storage-authorizations/{authorization_id}",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def revoke_location_storage_authorization(
        authorization_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.revoke_candidate_location_storage_authorization(
                authorization_id
            ),
            request,
        )

    @application.post(
        "/api/v1/candidate/route-authorizations",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def grant_route_authorization(
        payload: RouteAuthorizationCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.grant_candidate_route_authorization(
                profile_id=payload.profile_id,
                provider_name=payload.provider_name,
                max_precision=payload.max_precision,
                purpose=payload.purpose,
                single_use=payload.single_use,
                confirmed=payload.confirmed,
            ),
            request,
        )

    @application.delete(
        "/api/v1/candidate/route-authorizations/{authorization_id}",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def revoke_route_authorization(
        authorization_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.revoke_candidate_route_authorization(
                authorization_id
            ),
            request,
        )

    @application.get(
        "/api/v1/jobs",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def jobs(
        request: Request,
        status_filter: str = Query(default="", alias="status"),
        query: str = "",
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.jobs(
                status=status_filter,
                query=query,
                limit=limit,
            ),
            request,
        )

    @application.post(
        "/api/v1/jobs/query",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def query_jobs(
        payload: JobQueryRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.jobs_query(
                filters=payload.filters,
                sort=payload.sort,
                limit=payload.limit,
            ),
            request,
        )

    @application.get(
        "/api/v1/job-filter-presets",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def job_filter_presets(
        request: Request,
        profile_id: str = Query(default="primary", alias="profileId", min_length=1, max_length=128),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.job_filter_presets(profile_id), request)

    @application.get(
        "/api/v1/job-filter-presets/{preset_id}",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def job_filter_preset(preset_id: str, request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.job_filter_preset(preset_id), request)

    @application.put(
        "/api/v1/job-filter-presets/{preset_id}",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def save_job_filter_preset(
        preset_id: str,
        payload: JobFilterPresetUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.save_job_filter_preset(
                preset_id=preset_id,
                name=payload.name,
                filters=payload.filters,
                sort=payload.sort,
                profile_id=payload.profile_id,
                expected_version=payload.expected_version,
            ),
            request,
        )

    @application.delete(
        "/api/v1/job-filter-presets/{preset_id}",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def delete_job_filter_preset(
        preset_id: str,
        request: Request,
        expected_version: int | None = Query(
            default=None,
            alias="expectedVersion",
            ge=0,
        ),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.delete_job_filter_preset(
                preset_id,
                expected_version=expected_version,
            ),
            request,
        )

    @application.get(
        "/api/v1/jobs/{opportunity_id}",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def job(opportunity_id: str, request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.job(opportunity_id), request)

    @application.get(
        "/api/v1/jobs/{opportunity_id}/decision-dossier",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def job_decision_dossier(
        opportunity_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.job_decision_dossier(opportunity_id),
            request,
        )

    @application.get(
        "/api/v1/jobs/{opportunity_id}/decision-workspace",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def job_decision_workspace(
        opportunity_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.job_decision_workspace(opportunity_id),
            request,
        )

    @application.put(
        "/api/v1/jobs/{opportunity_id}/location",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def save_opportunity_location(
        opportunity_id: str,
        payload: OpportunityLocationUpsertRequest,
        request: Request,
    ) -> dict[str, Any]:
        values = payload.model_dump(
            by_alias=True,
            exclude={"expected_version"},
        )
        return _success(
            resolved_gateway.save_opportunity_location(
                opportunity_id=opportunity_id,
                payload=values,
                expected_version=payload.expected_version,
            ),
            request,
        )

    @application.post(
        "/api/v1/jobs/{opportunity_id}/commute-assessments",
        tags=["candidate_location"],
        dependencies=protected_dependencies,
    )
    def assess_candidate_commute(
        opportunity_id: str,
        payload: CommuteAssessmentCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        one_time_origin = (
            payload.one_time_origin.model_dump(by_alias=True)
            if payload.one_time_origin is not None
            else None
        )
        return _success(
            resolved_gateway.assess_candidate_commute(
                profile_id=payload.profile_id,
                opportunity_id=opportunity_id,
                transport_mode=payload.transport_mode,
                use_saved_origin=payload.use_saved_origin,
                anchor_id=payload.anchor_id,
                one_time_origin=one_time_origin,
                route_authorization_id=payload.route_authorization_id,
            ),
            request,
        )

    @application.put(
        "/api/v1/jobs/{opportunity_id}/details",
        tags=["岗位"],
        dependencies=protected_dependencies,
    )
    def record_job_details(
        opportunity_id: str,
        payload: JobDetailRecordRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.record_job_details(
                opportunity_id=opportunity_id,
                jd_text=payload.jd_text,
                role_responsibilities=payload.role_responsibilities,
                source_url=payload.source_url,
                source_title=payload.source_title,
                captured_at=payload.captured_at,
                source_type=payload.source_type,
            ),
            request,
        )

    @application.get(
        "/api/v1/jobs/{opportunity_id}/application-readiness",
        tags=["草稿"],
        dependencies=protected_dependencies,
    )
    def application_readiness(
        opportunity_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.application_readiness(opportunity_id),
            request,
        )

    @application.post(
        "/api/v1/jobs/{opportunity_id}/application-drafts",
        tags=["草稿"],
        dependencies=protected_dependencies,
    )
    def create_application_draft(
        opportunity_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.create_application_draft(opportunity_id),
            request,
        )

    @application.get(
        "/api/v1/requirements/learning-gaps",
        tags=["能力缺口"],
        dependencies=protected_dependencies,
    )
    def learning_gaps(
        request: Request,
        limit: int = Query(default=100, ge=1, le=1000),
        direction_id: str = "",
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.learning_gaps(
                limit=limit,
                direction_id=direction_id,
            ),
            request,
        )

    @application.get(
        "/api/v1/jobs/{opportunity_id}/requirement-intelligence",
        tags=["要求情报"],
        dependencies=protected_dependencies,
    )
    def requirement_intelligence_workspace(
        request: Request,
        opportunity_id: str = ApiPath(min_length=1, max_length=128),
        market_limit: int = Query(default=100, ge=1, le=200),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.requirement_intelligence_workspace(
                opportunity_id,
                market_limit=market_limit,
            ),
            request,
        )

    @application.get(
        "/api/v1/requirements/intelligence/market",
        tags=["要求情报"],
        dependencies=protected_dependencies,
    )
    def requirement_intelligence_market(
        request: Request,
        limit: int = Query(default=100, ge=1, le=200),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.requirement_intelligence_market(limit=limit),
            request,
        )

    @application.post(
        "/api/v1/opportunities/{opportunity_id}/requirements/hr-message",
        tags=["能力缺口"],
        dependencies=protected_dependencies,
    )
    def record_hr_requirements(
        request: Request,
        payload: HrRequirementRecordRequest,
        opportunity_id: str = ApiPath(min_length=1, max_length=128),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.record_hr_requirements(
                opportunity_id,
                payload.message_text,
            ),
            request,
        )

    @application.get(
        "/api/v1/work-items",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def list_work_items(
        request: Request,
        status_filter: str = Query(default="", alias="status"),
        opportunity_id: str = "",
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.list(
                status=status_filter,
                opportunity_id=opportunity_id,
                limit=limit,
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def create_work_item(
        payload: WorkItemCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.enqueue(
                work_type=payload.validated_work_type(),
                opportunity_id=payload.opportunity_id,
                conversation_key=payload.conversation_key,
                priority=payload.priority,
                input_payload=payload.input_payload,
                actor="codex",
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items/claim",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def claim_work_item(
        payload: WorkItemClaimRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.claim_next(
                actor="codex",
                lease_minutes=payload.lease_minutes,
            ),
            request,
        )

    @application.get(
        "/api/v1/work-items/{work_item_id}",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def get_work_item(work_item_id: str, request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.control.get(work_item_id), request)

    @application.post(
        "/api/v1/work-items/{work_item_id}/artifacts",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def create_artifact(
        work_item_id: str,
        payload: ArtifactCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.submit_artifact(
                work_item_id,
                actor="codex",
                artifact_type=payload.validated_artifact_type(),
                content_payload=payload.content_payload,
                claim_token=payload.claim_token,
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items/{work_item_id}/complete",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def complete_work_item(
        work_item_id: str,
        payload: WorkItemCompleteRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.complete(
                work_item_id,
                actor="codex",
                claim_token=payload.claim_token,
                result_payload=payload.result_payload,
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items/{work_item_id}/fail",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def fail_work_item(
        work_item_id: str,
        payload: WorkItemFailureRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.fail(
                work_item_id,
                actor="codex",
                claim_token=payload.claim_token,
                reason=payload.reason,
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items/{work_item_id}/cancel",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def cancel_work_item(
        work_item_id: str,
        payload: WorkItemCancelRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.cancel(
                work_item_id,
                actor="codex",
                reason=payload.reason,
                claim_token=payload.claim_token,
            ),
            request,
        )

    @application.post(
        "/api/v1/work-items/{work_item_id}/renew",
        tags=["Codex任务"],
        dependencies=protected_dependencies,
    )
    def renew_work_item(
        work_item_id: str,
        payload: WorkItemRenewRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.control.renew_claim(
                work_item_id,
                actor="codex",
                claim_token=payload.claim_token,
                lease_minutes=payload.lease_minutes,
            ),
            request,
        )

    @application.get(
        "/api/v1/workflow/portfolio",
        tags=["工作流"],
        dependencies=protected_dependencies,
    )
    def portfolio_plan(
        request: Request,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.portfolio_plan(limit), request)

    @application.post(
        "/api/v1/workflow/portfolio/seed-next",
        tags=["工作流"],
        dependencies=protected_dependencies,
    )
    def seed_portfolio_next(
        request: Request,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.seed_portfolio_next(limit), request)

    @application.get(
        "/api/v1/jobs/{opportunity_id}/workflow",
        tags=["工作流"],
        dependencies=protected_dependencies,
    )
    def workflow_plan(opportunity_id: str, request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.workflow_plan(opportunity_id), request)

    @application.post(
        "/api/v1/jobs/{opportunity_id}/workflow/seed-next",
        tags=["工作流"],
        dependencies=protected_dependencies,
    )
    def workflow_seed_next(
        opportunity_id: str,
        request: Request,
    ) -> dict[str, Any]:
        return _success(resolved_gateway.workflow_seed_next(opportunity_id), request)

    # Resume Studio: Codex may create review-required revisions, never approve.

    @application.get(
        "/api/v1/resumes",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def resume_documents(
        request: Request,
        profile_id: str = Query(default="primary", min_length=1, max_length=128),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.resume_documents(profile_id), request)

    @application.post(
        "/api/v1/resumes/master",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def create_resume_master(
        payload: ResumeMasterCreateRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.resume_create_master(payload.profile_id),
            request,
        )

    @application.post(
        "/api/v1/jobs/{opportunity_id}/resume-variants",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def create_resume_variant(
        payload: ResumeVariantCreateRequest,
        request: Request,
        opportunity_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.resume_create_job_variant(
                opportunity_id,
                base_revision_id=payload.base_revision_id,
            ),
            request,
        )

    @application.get(
        "/api/v1/resumes/{resume_id}/revisions",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def resume_revisions(
        request: Request,
        resume_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.resume_revisions(resume_id), request)

    @application.get(
        "/api/v1/resume-revisions/{revision_id}",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def resume_revision(
        request: Request,
        revision_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.resume_revision(revision_id), request)

    @application.post(
        "/api/v1/resumes/{resume_id}/revisions",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def create_codex_resume_revision(
        payload: ResumeRevisionCreateRequest,
        request: Request,
        resume_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.resume_save_codex_revision(
                resume_id=resume_id,
                expected_head_revision_id=payload.expected_head_revision_id,
                content=payload.content,
            ),
            request,
        )

    @application.get(
        "/api/v1/resume-diffs",
        tags=["简历工作室"],
        dependencies=protected_dependencies,
    )
    def resume_diff(
        request: Request,
        from_revision_id: str = Query(min_length=1, max_length=160),
        to_revision_id: str = Query(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.resume_diff(from_revision_id, to_revision_id),
            request,
        )

    # Interview Lab: no endpoint accepts a human candidate answer.  The only
    # candidate-role write is an explicitly labelled AI demonstration answer.

    @application.get(
        "/api/v1/interview-sessions",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def interview_sessions(
        request: Request,
        opportunity_id: str = Query(default="", max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_sessions(opportunity_id),
            request,
        )

    @application.post(
        "/api/v1/jobs/{opportunity_id}/interview-sessions",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def create_codex_interview_session(
        payload: InterviewSessionCreateRequest,
        request: Request,
        opportunity_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_create_codex_session(
                opportunity_id=opportunity_id,
                mode=payload.mode,
                session_purpose=payload.session_purpose,
                round_type=payload.round_type,
                difficulty=payload.difficulty,
                question_count=payload.question_count,
                model=payload.model,
            ),
            request,
        )

    @application.get(
        "/api/v1/interview-sessions/{session_id}",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def interview_session(
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.interview_session(session_id), request)

    @application.get(
        "/api/v1/interview-sessions/{session_id}/context",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def interview_context(
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.interview_context(session_id), request)

    @application.post(
        "/api/v1/interview-sessions/{session_id}/questions",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def create_codex_question_set(
        payload: InterviewQuestionSetCreateRequest,
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_submit_codex_question_set(
                session_id,
                payload.question_set,
            ),
            request,
        )

    @application.post(
        "/api/v1/interview-sessions/{session_id}/ai-demo-answers/{question_id}",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def create_codex_ai_demo_answer(
        payload: InterviewAiAnswerCreateRequest,
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
        question_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_submit_codex_ai_answer(
                session_id=session_id,
                question_id=question_id,
                ai_answer=payload.ai_answer,
            ),
            request,
        )

    @application.post(
        "/api/v1/interview-sessions/{session_id}/evaluations/{answer_turn_id}",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def create_codex_interview_evaluation(
        payload: InterviewEvaluationCreateRequest,
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
        answer_turn_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_submit_codex_evaluation(
                session_id=session_id,
                answer_turn_id=answer_turn_id,
                evaluation=payload.evaluation,
            ),
            request,
        )

    @application.post(
        "/api/v1/interview-sessions/{session_id}/reports",
        tags=["面试实验室"],
        dependencies=protected_dependencies,
    )
    def create_codex_interview_report(
        payload: InterviewReportCreateRequest,
        request: Request,
        session_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.interview_submit_codex_report(
                session_id,
                payload.report,
            ),
            request,
        )

    # Offer Decision Desk: Codex may add source-linked, unreviewed claims.  It
    # cannot review, resolve, confirm, or edit user assumptions/preferences.

    @application.get(
        "/api/v1/offers",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def offer_packages(request: Request) -> dict[str, Any]:
        return _success(resolved_gateway.offer_packages(), request)

    @application.post(
        "/api/v1/jobs/{opportunity_id}/offers",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def create_codex_offer_draft(
        payload: OfferDraftCreateRequest,
        request: Request,
        opportunity_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_create_codex_draft(
                opportunity_id=opportunity_id,
                source_label=payload.source_label,
                source_fingerprint=payload.source_fingerprint,
            ),
            request,
        )

    @application.get(
        "/api/v1/offers/{offer_id}",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def offer_package(
        request: Request,
        offer_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(resolved_gateway.offer_package(offer_id), request)

    @application.post(
        "/api/v1/offers/{offer_id}/versions",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def create_codex_offer_revision(
        payload: OfferDraftCreateRequest,
        request: Request,
        offer_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_create_codex_draft(
                offer_id=offer_id,
                source_label=payload.source_label,
                source_fingerprint=payload.source_fingerprint,
            ),
            request,
        )

    @application.get(
        "/api/v1/offer-versions/{offer_version_id}",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def offer_version(
        request: Request,
        offer_version_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_version(offer_version_id),
            request,
        )

    @application.post(
        "/api/v1/offer-versions/{offer_version_id}/claims",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def create_codex_offer_claim(
        payload: OfferClaimCreateRequest,
        request: Request,
        offer_version_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_add_codex_sourced_claim(
                offer_version_id=offer_version_id,
                term_code=payload.term_code,
                value=payload.value,
                claim_type=payload.claim_type,
                source_type=payload.source_type,
                source_reference=payload.source_reference,
                source_excerpt=payload.source_excerpt,
                confidence=payload.confidence,
            ),
            request,
        )

    @application.get(
        "/api/v1/offer-versions/{offer_version_id}/calculation",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def offer_calculation(
        request: Request,
        offer_version_id: str = ApiPath(min_length=1, max_length=160),
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_calculate(offer_version_id),
            request,
        )

    @application.post(
        "/api/v1/offer-comparisons",
        tags=["Offer决策台"],
        dependencies=protected_dependencies,
    )
    def offer_comparison(
        payload: OfferComparisonRequest,
        request: Request,
    ) -> dict[str, Any]:
        return _success(
            resolved_gateway.offer_compare(
                payload.offer_version_ids,
                profile_id=payload.profile_id,
            ),
            request,
        )

    return application
