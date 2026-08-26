from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
from typing import Any, Callable, Mapping
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .career_store import CAREER_SCHEMA_VERSION, CareerRepository


BUNDLE_FORMAT_VERSION = "1.0"
MAX_EVENT_ROWS = 50
MAX_ARCHIVE_BYTES = 2_000_000


class DiagnosticBundleSecurityError(RuntimeError):
    """Raised when a bundle cannot satisfy the redaction contract."""


@dataclass(frozen=True, slots=True)
class DiagnosticBundleResult:
    archive_path: Path
    archive_sha256: str
    size_bytes: int
    file_count: int
    generated_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "archivePath": str(self.archive_path),
            "archiveSha256": self.archive_sha256,
            "sizeBytes": self.size_bytes,
            "fileCount": self.file_count,
            "generatedAt": self.generated_at,
        }


_Schema = object


_DOCUMENT_SCHEMAS: dict[str, _Schema] = {
    "version.json": {
        "bundleFormatVersion": str,
        "generatedAt": str,
        "runtime": {"name": str, "version": str},
        "components": [{"name": str, "version": str}],
    },
    "security_locks.json": {
        "scope": str,
        "verificationState": str,
        "offlineBundleGeneration": bool,
        "liveExternalWritesEnabled": (bool, type(None)),
        "messageSendEnabled": (bool, type(None)),
        "applicationSubmitEnabled": (bool, type(None)),
        "browserActionsDryRunOnly": (bool, type(None)),
        "checks": [
            {"name": str, "state": str, "sourceSha256": str}
        ],
        "sourceDatabasesIncluded": bool,
        "rawConfigurationIncluded": bool,
        "conversationContentIncluded": bool,
        "candidateProfileIncluded": bool,
        "jobDescriptionContentIncluded": bool,
        "fieldPolicy": str,
        "contentScanPolicy": str,
    },
    "database_health.json": {
        "databases": [
            {
                "name": str,
                "state": str,
                "filePresent": bool,
                "healthy": bool,
                "quickCheckState": str,
                "foreignKeyViolationCount": int,
                "schemaVersion": int,
                "expectedSchemaVersion": int,
                "journalMode": str,
                "sizeBytes": int,
                "tableCounts": [
                    {"table": str, "available": bool, "count": int}
                ],
            }
        ]
    },
    "configuration_structure.json": {
        "filePresent": bool,
        "state": str,
        "activeProfileConfigured": bool,
        "profileCount": int,
        "sections": [
            {"name": str, "present": bool, "valueType": str}
        ],
        "rawValuesIncluded": bool,
    },
    "browser_action_status_counts.json": {
        "databaseState": str,
        "actionGroups": [
            {
                "actionGroup": str,
                "total": int,
                "statusCounts": [{"status": str, "count": int}],
                "modeCounts": [{"mode": str, "count": int}],
                "actionTypeCounts": [{"actionType": str, "count": int}],
            }
        ],
    },
    "recent_events.json": {
        "auditEvents": [
            {
                "source": str,
                "eventType": str,
                "occurredAt": str,
                "linkedWorkItem": bool,
            }
        ],
        "errorEvents": [
            {
                "source": str,
                "eventType": str,
                "status": str,
                "actionType": str,
                "occurredAt": str,
            }
        ],
        "eventPayloadsIncluded": bool,
        "errorMessagesIncluded": bool,
    },
    "manifest.json": {
        "bundleFormatVersion": str,
        "generatedAt": str,
        "fileCount": int,
        "files": [
            {"name": str, "sizeBytes": int, "sha256": str}
        ],
        "manifestSelfHashExcluded": bool,
        "sourceDatabasesIncluded": bool,
    },
}


_SENSITIVE_KEY_NAMES = frozenset(
    {
        "apikey",
        "accesstoken",
        "refreshtoken",
        "token",
        "cookie",
        "cookies",
        "authorization",
        "proxyauthorization",
        "secret",
        "clientsecret",
        "password",
        "credential",
        "messagetext",
        "replytext",
        "drafttext",
        "draftbody",
        "messagebody",
        "chattext",
        "chathistory",
        "conversationtext",
        "jdtext",
        "jobdescription",
        "resume",
        "resumemarkdown",
        "sourceexcerpt",
        "displayname",
        "personalconstraints",
        "projects",
        "workexperience",
        "certificates",
        "education",
        "major",
        "skills",
        "targetroles",
        "preferredcities",
        "careergoal",
    }
)


_CONTENT_PATTERNS = (
    re.compile(r"(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\bsk-[a-z0-9_-]{12,}"),
    re.compile(
        r"(?i)\beyj[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}\b"
    ),
    re.compile(
        r"(?i)[\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|"
        r"authorization|cookie|password|client[_-]?secret)[\"']?\s*[:=]"
    ),
    re.compile(
        r"(?i)[\"'](?:message_text|reply_text|message_draft|resume_markdown|"
        r"jd_text|job_description|source_excerpt|chat_history)[\"']\s*:"
    ),
)


