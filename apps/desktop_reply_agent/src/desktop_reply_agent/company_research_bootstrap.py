from __future__ import annotations

from hashlib import sha256

from .company_research_v2_models import (
    BindingStatus,
    CompanyEntity,
    EntityVerificationStatus,
    OpportunityEntityBinding,
)


class CompanyResearchBootstrapService:
    """Create an isolated, pending company shell for one opportunity.

    A job-board company label is not a verified legal entity. The bootstrap
    therefore deliberately creates one entity per opportunity and never uses
    it for cross-job evidence sharing. Later identity verification can replace
    this pending binding with a stable company entity.
    """

    def __init__(self, career_repository) -> None:
        self.career_repository = career_repository
        self.research_repository = career_repository.company_research_v2()

    @staticmethod
    def _entity_id(opportunity_id: str, company_name: str) -> str:
        material = f"{opportunity_id.strip()}|{company_name.strip()}"
        digest = sha256(material.encode("utf-8")).hexdigest()[:24]
        return f"pending_company_{digest}"

    def ensure_for_opportunity(self, opportunity_id: str) -> OpportunityEntityBinding:
        normalized_id = opportunity_id.strip()
        if not normalized_id:
            raise ValueError("opportunity_id is required")
        current_binding = self.research_repository.get_opportunity_binding(
            normalized_id
        )
        if current_binding is not None:
            return current_binding
        opportunity = self.career_repository.get_opportunity(normalized_id)
        if opportunity is None:
            raise ValueError("opportunity does not exist")
        company_name = " ".join(opportunity.company_name.split())
        if not company_name:
            raise ValueError("opportunity company name is required")
        entity_id = self._entity_id(normalized_id, company_name)
        entity = self.research_repository.get_entity(entity_id)
        if entity is None:
            entity = self.research_repository.save_entity(
                CompanyEntity(
                    entity_id=entity_id,
                    legal_name=company_name,
                    aliases=[company_name],
                    identity_confidence=35,
                    verification_status=EntityVerificationStatus.PENDING.value,
                    verification_note=(
                        "名称来自当前招聘页面，仅作为本岗位的隔离研究入口；"
                        "尚未核验法定主体，不与其他岗位共享证据。"
                    ),
                    actor="system",
                    source="opportunity_company_label",
                ),
                expected_version=0,
            )
        current_binding = self.research_repository.get_opportunity_binding(
            normalized_id
        )
        if current_binding is not None:
            return current_binding
        return self.research_repository.bind_opportunity(
            OpportunityEntityBinding(
                opportunity_id=normalized_id,
                entity_id=entity.entity_id,
                entity_version=entity.version,
                binding_status=BindingStatus.PENDING.value,
                confidence=35,
                actor="system",
                source="opportunity_company_label",
            ),
            expected_version=0,
        )
