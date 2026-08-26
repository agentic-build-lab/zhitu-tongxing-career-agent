from desktop_reply_agent.career_ai import CareerAiService
from desktop_reply_agent.career_models import CandidateProfile


def test_career_model_profile_projection_excludes_local_contact_fields() -> None:
    profile = CandidateProfile(
        display_name="测试候选人",
        email="private@example.com",
        phone="13800000000",
        current_city="北京",
        github="https://github.com/private-user",
        portfolio_url="https://example.com/private",
        skills=["Python"],
    )

    payload = CareerAiService.safe_profile_payload(profile)

    assert payload["display_name"] == "测试候选人"
    assert payload["skills"] == ["Python"]
    for field_name in ("email", "phone", "current_city", "github", "portfolio_url"):
        assert field_name not in payload