_COMPONENT_NAMES = (
    "diagnostic_bundle",
    "desktop_reply_agent",
    "browser_companion_native_host",
    "browser_companion_extension",
)

_DATABASE_TABLES: dict[str, tuple[str, ...]] = {
    "career": (
        "candidate_profiles",
        "career_settings",
        "companies",
        "job_opportunities",
        "opportunity_assessments",
        "application_events",
        "company_research_evidence",
        "job_requirements",
        "application_drafts",
        "codex_work_items",
        "codex_artifacts",
        "codex_audit_events",
    ),
    "browser": (
        "browser_events",
        "browser_actions",
        "browser_job_actions",
    ),
    "conversation": (
        "conversation_messages",
        "processed_incoming",
        "send_events",
    ),
    "memory": (
        "memory_facts",
        "episodic_memories",
        "conversation_summaries",
        "style_examples",
        "reply_feedback",
    ),
}

_ALLOWED_AUDIT_EVENT_TYPES = frozenset(
    {
        "work_enqueued",
        "work_claimed",
        "work_lease_renewed",
        "work_lease_expired",
        "work_dead_lettered",
        "work_completed",
        "work_failed",
        "work_cancelled",
        "artifact_submitted",
    }
)

_ALLOWED_ACTION_STATUSES = frozenset(
    {
        "pending",
        "dispatch_pending",
        "dispatched",
        "acknowledged",
        "lease_expired_retry",
        "dispatch_attempt_limit_reached",
        "manual_review",
        "preflight_ready",
        "preflight_blocked",
        "blocked_security_violation",
        "live_action_outcome_unknown",
        "completed",
        "failed",
        "other",
    }
)

_ERROR_ACTION_STATUSES = frozenset(
    {
        "dispatch_attempt_limit_reached",
        "manual_review",
        "preflight_blocked",
        "blocked_security_violation",
        "live_action_outcome_unknown",
        "failed",
    }
)

_ALLOWED_JOB_ACTION_TYPES = frozenset(
    {
        "open_job",
        "favorite_job",
        "follow_company",
        "submit_application",
        "contact_hr",
        "message_send",
        "not_applicable",
        "other",
    }
)


def _source_sha256(path: Path) -> tuple[bytes | None, str]:
    try:
        content = path.read_bytes()
    except OSError:
        return None, ""
    return content, sha256(content).hexdigest()


def _method_return_dict(
    source: bytes,
    *,
    class_name: str,
    method_name: str,
) -> ast.Dict | None:
    try:
        tree = ast.parse(source.decode("utf-8"))
    except (UnicodeError, SyntaxError):
        return None
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for child in node.body:
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if child.name != method_name:
                continue
            returns = [item for item in child.body if isinstance(item, ast.Return)]
            if len(returns) == 1 and isinstance(returns[0].value, ast.Dict):
                return returns[0].value
    return None


def _dict_boolean(mapping: ast.Dict | None, *keys: str) -> bool | None:
    current: ast.AST | None = mapping
    for key in keys:
        if not isinstance(current, ast.Dict):
            return None
        matches = [
            value
            for raw_key, value in zip(current.keys, current.values, strict=True)
            if isinstance(raw_key, ast.Constant) and raw_key.value == key
        ]
        if len(matches) != 1:
            return None
        current = matches[0]
    if isinstance(current, ast.Constant) and type(current.value) is bool:
        return current.value
    return None


def _python_contract_boolean(
    path: Path,
    *,
    class_name: str,
    method_name: str,
    keys: tuple[str, ...],
) -> tuple[bool | None, str]:
    source, source_hash = _source_sha256(path)
    if source is None:
        return None, source_hash
    mapping = _method_return_dict(
        source,
        class_name=class_name,
        method_name=method_name,
    )
    return _dict_boolean(mapping, *keys), source_hash


def _raise_is_live_action_disabled(node: ast.Raise) -> bool:
    target = node.exc
    if isinstance(target, ast.Call):
        target = target.func
    return isinstance(target, ast.Name) and target.id == "LiveBrowserActionDisabled"


