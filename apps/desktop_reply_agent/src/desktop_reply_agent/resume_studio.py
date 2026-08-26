from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterable
from uuid import uuid4

from .candidate_evidence import CandidateEvidenceService
from .career_models import opportunity_source_fingerprint
from .job_requirement_ledger import (
    candidate_text_covers_responsibility_theme,
    candidate_text_covers_skill,
    education_requirement_satisfied,
    responsibility_theme_names,
)
from .resume_models import (
    ResumeAuditIssue,
    ResumeAuditReport,
    ResumeBlock,
    ResumeContent,
    ResumeDocument,
    ResumeRevision,
    resume_content_hash,
)


RESUME_APPROVAL_CONFIRMATION = "确认批准该简历版本"
_PROFILE_FACT_FIELDS = frozenset(
    {
        "display_name",
        "education",
        "major",
        "graduation_year",
        "skills",
        "projects",
        "work_experience",
        "certificates",
        "links",
        "career_goal",
        "capability_summary",
    }
)
_LOCAL_CONTACT_FIELDS = (
    "email",
    "phone",
    "current_city",
    "github",
    "portfolio_url",
)

_VARIANT_SECTION_ORDER = {
    "identity": 0,
    "education": 1,
    "summary": 2,
    "skills": 3,
    "project": 4,
    "work": 5,
    "research": 6,
    "certificate": 7,
    "links": 8,
    "other": 9,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _joined(value: object) -> str:
    if isinstance(value, list):
        return "、".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _normalized_text(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


class ResumeStudioRepository:
    """Persistence adapter over the schema-v10 resume tables.

    The career repository remains the owner of database initialization and
    migration.  This adapter deliberately refuses to invent tables silently.
    """

    REQUIRED_TABLES = frozenset({"resume_documents", "resume_revisions"})

    def __init__(self, career_repository: object) -> None:
        path = getattr(career_repository, "path", None)
        if not isinstance(path, Path):
            raise ValueError("简历工作台需要绑定有效的职业数据库")
        self.path = path
        self._require_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _require_schema(self) -> None:
        with self._connect() as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        missing = sorted(self.REQUIRED_TABLES - tables)
        if missing:
            raise RuntimeError(
                "职业数据库尚未升级到简历工作台v10，缺少：" + "、".join(missing)
            )

    @staticmethod
    def _document(row: sqlite3.Row | None) -> ResumeDocument | None:
        return ResumeDocument(**dict(row)) if row is not None else None

    @staticmethod
    def _revision(row: sqlite3.Row | None) -> ResumeRevision | None:
        return ResumeRevision.from_record(dict(row)) if row is not None else None

    def get_document(self, resume_id: str) -> ResumeDocument | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_documents WHERE resume_id = ?",
                (resume_id.strip(),),
            ).fetchone()
        return self._document(row)

    def find_document(self, document_key: str) -> ResumeDocument | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_documents WHERE document_key = ?",
                (document_key.strip(),),
            ).fetchone()
        return self._document(row)

    def list_documents(self, profile_id: str = "primary") -> list[ResumeDocument]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_documents
                WHERE profile_id = ?
                ORDER BY document_kind, updated_at DESC, resume_id
                """,
                (profile_id.strip() or "primary",),
            ).fetchall()
        return [self._document(row) for row in rows if row is not None]

    def get_revision(self, revision_id: str) -> ResumeRevision | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM resume_revisions WHERE revision_id = ?",
                (revision_id.strip(),),
            ).fetchone()
        return self._revision(row)

    def head_revision(self, resume_id: str) -> ResumeRevision | None:
        document = self.get_document(resume_id)
        if document is None or not document.head_revision_id:
            return None
        return self.get_revision(document.head_revision_id)

    def list_revisions(self, resume_id: str) -> list[ResumeRevision]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM resume_revisions
                WHERE resume_id = ?
                ORDER BY version DESC, revision_id
                """,
                (resume_id.strip(),),
            ).fetchall()
        return [self._revision(row) for row in rows if row is not None]

    @staticmethod
    def _insert_revision(connection: sqlite3.Connection, revision: ResumeRevision) -> None:
        record = revision.to_record()
        columns = tuple(record)
        connection.execute(
            f"INSERT INTO resume_revisions({','.join(columns)}) "
            f"VALUES ({','.join('?' for _ in columns)})",
            tuple(record[column] for column in columns),
        )

    def create_document(
        self,
        document: ResumeDocument,
        revision: ResumeRevision,
    ) -> tuple[ResumeDocument, ResumeRevision]:
        document.validate()
        revision.validate()
        if revision.resume_id != document.resume_id or revision.version != 1:
            raise ValueError("首个简历修订必须属于新文档且版本为1")
        now = revision.created_at
        stored_document = replace(
            document,
            head_revision_id=revision.revision_id,
            created_at=now,
            updated_at=now,
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO resume_documents(
                    resume_id, document_key, profile_id, document_kind,
                    opportunity_id, title, head_revision_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    stored_document.resume_id,
                    stored_document.document_key,
                    stored_document.profile_id,
                    stored_document.document_kind,
                    stored_document.opportunity_id,
                    stored_document.title,
                    stored_document.head_revision_id,
                    stored_document.created_at,
                    stored_document.updated_at,
                ),
            )
            self._insert_revision(connection, revision)
        return stored_document, revision

    def append_revision(
        self,
        revision: ResumeRevision,
        *,
        expected_head_revision_id: str,
    ) -> ResumeRevision:
        revision.validate()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT head_revision_id FROM resume_documents WHERE resume_id = ?",
                (revision.resume_id,),
            ).fetchone()
            if row is None:
                raise ValueError("简历文档不存在")
            if str(row["head_revision_id"]) != expected_head_revision_id.strip():
                raise ValueError("简历已被其他操作更新，请刷新后重试")
            latest = connection.execute(
                "SELECT COALESCE(MAX(version), 0) FROM resume_revisions WHERE resume_id = ?",
                (revision.resume_id,),
            ).fetchone()
            expected_version = int(latest[0]) + 1
            if revision.version != expected_version:
                raise ValueError("简历修订版本不连续")
            self._insert_revision(connection, revision)
            updated = connection.execute(
                """
                UPDATE resume_documents
                SET head_revision_id = ?, updated_at = ?
                WHERE resume_id = ? AND head_revision_id = ?
                """,
                (
                    revision.revision_id,
                    revision.updated_at,
                    revision.resume_id,
                    expected_head_revision_id.strip(),
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("简历已被其他操作更新，请刷新后重试")
        return revision


class ResumeStudioService:
    def __init__(self, career_repository: object) -> None:
        self.career_repository = career_repository
        self.repository = ResumeStudioRepository(career_repository)

    def _candidate_fingerprint(self, profile_id: str = "primary") -> str:
        return str(
            self.career_repository.candidate_facts_fingerprint(
                profile_id,
                purpose="resume",
            )
        )

    def _bindings(self, document: ResumeDocument) -> tuple[str, str, str]:
        candidate = self._candidate_fingerprint(document.profile_id)
        if not document.opportunity_id:
            return candidate, "", ""
        opportunity = self.career_repository.get_opportunity(document.opportunity_id)
        if opportunity is None:
            raise ValueError("岗位定制简历关联的岗位不存在")
        return (
            candidate,
            opportunity_source_fingerprint(opportunity),
            self.career_repository.analysis_context_fingerprint(
                document.opportunity_id
            ),
        )

    def _new_revision(
        self,
        document: ResumeDocument,
        content: ResumeContent,
        *,
        parent_revision_id: str,
        version: int,
        status: str,
        created_by: str,
        approved: bool = False,
    ) -> ResumeRevision:
        candidate, source, analysis = self._bindings(document)
        now = _utc_now()
        content_hash = resume_content_hash(content)
        return ResumeRevision(
            revision_id=f"resume_revision_{uuid4().hex}",
            resume_id=document.resume_id,
            parent_revision_id=parent_revision_id,
            version=version,
            content=content,
            content_hash=content_hash,
            candidate_facts_fingerprint=candidate,
            opportunity_source_fingerprint=source,
            analysis_context_fingerprint=analysis,
            status="approved" if approved else status,
            created_by=created_by,
            approved_content_hash=content_hash if approved else "",
            approved_candidate_facts_fingerprint=candidate if approved else "",
            approved_opportunity_source_fingerprint=source if approved else "",
            approved_analysis_context_fingerprint=analysis if approved else "",
            approved_at=now if approved else "",
            created_at=now,
            updated_at=now,
        )

    def _profile_blocks(self, profile_id: str) -> list[ResumeBlock]:
        profile = self.career_repository.load_profile(profile_id)
        blocks: list[ResumeBlock] = []
        if profile.display_name:
            blocks.append(
                ResumeBlock(
                    "profile_identity",
                    "identity",
                    "姓名",
                    profile.display_name,
                    ["profile:display_name"],
                )
            )
        education_parts = [
            ("education", "学历", profile.education),
            ("major", "专业", profile.major),
            ("graduation_year", "毕业时间", profile.graduation_year),
        ]
        present_education = [item for item in education_parts if item[2]]
        if present_education:
            blocks.append(
                ResumeBlock(
                    "profile_education",
                    "education",
                    "教育背景",
                    "｜".join(f"{label}：{value}" for _, label, value in present_education),
                    [f"profile:{name}" for name, _, _ in present_education],
                )
            )
        contact_values: list[tuple[str, str]] = []
        for name in _LOCAL_CONTACT_FIELDS:
            value = _joined(getattr(profile, name, ""))
            if value:
                contact_values.append((name, value))
        if contact_values:
            blocks.append(
                ResumeBlock(
                    "profile_contact",
                    "identity",
                    "联系方式",
                    "｜".join(value for _, value in contact_values),
                    [f"local_contact:{name}" for name, _ in contact_values],
                )
            )
        return blocks

    def _claim_blocks(self, profile_id: str) -> tuple[list[ResumeBlock], set[str]]:
        snapshot = CandidateEvidenceService(
            self.career_repository
        ).confirmed_snapshot(profile_id, purpose="resume")
        blocks: list[ResumeBlock] = []
        evidence_types: set[str] = set()
        kind_map = {
            "education": "education",
            "skill": "skills",
            "project": "project",
            "publication": "research",
            "work": "work",
            "certificate": "certificate",
            "other": "other",
        }
        for claim in snapshot.get("claims", []):
            claim_id = str(claim.get("claimId", "")).strip()
            statement = str(claim.get("statement", "")).strip()
            evidence_type = str(claim.get("evidenceType", "other")).strip()
            if not claim_id or not statement:
                continue
            evidence_types.add(evidence_type)
            blocks.append(
                ResumeBlock(
                    block_id=f"claim_{claim_id}",
                    section_kind=kind_map.get(evidence_type, "other"),
                    title=str(claim.get("title", "")).strip() or "能力事实",
                    text=statement,
                    fact_refs=[f"claim:{claim_id}"],
                )
            )
        return blocks, evidence_types

    def _legacy_profile_blocks(
        self,
        profile_id: str,
        structured_types: set[str],
    ) -> list[ResumeBlock]:
        profile = self.career_repository.load_profile(profile_id)
        mapping = (
            ("skills", "skills", "核心技能", _joined(profile.skills), "skill"),
            ("projects", "project", "项目经历", profile.projects, "project"),
            ("work_experience", "work", "工作/实习经历", profile.work_experience, "work"),
            ("certificates", "certificate", "证书与荣誉", profile.certificates, "certificate"),
            ("links", "links", "作品与链接", profile.links, "links"),
            (
                "capability_summary",
                "summary",
                "能力摘要",
                profile.capability_summary,
                "other",
            ),
        )
        blocks: list[ResumeBlock] = []
        for field_name, kind, title, value, evidence_type in mapping:
            normalized = _joined(value)
            if not normalized or evidence_type in structured_types:
                continue
            blocks.append(
                ResumeBlock(
                    f"profile_{field_name}",
                    kind,
                    title,
                    normalized,
                    [f"profile:{field_name}"],
                )
            )
        return blocks

    def create_master(self, profile_id: str = "primary") -> ResumeRevision:
        normalized_profile = profile_id.strip() or "primary"
        claim_blocks, structured_types = self._claim_blocks(normalized_profile)
        content = ResumeContent(
            blocks=[
                *self._profile_blocks(normalized_profile),
                *claim_blocks,
                *self._legacy_profile_blocks(normalized_profile, structured_types),
            ]
        )
        content.validate()
        key = f"profile:{normalized_profile}:master"
        existing = self.repository.find_document(key)
        if existing is None:
            document = ResumeDocument(
                resume_id=f"resume_{uuid4().hex}",
                document_key=key,
                profile_id=normalized_profile,
                document_kind="master",
                opportunity_id="",
                title="简历事实母版",
            )
            revision = self._new_revision(
                document,
                content,
                parent_revision_id="",
                version=1,
                status="draft",
                created_by="rules",
            )
            return self.repository.create_document(document, revision)[1]
        head = self.repository.head_revision(existing.resume_id)
        if head is None:
            raise RuntimeError("简历事实母版缺少头部修订")
        current_fingerprint = self._candidate_fingerprint(normalized_profile)
        if (
            head.content_hash == resume_content_hash(content)
            and head.candidate_facts_fingerprint == current_fingerprint
        ):
            return head
        revision = self._new_revision(
            existing,
            content,
            parent_revision_id=head.revision_id,
            version=head.version + 1,
            status="draft",
            created_by="rules",
        )
        return self.repository.append_revision(
            revision,
            expected_head_revision_id=head.revision_id,
        )

    def create_variant(
        self,
        opportunity_id: str,
        *,
        base_revision_id: str = "",
    ) -> ResumeRevision:
        opportunity = self.career_repository.get_opportunity(opportunity_id.strip())
        if opportunity is None:
            raise ValueError("岗位不存在，无法生成岗位定制简历")
        base = (
            self.repository.get_revision(base_revision_id)
            if base_revision_id.strip()
            else self.create_master()
        )
        if base is None:
            raise ValueError("简历事实母版版本不存在")
        base_document = self.repository.get_document(base.resume_id)
        if base_document is None or base_document.document_kind != "master":
            raise ValueError("岗位定制简历只能从事实母版创建")
        if base.candidate_facts_fingerprint != self._candidate_fingerprint(
            base_document.profile_id
        ):
            raise ValueError("事实母版已过期，请先刷新事实母版")
        if self.integrity_report(base).blocking:
            raise ValueError("事实母版尚未通过事实完整性检查")
        terms = [
            str(item.canonical_name).strip().casefold()
            for item in self.career_repository.list_job_requirements(
                opportunity.opportunity_id
            )
            if str(item.canonical_name).strip()
        ]
        # Company/JD context is selection metadata only.  It may change which
        # already-confirmed candidate blocks are emphasized, but it never
        # becomes a candidate fact or enters the resume text by itself.
        research = self.career_repository.list_research_evidence_context(
            opportunity.opportunity_id
        )
        selection_context = "\n".join(
            str(value).casefold()
            for value in (
                opportunity.jd_text,
                getattr(opportunity, "role_responsibilities", ""),
                *(
                    " ".join(
                        str(part)
                        for part in (
                            getattr(item, "category", ""),
                            getattr(item, "source_title", ""),
                            getattr(item, "summary", ""),
                        )
                        if str(part).strip()
                    )
                    for item in research
                ),
            )
            if str(value).strip()
        )
        generic_terms = {
            "负责",
            "相关",
            "项目",
            "工作",
            "能力",
            "经验",
            "技术",
            "系统",
            "开发",
            "公司",
        }

        def contextual_score(block: ResumeBlock) -> int:
            direct = sum(
                max(2, len(term))
                for term in terms
                if term and term in block.text.casefold()
            )
            block_terms = re.findall(
                r"[a-z][a-z0-9+.#/-]{1,31}|[\u3400-\u9fff]{2,8}",
                f"{block.title} {block.text}".casefold(),
            )
            contextual = sum(
                min(len(term), 8)
                for term in dict.fromkeys(block_terms)
                if term not in generic_terms and term in selection_context
            )
            return direct * 10 + contextual

        ranked = sorted(
            enumerate(base.content.blocks),
            key=lambda item: (
                _VARIANT_SECTION_ORDER.get(item[1].section_kind, 99),
                -contextual_score(item[1]),
                item[0],
            ),
        )
        content = ResumeContent(
            blocks=[block for _, block in ranked],
            template_id=base.content.template_id,
            target_job_title=opportunity.job_title,
            target_company=opportunity.company_name,
        )
        profile_id = base_document.profile_id
        key = f"profile:{profile_id}:opportunity:{opportunity.opportunity_id}:resume"
        existing = self.repository.find_document(key)
        if existing is None and profile_id == "primary":
            legacy = self.repository.find_document(
                f"opportunity:{opportunity.opportunity_id}:resume"
            )
            if legacy is not None and legacy.profile_id == "primary":
                existing = legacy
        if existing is None:
            document = ResumeDocument(
                resume_id=f"resume_{uuid4().hex}",
                document_key=key,
                profile_id=profile_id,
                document_kind="job_variant",
                opportunity_id=opportunity.opportunity_id,
                title=f"{opportunity.company_name}｜{opportunity.job_title}",
            )
            revision = self._new_revision(
                document,
                content,
                parent_revision_id="",
                version=1,
                status="draft",
                created_by="rules",
            )
            return self.repository.create_document(document, revision)[1]
        if existing.profile_id != profile_id:
            raise ValueError("岗位简历文档与事实母版不属于同一候选人档案")
        head = self.repository.head_revision(existing.resume_id)
        if head is None:
            raise RuntimeError("岗位定制简历缺少头部修订")
        candidate, source, analysis = self._bindings(existing)
        if (
            head.content_hash == resume_content_hash(content)
            and head.candidate_facts_fingerprint == candidate
            and head.opportunity_source_fingerprint == source
            and head.analysis_context_fingerprint == analysis
        ):
            return head
        revision = self._new_revision(
            existing,
            content,
            parent_revision_id=head.revision_id,
            version=head.version + 1,
            status="draft",
            created_by="rules",
        )
        return self.repository.append_revision(
            revision,
            expected_head_revision_id=head.revision_id,
        )

    def _fact_sources(self, profile_id: str) -> dict[str, str]:
        profile = self.career_repository.load_profile(profile_id)
        sources = {
            f"profile:{field_name}": _joined(getattr(profile, field_name, ""))
            for field_name in _PROFILE_FACT_FIELDS
            if _joined(getattr(profile, field_name, ""))
        }
        sources.update(
            {
                f"local_contact:{field_name}": _joined(
                    getattr(profile, field_name, "")
                )
                for field_name in _LOCAL_CONTACT_FIELDS
                if _joined(getattr(profile, field_name, ""))
            }
        )
        snapshot = CandidateEvidenceService(
            self.career_repository
        ).confirmed_snapshot(profile_id, purpose="resume")
        for claim in snapshot.get("claims", []):
            claim_id = str(claim.get("claimId", "")).strip()
            if claim_id:
                sources[f"claim:{claim_id}"] = " ".join(
                    str(value).strip()
                    for value in (
                        claim.get("statement", ""),
                        claim.get("canonicalName", ""),
                        " ".join(claim.get("skills", [])),
                        " ".join(claim.get("metrics", [])),
                    )
                    if str(value).strip()
                )
        return sources

    def integrity_report(self, revision: ResumeRevision) -> ResumeAuditReport:
        document = self.repository.get_document(revision.resume_id)
        if document is None:
            raise ValueError("简历修订关联文档不存在")
        sources = self._fact_sources(document.profile_id)
        issues: list[ResumeAuditIssue] = []
        for block in revision.content.blocks:
            if not block.visible:
                continue
            if not block.fact_refs:
                issues.append(
                    ResumeAuditIssue(
                        "missing_fact_binding",
                        "block",
                        "可见简历内容没有绑定候选人事实",
                        block.block_id,
                    )
                )
            for fact_ref in block.fact_refs:
                if fact_ref.startswith(("job_requirement:", "jd:")):
                    issues.append(
                        ResumeAuditIssue(
                            "jd_as_candidate_fact",
                            "block",
                            "JD要求只能用于覆盖分析，不能冒充候选人能力",
                            block.block_id,
                        )
                    )
                elif fact_ref not in sources:
                    issues.append(
                        ResumeAuditIssue(
                            "unknown_fact_reference",
                            "block",
                            f"事实引用不存在、未确认或未允许用于简历：{fact_ref}",
                            block.block_id,
                        )
                    )
            if block.fact_state == "fact_review_required":
                issues.append(
                    ResumeAuditIssue(
                        "wording_needs_fact_review",
                        "block",
                        "该段文字已改写，需要用户确认没有新增或改变事实",
                        block.block_id,
                    )
                )
        candidate, source, analysis = self._bindings(document)
        if revision.candidate_facts_fingerprint != candidate:
            issues.append(
                ResumeAuditIssue(
                    "candidate_facts_stale",
                    "block",
                    "候选人事实已变化，需要重新生成或刷新简历版本",
                )
            )
        if revision.opportunity_source_fingerprint != source:
            issues.append(
                ResumeAuditIssue(
                    "job_source_stale",
                    "block",
                    "岗位JD或来源信息已变化，需要刷新岗位定制简历",
                )
            )
        if revision.analysis_context_fingerprint != analysis:
            issues.append(
                ResumeAuditIssue(
                    "analysis_context_stale",
                    "block",
                    "岗位分析上下文已变化，需要刷新岗位定制简历",
                )
            )
        score = max(0, 100 - sum(20 if item.severity == "block" else 5 for item in issues))
        return ResumeAuditReport(score=score, issues=issues)

    def save_revision(
        self,
        resume_id: str,
        content: ResumeContent | dict[str, Any],
        *,
        expected_head_revision_id: str,
        created_by: str = "user",
        confirm_fact_preserving: bool = False,
    ) -> ResumeRevision:
        document = self.repository.get_document(resume_id)
        if document is None:
            raise ValueError("简历文档不存在")
        head = self.repository.head_revision(resume_id)
        if head is None or head.revision_id != expected_head_revision_id.strip():
            raise ValueError("简历已被其他操作更新，请刷新后重试")
        if confirm_fact_preserving and created_by != "user":
            raise ValueError("只有用户可以确认改写没有新增或改变事实")
        proposed = content if isinstance(content, ResumeContent) else ResumeContent.from_dict(content)
        old_by_id = {block.block_id: block for block in head.content.blocks}
        normalized_blocks: list[ResumeBlock] = []
        for block in proposed.blocks:
            previous = old_by_id.get(block.block_id)
            fact_material_changed = previous is None or (
                previous.title != block.title
                or previous.text != block.text
                or previous.fact_refs != block.fact_refs
            )
            if fact_material_changed:
                block = replace(
                    block,
                    fact_state=(
                        "presentation_reviewed"
                        if confirm_fact_preserving
                        else "fact_review_required"
                    ),
                )
            elif previous is not None:
                block = replace(
                    block,
                    fact_state=(
                        "presentation_reviewed"
                        if confirm_fact_preserving
                        and previous.fact_state == "fact_review_required"
                        else previous.fact_state
                    ),
                )
            normalized_blocks.append(block)
        normalized = replace(proposed, blocks=normalized_blocks)
        normalized.validate()
        revision = self._new_revision(
            document,
            normalized,
            parent_revision_id=head.revision_id,
            version=head.version + 1,
            status=(
                "fact_review_required"
                if any(block.fact_state == "fact_review_required" for block in normalized.blocks)
                else "draft"
            ),
            created_by=created_by,
        )
        return self.repository.append_revision(
            revision,
            expected_head_revision_id=head.revision_id,
        )

    def approve(
        self,
        revision_id: str,
        *,
        confirmation: str,
    ) -> ResumeRevision:
        if confirmation.strip() != RESUME_APPROVAL_CONFIRMATION:
            raise ValueError(f"批准简历必须明确输入：{RESUME_APPROVAL_CONFIRMATION}")
        source = self.repository.get_revision(revision_id)
        if source is None:
            raise ValueError("简历修订不存在")
        document = self.repository.get_document(source.resume_id)
        head = self.repository.head_revision(source.resume_id)
        if document is None or head is None or head.revision_id != source.revision_id:
            raise ValueError("只能批准当前最新简历版本")
        report = self.integrity_report(source)
        if report.blocking:
            raise ValueError(
                "简历事实完整性检查未通过："
                + "；".join(item.message for item in report.issues if item.severity == "block")
            )
        now = _utc_now()
        approved = replace(
            source,
            revision_id=f"resume_revision_{uuid4().hex}",
            parent_revision_id=source.revision_id,
            version=source.version + 1,
            status="approved",
            created_by="user",
            approved_content_hash=source.content_hash,
            approved_candidate_facts_fingerprint=(
                source.candidate_facts_fingerprint
            ),
            approved_opportunity_source_fingerprint=(
                source.opportunity_source_fingerprint
            ),
            approved_analysis_context_fingerprint=(
                source.analysis_context_fingerprint
            ),
            approved_at=now,
            created_at=now,
            updated_at=now,
        )
        return self.repository.append_revision(
            approved,
            expected_head_revision_id=source.revision_id,
        )

    def validate_formal_export_revision(
        self,
        revision: ResumeRevision,
    ) -> ResumeRevision:
        """Return the canonical approved revision only while all bindings are current."""

        stored = self.repository.get_revision(revision.revision_id)
        if stored is None:
            raise ValueError("待导出的批准简历修订不存在")
        if stored != revision:
            raise ValueError("待导出的简历与本地不可变修订不一致")
        if stored.status != "approved":
            raise ValueError("正式简历导出只能使用已批准修订")
        report = self.integrity_report(stored)
        if report.blocking:
            messages = "；".join(
                item.message for item in report.issues if item.severity == "block"
            )
            raise ValueError(
                "已批准简历与当前候选人事实或岗位信息不再一致，不能正式导出"
                + (f"：{messages}" if messages else "")
            )
        return stored

    def diff(self, from_revision_id: str, to_revision_id: str) -> dict[str, Any]:
        before = self.repository.get_revision(from_revision_id)
        after = self.repository.get_revision(to_revision_id)
        if before is None or after is None:
            raise ValueError("待比较的简历修订不存在")
        if before.resume_id != after.resume_id:
            raise ValueError("只能比较同一简历文档的修订")
        before_by_id = {block.block_id: block for block in before.content.blocks}
        after_by_id = {block.block_id: block for block in after.content.blocks}
        added = [key for key in after_by_id if key not in before_by_id]
        removed = [key for key in before_by_id if key not in after_by_id]
        changed: list[dict[str, Any]] = []
        for block_id in before_by_id.keys() & after_by_id.keys():
            old = before_by_id[block_id]
            new = after_by_id[block_id]
            fields = [
                name
                for name, old_value, new_value in (
                    ("title", old.title, new.title),
                    ("text", old.text, new.text),
                    ("factRefs", old.fact_refs, new.fact_refs),
                    ("factState", old.fact_state, new.fact_state),
                    ("visible", old.visible, new.visible),
                )
                if old_value != new_value
            ]
            if fields:
                changed.append(
                    {
                        "blockId": block_id,
                        "fields": fields,
                        "factBindingChanged": old.fact_refs != new.fact_refs,
                        "wordingChanged": old.text != new.text or old.title != new.title,
                    }
                )
        old_order = [block.block_id for block in before.content.blocks]
        new_order = [block.block_id for block in after.content.blocks]
        return {
            "fromRevisionId": before.revision_id,
            "toRevisionId": after.revision_id,
            "addedBlockIds": added,
            "removedBlockIds": removed,
            "changedBlocks": sorted(changed, key=lambda item: item["blockId"]),
            "orderChanged": [value for value in old_order if value in after_by_id]
            != [value for value in new_order if value in before_by_id],
            "targetChanged": (
                before.content.target_job_title != after.content.target_job_title
                or before.content.target_company != after.content.target_company
            ),
        }

    def ats_audit(self, revision_id: str) -> ResumeAuditReport:
        revision = self.repository.get_revision(revision_id)
        if revision is None:
            raise ValueError("简历修订不存在")
        document = self.repository.get_document(revision.resume_id)
        if document is None:
            raise ValueError("简历修订关联文档不存在")
        integrity = self.integrity_report(revision)
        issues = list(integrity.issues)
        visible = [block for block in revision.content.blocks if block.visible]
        kinds = {block.section_kind for block in visible}
        for kind, label in (
            ("education", "教育背景"),
            ("skills", "技能"),
            ("project", "项目经历"),
        ):
            if kind not in kinds:
                issues.append(
                    ResumeAuditIssue(
                        f"missing_{kind}_section",
                        "warning",
                        f"ATS基础检查：缺少{label}章节",
                    )
                )
        if "identity" not in kinds:
            issues.append(
                ResumeAuditIssue(
                    "missing_identity_section",
                    "warning",
                    "ATS基础检查：缺少姓名或联系方式",
                )
            )
        seen_text: set[str] = set()
        for block in visible:
            normalized = _normalized_text(block.text)
            if normalized in seen_text:
                issues.append(
                    ResumeAuditIssue(
                        "duplicate_block_text",
                        "warning",
                        "ATS基础检查：存在重复内容",
                        block.block_id,
                    )
                )
            seen_text.add(normalized)
            if len(block.text) > 500:
                issues.append(
                    ResumeAuditIssue(
                        "overlong_block",
                        "warning",
                        "ATS基础检查：单个内容块过长，建议拆成短句",
                        block.block_id,
                    )
                )
        supported_and_shown: list[str] = []
        supported_not_shown: list[str] = []
        unsupported_requirements: list[str] = []
        if document.opportunity_id:
            source_text = " ".join(self._fact_sources(document.profile_id).values()).casefold()
            shown_text = " ".join(block.text for block in visible).casefold()
            for requirement in self.career_repository.list_job_requirements(
                document.opportunity_id
            ):
                if requirement.category not in {
                    "responsibility",
                    "skill",
                    "education",
                    "experience",
                    "certificate",
                    "language",
                }:
                    continue
                labels = (
                    responsibility_theme_names(requirement.requirement_text)
                    if requirement.category == "responsibility"
                    else [
                        str(
                            requirement.canonical_name
                            or requirement.requirement_text
                        ).strip()
                    ]
                )
                for label in labels:
                    if not label:
                        continue
                    if requirement.category == "responsibility":
                        source_covers = (
                            candidate_text_covers_responsibility_theme(
                                label,
                                source_text,
                            )
                        )
                        shown_covers = (
                            candidate_text_covers_responsibility_theme(
                                label,
                                shown_text,
                            )
                        )
                    elif requirement.category == "skill":
                        source_covers = candidate_text_covers_skill(
                            label,
                            source_text,
                        )
                        shown_covers = candidate_text_covers_skill(
                            label,
                            shown_text,
                        )
                    elif requirement.category == "education":
                        source_covers = education_requirement_satisfied(
                            source_text,
                            label,
                        )
                        shown_covers = education_requirement_satisfied(
                            shown_text,
                            label,
                        )
                    else:
                        token = label.casefold()
                        source_covers = token in source_text
                        shown_covers = token in shown_text
                    if not source_covers:
                        unsupported_requirements.append(label)
                    elif shown_covers:
                        supported_and_shown.append(label)
                    else:
                        supported_not_shown.append(label)
        unsupported_requirements = list(
            dict.fromkeys(unsupported_requirements)
        )
        for label in unsupported_requirements:
            issues.append(
                ResumeAuditIssue(
                    "unsupported_requirement",
                    "warning",
                    f"岗位要求暂缺候选人事实支持：{label}",
                )
            )
        for label in supported_not_shown:
            issues.append(
                ResumeAuditIssue(
                    "supported_skill_not_shown",
                    "warning",
                    f"候选人已有事实支持，但当前简历未展示：{label}",
                )
            )
        score = max(0, 100 - sum(20 if item.severity == "block" else 5 for item in issues))
        return ResumeAuditReport(
            score=score,
            issues=issues,
            supported_and_shown=list(dict.fromkeys(supported_and_shown)),
            supported_not_shown=list(dict.fromkeys(supported_not_shown)),
            unsupported_requirements=unsupported_requirements,
        )