def _has_dry_run_rejection(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(method):
        if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
            continue
        comparison = node.test
        if (
            not isinstance(comparison.left, ast.Name)
            or comparison.left.id != "mode"
            or len(comparison.ops) != 1
            or not isinstance(comparison.ops[0], ast.NotEq)
            or len(comparison.comparators) != 1
            or not isinstance(comparison.comparators[0], ast.Constant)
            or comparison.comparators[0].value != "dry_run"
        ):
            continue
        if any(
            isinstance(child, ast.Raise) and _raise_is_live_action_disabled(child)
            for statement in node.body
            for child in ast.walk(statement)
        ):
            return True
    return False


def _python_queue_dry_run_only(path: Path) -> tuple[bool | None, str]:
    source, source_hash = _source_sha256(path)
    if source is None:
        return None, source_hash
    try:
        tree = ast.parse(source.decode("utf-8"))
    except (UnicodeError, SyntaxError):
        return None, source_hash
    methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != "BrowserActionStore":
            continue
        methods = {
            child.name: child
            for child in node.body
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
    required = ("enqueue_send_action", "enqueue_job_action")
    if any(name not in methods for name in required):
        return None, source_hash
    return all(_has_dry_run_rejection(methods[name]) for name in required), source_hash


def _javascript_boolean_constant(
    path: Path,
    constant_name: str,
) -> tuple[bool | None, str]:
    source, source_hash = _source_sha256(path)
    if source is None:
        return None, source_hash
    try:
        text = source.decode("utf-8")
    except UnicodeError:
        return None, source_hash
    matches = re.findall(
        rf"\bconst\s+{re.escape(constant_name)}\s*=\s*(true|false)\s*;",
        text,
    )
    if len(matches) != 1:
        return None, source_hash
    return matches[0] == "true", source_hash


def _enabled_aggregate(values: tuple[bool | None, ...]) -> bool | None:
    if any(value is True for value in values):
        return True
    if any(value is None for value in values):
        return None
    return False


def _security_locks(project_root: Path) -> dict[str, object]:
    gateway_path = (
        project_root
        / "apps"
        / "desktop_reply_agent"
        / "src"
        / "desktop_reply_agent"
        / "career_agent_gateway.py"
    )
    codex_control_path = gateway_path.with_name("codex_control.py")
    action_store_path = (
        project_root
        / "apps"
        / "browser_companion_native_host"
        / "src"
        / "browser_companion_native_host"
        / "action_store.py"
    )
    extension_source = (
        project_root / "apps" / "browser_companion_extension" / "src"
    )

    gateway_live, gateway_hash = _python_contract_boolean(
        gateway_path,
        class_name="CareerAgentGateway",
        method_name="status",
        keys=("liveExternalWritesEnabled",),
    )
    gateway_send, _ = _python_contract_boolean(
        gateway_path,
        class_name="CareerAgentGateway",
        method_name="status",
        keys=("capabilities", "sendMessages"),
    )
    gateway_submit, _ = _python_contract_boolean(
        gateway_path,
        class_name="CareerAgentGateway",
        method_name="status",
        keys=("capabilities", "submitApplications"),
    )
    codex_live, codex_hash = _python_contract_boolean(
        codex_control_path,
        class_name="CodexControlService",
        method_name="status",
        keys=("liveExternalWritesEnabled",),
    )
    codex_send, _ = _python_contract_boolean(
        codex_control_path,
        class_name="CodexControlService",
        method_name="status",
        keys=("capabilities", "executeLiveSend"),
    )
    queue_dry_run_only, queue_hash = _python_queue_dry_run_only(action_store_path)
    browser_send, browser_send_hash = _javascript_boolean_constant(
        extension_source / "action_preflight.js",
        "LIVE_SEND_BUILD_ENABLED",
    )
    browser_job, browser_job_hash = _javascript_boolean_constant(
        extension_source / "job_action_preflight.js",
        "LIVE_JOB_ACTION_BUILD_ENABLED",
    )

    live_enabled = _enabled_aggregate(
        (
            gateway_live,
            gateway_send,
            gateway_submit,
            codex_live,
            codex_send,
            browser_send,
            browser_job,
            None if queue_dry_run_only is None else not queue_dry_run_only,
        )
    )
    message_enabled = _enabled_aggregate(
        (gateway_send, codex_send, browser_send)
    )
    application_enabled = _enabled_aggregate((gateway_submit, browser_job))
    if queue_dry_run_only is False or browser_send is True or browser_job is True:
        browser_actions_dry_run_only: bool | None = False
    elif (
        queue_dry_run_only is None
        or browser_send is None
        or browser_job is None
    ):
        browser_actions_dry_run_only = None
    else:
        browser_actions_dry_run_only = True

    aggregate_values = (
        live_enabled,
        message_enabled,
        application_enabled,
        browser_actions_dry_run_only,
    )
    if (
        live_enabled is True
        or message_enabled is True
        or application_enabled is True
        or browser_actions_dry_run_only is False
    ):
        verification_state = "unsafe"
    elif any(value is None for value in aggregate_values):
        verification_state = "unverified"
    else:
        verification_state = "verified_safe"

    def enabled_check(
        name: str,
        value: bool | None,
        source_hash: str,
    ) -> dict[str, str]:
        state = (
            "unverified"
            if value is None
            else "enabled"
            if value
            else "verified_disabled"
        )
        return {"name": name, "state": state, "sourceSha256": source_hash}

    checks = [
        enabled_check("gateway_live_external_writes", gateway_live, gateway_hash),
        enabled_check("gateway_message_send", gateway_send, gateway_hash),
        enabled_check("gateway_application_submit", gateway_submit, gateway_hash),
        enabled_check("codex_live_external_writes", codex_live, codex_hash),
        enabled_check("codex_execute_live_send", codex_send, codex_hash),
        enabled_check("browser_live_send_build", browser_send, browser_send_hash),
        enabled_check("browser_live_job_action_build", browser_job, browser_job_hash),
        {
            "name": "browser_queue_mode_gate",
            "state": (
                "unverified"
                if queue_dry_run_only is None
                else "verified_dry_run_only"
                if queue_dry_run_only
                else "unsafe_mode_gate"
            ),
            "sourceSha256": queue_hash,
        },
    ]
    return {
        "scope": "career_browser_control_plane",
        "verificationState": verification_state,
        "offlineBundleGeneration": True,
        "liveExternalWritesEnabled": live_enabled,
        "messageSendEnabled": message_enabled,
        "applicationSubmitEnabled": application_enabled,
        "browserActionsDryRunOnly": browser_actions_dry_run_only,
        "checks": checks,
        "sourceDatabasesIncluded": False,
        "rawConfigurationIncluded": False,
        "conversationContentIncluded": False,
        "candidateProfileIncluded": False,
        "jobDescriptionContentIncluded": False,
        "fieldPolicy": "deny_by_default",
        "contentScanPolicy": "fail_closed",
    }


def _utc_iso(clock: Callable[[], datetime]) -> str:
    return clock().astimezone(timezone.utc).isoformat()


def _canonical_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _assert_no_sensitive_keys(value: object, *, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if not isinstance(key, str):
                raise DiagnosticBundleSecurityError(
                    f"诊断内容存在非字符串字段：{path}"
                )
            if _canonical_key(key) in _SENSITIVE_KEY_NAMES:
                raise DiagnosticBundleSecurityError(
                    f"诊断内容命中敏感字段：{path}.{key}"
                )
            _assert_no_sensitive_keys(nested, path=f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, nested in enumerate(value):
            _assert_no_sensitive_keys(nested, path=f"{path}[{index}]")


def _assert_schema(value: object, schema: _Schema, *, path: str = "$") -> None:
    if isinstance(schema, dict):
        if not isinstance(value, dict):
            raise DiagnosticBundleSecurityError(f"诊断字段类型无效：{path}")
        expected_keys = set(schema)
        actual_keys = set(value)
        if actual_keys != expected_keys:
            raise DiagnosticBundleSecurityError(
                f"诊断字段不在白名单：{path}"
            )
        for key, nested_schema in schema.items():
            _assert_schema(value[key], nested_schema, path=f"{path}.{key}")
        return
    if isinstance(schema, list):
        if len(schema) != 1 or not isinstance(value, list):
            raise DiagnosticBundleSecurityError(f"诊断列表结构无效：{path}")
        for index, nested in enumerate(value):
            _assert_schema(nested, schema[0], path=f"{path}[{index}]")
        return
    if schema is int:
        valid = type(value) is int
    elif schema is bool:
        valid = type(value) is bool
    else:
        valid = isinstance(value, schema)  # type: ignore[arg-type]
    if not valid:
        raise DiagnosticBundleSecurityError(f"诊断字段类型无效：{path}")


def _scan_content(file_name: str, content: bytes) -> None:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DiagnosticBundleSecurityError(
            f"诊断文件不是 UTF-8：{file_name}"
        ) from exc
    if "\x00" in text:
        raise DiagnosticBundleSecurityError(f"诊断文件含二进制内容：{file_name}")
    for pattern in _CONTENT_PATTERNS:
        if pattern.search(text):
            raise DiagnosticBundleSecurityError(
                f"诊断文件内容扫描失败：{file_name}"
            )


def _json_bytes(file_name: str, value: dict[str, object]) -> bytes:
    schema = _DOCUMENT_SCHEMAS[file_name]
    _assert_schema(value, schema)
    _assert_no_sensitive_keys(value)
    content = (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    _scan_content(file_name, content)
    return content


def _package_version(package_name: str) -> str:
    try:
        return version(package_name)
    except PackageNotFoundError:
        return "source"


def _safe_enum(value: object, allowed: frozenset[str]) -> str:
    normalized = str(value or "").strip().casefold()
    return normalized if normalized in allowed else "other"


def _safe_timestamp(value: object) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 40:
        return ""
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return text


def _open_read_only(database_path: Path) -> sqlite3.Connection:
    uri = f"{database_path.resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=1.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 1000")
    return connection


def _database_size(database_path: Path) -> int:
    candidates = (
        database_path,
        database_path.with_name(f"{database_path.name}-wal"),
        database_path.with_name(f"{database_path.name}-shm"),
    )
    return sum(path.stat().st_size for path in candidates if path.is_file())


def _database_health(
    name: str,
    database_path: Path,
    *,
    expected_schema_version: int,
) -> dict[str, object]:
    tables = _DATABASE_TABLES[name]
    if not database_path.is_file():
        return {
            "name": name,
            "state": "missing",
            "filePresent": False,
            "healthy": False,
            "quickCheckState": "unavailable",
            "foreignKeyViolationCount": 0,
            "schemaVersion": 0,
            "expectedSchemaVersion": expected_schema_version,
            "journalMode": "unknown",
            "sizeBytes": 0,
            "tableCounts": [
                {"table": table, "available": False, "count": 0}
                for table in tables
            ],
        }
    try:
        with _open_read_only(database_path) as connection:
            quick_rows = connection.execute("PRAGMA quick_check(1)").fetchall()
            quick_ok = len(quick_rows) == 1 and str(quick_rows[0][0]) == "ok"
            foreign_key_count = len(
                connection.execute("PRAGMA foreign_key_check").fetchall()
            )
            schema_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            journal_mode_value = str(
                connection.execute("PRAGMA journal_mode").fetchone()[0]
            ).casefold()
            journal_mode = (
                journal_mode_value
                if journal_mode_value in {"wal", "delete", "truncate", "persist", "memory", "off"}
                else "other"
            )
            known_tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            table_counts = []
            for table in tables:
                if table not in known_tables:
                    table_counts.append(
                        {"table": table, "available": False, "count": 0}
                    )
                    continue
                count = int(
                    connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                )
                table_counts.append(
                    {"table": table, "available": True, "count": count}
                )
        healthy = quick_ok and foreign_key_count == 0
        return {
            "name": name,
            "state": "healthy" if healthy else "unhealthy",
            "filePresent": True,
            "healthy": healthy,
            "quickCheckState": "ok" if quick_ok else "failed",
            "foreignKeyViolationCount": foreign_key_count,
            "schemaVersion": schema_version,
            "expectedSchemaVersion": expected_schema_version,
            "journalMode": journal_mode,
            "sizeBytes": _database_size(database_path),
            "tableCounts": table_counts,
        }
    except sqlite3.Error:
        return {
            "name": name,
            "state": "unreadable",
            "filePresent": True,
            "healthy": False,
            "quickCheckState": "unavailable",
            "foreignKeyViolationCount": 0,
            "schemaVersion": 0,
            "expectedSchemaVersion": expected_schema_version,
            "journalMode": "unknown",
            "sizeBytes": _database_size(database_path),
            "tableCounts": [
                {"table": table, "available": False, "count": 0}
                for table in tables
            ],
        }


def _configuration_structure(config_path: Path) -> dict[str, object]:
    section_names = ("ocr", "model", "memory", "profiles")
    if not config_path.is_file():
        payload: object = {}
        state = "missing"
        file_present = False
    else:
        file_present = True
        try:
            payload = json.loads(config_path.read_text(encoding="utf-8"))
            state = "valid_object" if isinstance(payload, dict) else "invalid_root"
        except (OSError, UnicodeError, json.JSONDecodeError):
            payload = {}
            state = "unreadable"
    root = payload if isinstance(payload, dict) else {}
    profiles = root.get("profiles")
    return {
        "filePresent": file_present,
        "state": state,
        "activeProfileConfigured": bool(root.get("active_profile")),
        "profileCount": len(profiles) if isinstance(profiles, dict) else 0,
        "sections": [
            {
                "name": name,
                "present": name in root,
                "valueType": (
                    "object"
                    if isinstance(root.get(name), dict)
                    else "missing"
                    if name not in root
                    else "other"
                ),
            }
            for name in section_names
        ],
        "rawValuesIncluded": False,
    }


def _grouped_counts(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    *,
    allowed: frozenset[str],
) -> list[dict[str, object]]:
    counter: Counter[str] = Counter()
    rows = connection.execute(
        f'SELECT "{column}", COUNT(*) AS count FROM "{table}" GROUP BY "{column}"'
    ).fetchall()
    for row in rows:
        counter[_safe_enum(row[0], allowed)] += int(row[1])
    label = {
        "status": "status",
        "mode": "mode",
        "action_type": "actionType",
    }[column]
    return [
        {label: key, "count": counter[key]}
        for key in sorted(counter)
    ]


def _browser_action_counts(database_path: Path) -> dict[str, object]:
    empty_groups = [
        {
            "actionGroup": group,
            "total": 0,
            "statusCounts": [],
            "modeCounts": [],
            "actionTypeCounts": [],
        }
        for group in ("message", "job")
    ]
    if not database_path.is_file():
        return {"databaseState": "missing", "actionGroups": empty_groups}
    try:
        with _open_read_only(database_path) as connection:
            known_tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            groups: list[dict[str, object]] = []
            for group, table in (
                ("message", "browser_actions"),
                ("job", "browser_job_actions"),
            ):
                if table not in known_tables:
                    groups.append(next(item for item in empty_groups if item["actionGroup"] == group))
                    continue
                total = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                groups.append(
                    {
                        "actionGroup": group,
                        "total": total,
                        "statusCounts": _grouped_counts(
                            connection,
                            table,
                            "status",
                            allowed=_ALLOWED_ACTION_STATUSES,
                        ),
                        "modeCounts": _grouped_counts(
                            connection,
                            table,
                            "mode",
                            allowed=frozenset({"dry_run", "other"}),
                        ),
                        "actionTypeCounts": (
                            _grouped_counts(
                                connection,
                                table,
                                "action_type",
                                allowed=_ALLOWED_JOB_ACTION_TYPES,
                            )
                            if group == "job"
                            else []
                        ),
                    }
                )
        return {"databaseState": "available", "actionGroups": groups}
    except sqlite3.Error:
        return {"databaseState": "unreadable", "actionGroups": empty_groups}


def _recent_audit_events(database_path: Path) -> list[dict[str, object]]:
    if not database_path.is_file():
        return []
    try:
        with _open_read_only(database_path) as connection:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'codex_audit_events'"
            ).fetchone()
            if table is None:
                return []
            rows = connection.execute(
                """
                SELECT event_type, created_at, work_item_id
                FROM codex_audit_events
                ORDER BY created_at DESC, audit_id
                LIMIT ?
                """,
                (MAX_EVENT_ROWS,),
            ).fetchall()
    except sqlite3.Error:
        return []
    return [
        {
            "source": "career_audit",
            "eventType": _safe_enum(row["event_type"], _ALLOWED_AUDIT_EVENT_TYPES),
            "occurredAt": _safe_timestamp(row["created_at"]),
            "linkedWorkItem": bool(str(row["work_item_id"] or "").strip()),
        }
        for row in rows
    ]


def _recent_error_events(
    career_database_path: Path,
    browser_database_path: Path,
    conversation_database_path: Path,
) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    if career_database_path.is_file():
        try:
            with _open_read_only(career_database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT event_type, created_at
                    FROM codex_audit_events
                    WHERE event_type IN (
                        'work_failed', 'work_dead_lettered', 'work_lease_expired'
                    )
                    ORDER BY created_at DESC, audit_id
                    LIMIT ?
                    """,
                    (MAX_EVENT_ROWS,),
                ).fetchall()
            events.extend(
                {
                    "source": "career_audit",
                    "eventType": _safe_enum(
                        row["event_type"], _ALLOWED_AUDIT_EVENT_TYPES
                    ),
                    "status": "failed",
                    "actionType": "not_applicable",
                    "occurredAt": _safe_timestamp(row["created_at"]),
                }
                for row in rows
            )
        except sqlite3.Error:
            pass
    if browser_database_path.is_file():
        try:
            with _open_read_only(browser_database_path) as connection:
                for source, table, action_type_expression in (
                    ("browser_message_action", "browser_actions", "'message_send'"),
                    ("browser_job_action", "browser_job_actions", "action_type"),
                ):
                    exists = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                        (table,),
                    ).fetchone()
                    if exists is None:
                        continue
                    rows = connection.execute(
                        f"""
                        SELECT status, {action_type_expression} AS action_type, updated_at
                        FROM "{table}"
                        ORDER BY updated_at DESC
                        LIMIT ?
                        """,
                        (MAX_EVENT_ROWS,),
                    ).fetchall()
                    for row in rows:
                        status = _safe_enum(row["status"], _ALLOWED_ACTION_STATUSES)
                        if status not in _ERROR_ACTION_STATUSES:
                            continue
                        events.append(
                            {
                                "source": source,
                                "eventType": "action_error",
                                "status": status,
                                "actionType": _safe_enum(
                                    row["action_type"], _ALLOWED_JOB_ACTION_TYPES
                                ),
                                "occurredAt": _safe_timestamp(row["updated_at"]),
                            }
                        )
        except sqlite3.Error:
            pass
    if conversation_database_path.is_file():
        try:
            with _open_read_only(conversation_database_path) as connection:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'send_events'"
                ).fetchone()
                rows = (
                    connection.execute(
                        """
                        SELECT sent_at FROM send_events
                        WHERE success = 0
                        ORDER BY sent_at DESC, event_id
                        LIMIT ?
                        """,
                        (MAX_EVENT_ROWS,),
                    ).fetchall()
                    if exists is not None
                    else []
                )
            events.extend(
                {
                    "source": "conversation_send",
                    "eventType": "send_failed",
                    "status": "failed",
                    "actionType": "message_send",
                    "occurredAt": _safe_timestamp(row["sent_at"]),
                }
                for row in rows
            )
        except sqlite3.Error:
            pass
    events.sort(key=lambda item: str(item["occurredAt"]), reverse=True)
    return events[:MAX_EVENT_ROWS]


def _zip_info(file_name: str) -> ZipInfo:
    info = ZipInfo(file_name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    return info


class DiagnosticBundleService:
    """Create a local, deny-by-default support archive without raw user data."""

    def __init__(
        self,
        repository: CareerRepository | Path,
        *,
        project_root: Path,
        browser_database_path: Path,
        config_path: Path,
        conversation_database_path: Path | None = None,
        memory_database_path: Path | None = None,
        component_versions: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.career_database_path = (
            repository.path if isinstance(repository, CareerRepository) else Path(repository)
        )
        self.project_root = project_root.resolve()
        self.browser_database_path = browser_database_path
        self.config_path = config_path
        self.conversation_database_path = (
            conversation_database_path
            or self.career_database_path.with_name("conversation_history.sqlite3")
        )
        self.memory_database_path = (
            memory_database_path
            or self.conversation_database_path.with_name(
                f"{self.conversation_database_path.stem}_memory"
                f"{self.conversation_database_path.suffix}"
            )
        )
        overrides = dict(component_versions or {})
        unknown_components = set(overrides) - set(_COMPONENT_NAMES)
        if unknown_components:
            raise ValueError("诊断组件版本名称不在白名单")
        self.component_versions = {
            "diagnostic_bundle": BUNDLE_FORMAT_VERSION,
            "desktop_reply_agent": _package_version("desktop-reply-agent"),
            "browser_companion_native_host": _package_version(
                "browser-companion-native-host"
            ),
            "browser_companion_extension": self._extension_version(),
            **overrides,
        }
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _extension_version(self) -> str:
        manifest_path = (
            self.project_root
            / "apps"
            / "browser_companion_extension"
            / "manifest.json"
        )
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            value = str(payload.get("version", "source")).strip()
        except (OSError, UnicodeError, json.JSONDecodeError):
            return "source"
        return value or "source"

    def _output_path(self, bundle_name: str, generated_at: str) -> Path:
        output_root = self.project_root / "outputs"
        diagnostics_root = output_root / "diagnostics"
        resolved_output_root = output_root.resolve()
        if not resolved_output_root.is_relative_to(self.project_root):
            raise ValueError("项目 outputs 目录不能指向项目外部")
        if bundle_name:
            normalized_name = bundle_name.strip()
        else:
            stamp = datetime.fromisoformat(generated_at).strftime("%Y%m%dT%H%M%SZ")
            normalized_name = f"diagnostic_bundle_{stamp}.zip"
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,79}\.zip", normalized_name):
            raise ValueError("诊断包名称必须是安全的小写 ZIP 文件名")
        if Path(normalized_name).name != normalized_name:
            raise ValueError("诊断包不能写入子目录或项目外路径")
        diagnostics_root.mkdir(parents=True, exist_ok=True)
        resolved_diagnostics_root = diagnostics_root.resolve()
        if not resolved_diagnostics_root.is_relative_to(resolved_output_root):
            raise ValueError("诊断目录不能指向项目 outputs 之外")
        target = (resolved_diagnostics_root / normalized_name).resolve()
        if target.parent != resolved_diagnostics_root:
            raise ValueError("诊断包路径越界")
        return target

    def _documents(self, generated_at: str) -> dict[str, dict[str, object]]:
        database_paths = (
            ("career", self.career_database_path, CAREER_SCHEMA_VERSION),
            ("browser", self.browser_database_path, 0),
            ("conversation", self.conversation_database_path, 0),
            ("memory", self.memory_database_path, 0),
        )
        return {
            "version.json": {
                "bundleFormatVersion": BUNDLE_FORMAT_VERSION,
                "generatedAt": generated_at,
                "runtime": {"name": "python", "version": platform.python_version()},
                "components": [
                    {"name": name, "version": self.component_versions[name]}
                    for name in _COMPONENT_NAMES
                ],
            },
            "security_locks.json": _security_locks(self.project_root),
            "database_health.json": {
                "databases": [
                    _database_health(
                        name,
                        path,
                        expected_schema_version=expected_version,
                    )
                    for name, path, expected_version in database_paths
                ]
            },
            "configuration_structure.json": _configuration_structure(
                self.config_path
            ),
            "browser_action_status_counts.json": _browser_action_counts(
                self.browser_database_path
            ),
            "recent_events.json": {
                "auditEvents": _recent_audit_events(self.career_database_path),
                "errorEvents": _recent_error_events(
                    self.career_database_path,
                    self.browser_database_path,
                    self.conversation_database_path,
                ),
                "eventPayloadsIncluded": False,
                "errorMessagesIncluded": False,
            },
        }

    @staticmethod
    def _manifest(
        documents: Mapping[str, bytes], generated_at: str
    ) -> dict[str, object]:
        rows = [
            {
                "name": name,
                "sizeBytes": len(content),
                "sha256": sha256(content).hexdigest(),
            }
            for name, content in sorted(documents.items())
        ]
        return {
            "bundleFormatVersion": BUNDLE_FORMAT_VERSION,
            "generatedAt": generated_at,
            "fileCount": len(rows),
            "files": rows,
            "manifestSelfHashExcluded": True,
            "sourceDatabasesIncluded": False,
        }

    @staticmethod
    def _build_archive(documents: Mapping[str, bytes]) -> bytes:
        archive_buffer = BytesIO()
        with ZipFile(archive_buffer, mode="w") as archive:
            for name, content in sorted(documents.items()):
                archive.writestr(_zip_info(name), content)
        archive_bytes = archive_buffer.getvalue()
        if len(archive_bytes) > MAX_ARCHIVE_BYTES:
            raise DiagnosticBundleSecurityError("诊断包超过安全大小上限")
        return archive_bytes

    @staticmethod
    def _inspect_archive(archive_bytes: bytes) -> None:
        expected_names = set(_DOCUMENT_SCHEMAS)
        try:
            with ZipFile(BytesIO(archive_bytes), mode="r") as archive:
                archive_items = archive.infolist()
                actual_names = {item.filename for item in archive_items}
                if (
                    actual_names != expected_names
                    or len(archive_items) != len(expected_names)
                ):
                    raise DiagnosticBundleSecurityError("诊断包文件清单异常")
                contents: dict[str, bytes] = {}
                payloads: dict[str, dict[str, object]] = {}
                for item in archive_items:
                    if item.is_dir() or Path(item.filename).name != item.filename:
                        raise DiagnosticBundleSecurityError("诊断包含越界文件名")
                    content = archive.read(item.filename)
                    payload = json.loads(content.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise DiagnosticBundleSecurityError("诊断文件根节点无效")
                    _assert_schema(payload, _DOCUMENT_SCHEMAS[item.filename])
                    _assert_no_sensitive_keys(payload)
                    _scan_content(item.filename, content)
                    contents[item.filename] = content
                    payloads[item.filename] = payload
                manifest = payloads["manifest.json"]
                manifest_rows = manifest["files"]
                if not isinstance(manifest_rows, list):
                    raise DiagnosticBundleSecurityError("诊断包 manifest 无效")
                expected_content_names = expected_names - {"manifest.json"}
                if (
                    manifest["fileCount"] != len(expected_content_names)
                    or {str(row["name"]) for row in manifest_rows}
                    != expected_content_names
                    or len(manifest_rows) != len(expected_content_names)
                ):
                    raise DiagnosticBundleSecurityError("诊断包 manifest 清单不匹配")
                for row in manifest_rows:
                    name = str(row["name"])
                    content = contents[name]
                    if (
                        row["sizeBytes"] != len(content)
                        or row["sha256"] != sha256(content).hexdigest()
                    ):
                        raise DiagnosticBundleSecurityError(
                            "诊断包 manifest 哈希不匹配"
                        )
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise DiagnosticBundleSecurityError("诊断包复检失败") from exc

    def create(self, bundle_name: str = "") -> DiagnosticBundleResult:
        generated_at = _utc_iso(self.clock)
        target = self._output_path(bundle_name, generated_at)
        if target.exists():
            raise FileExistsError(f"诊断包已存在：{target.name}")
        document_values = self._documents(generated_at)
        documents = {
            name: _json_bytes(name, value)
            for name, value in document_values.items()
        }
        documents["manifest.json"] = _json_bytes(
            "manifest.json",
            self._manifest(documents, generated_at),
        )
        archive_bytes = self._build_archive(documents)
        self._inspect_archive(archive_bytes)

        temporary_path = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            with temporary_path.open("xb") as handle:
                handle.write(archive_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary_path, target)
            except FileExistsError as exc:
                raise FileExistsError(f"诊断包已存在：{target.name}") from exc
        finally:
            temporary_path.unlink(missing_ok=True)
        try:
            persisted_bytes = target.read_bytes()
        except OSError as exc:
            target.unlink(missing_ok=True)
            raise DiagnosticBundleSecurityError("诊断包落盘复检失败") from exc
        if persisted_bytes != archive_bytes:
            target.unlink(missing_ok=True)
            raise DiagnosticBundleSecurityError("诊断包落盘复检失败")
        return DiagnosticBundleResult(
            archive_path=target,
            archive_sha256=sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            file_count=len(documents),
            generated_at=generated_at,
        )
