from __future__ import annotations

from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.career_tab import CareerTab


class FakeVariable:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: object) -> None:
        self.value = str(value)


class FakeText:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self, _start: str, _end: str) -> str:
        return self.value

    def delete(self, _start: str, _end: str) -> None:
        self.value = ""

    def insert(self, _start: str, value: object) -> None:
        self.value = str(value)


def _tab_without_tk() -> CareerTab:
    tab = CareerTab.__new__(CareerTab)
    for name in (
        "profile_name_variable",
        "email_variable",
        "phone_variable",
        "current_city_variable",
        "github_variable",
        "portfolio_url_variable",
        "education_variable",
        "major_variable",
        "graduation_variable",
        "target_roles_variable",
        "cities_variable",
        "industries_variable",
        "work_scenarios_variable",
        "excluded_industries_variable",
        "company_stages_variable",
        "employment_types_variable",
        "work_modes_variable",
        "work_schedules_variable",
        "skills_variable",
    ):
        setattr(tab, name, FakeVariable())
    tab.salary_min_variable = FakeVariable("0")
    tab.salary_max_variable = FakeVariable("0")
    tab.salary_target_min_variable = FakeVariable("0")
    tab.salary_target_max_variable = FakeVariable("0")
    for name in (
        "projects_text",
        "work_text",
        "certificates_text",
        "links_text",
        "career_goal_text",
        "constraints_text",
        "capability_text",
    ):
        setattr(tab, name, FakeText())
    tab._load_scoring_settings = lambda: None  # type: ignore[method-assign]
    return tab


def test_profile_form_keeps_certificates_and_links_independent() -> None:
    tab = _tab_without_tk()
    tab.certificates_text.value = "大学英语六级；自动化竞赛一等奖"
    tab.links_text.value = "https://github.com/example\nhttps://portfolio.example.com"

    profile = tab._profile_from_form()

    assert profile.certificates == "大学英语六级；自动化竞赛一等奖"
    assert profile.links == "https://github.com/example\nhttps://portfolio.example.com"
    assert profile.certificates != profile.links


def test_profile_form_round_trips_private_resume_contact_fields() -> None:
    tab = _tab_without_tk()
    tab.email_variable.value = "candidate@example.com"
    tab.phone_variable.value = "+86 138-0013-8000"
    tab.current_city_variable.value = "北京"
    tab.github_variable.value = "https://github.com/candidate"
    tab.portfolio_url_variable.value = "https://candidate.example.com"

    profile = tab._profile_from_form()
    tab.profile = profile
    tab._load_profile()

    assert tab.email_variable.value == "candidate@example.com"
    assert tab.phone_variable.value == "+86 138-0013-8000"
    assert tab.current_city_variable.value == "北京"
    assert tab.github_variable.value == "https://github.com/candidate"
    assert tab.portfolio_url_variable.value == "https://candidate.example.com"


def test_profile_form_round_trips_salary_layers_and_work_scenarios() -> None:
    tab = _tab_without_tk()
    tab.salary_min_variable.value = "10"
    tab.salary_max_variable.value = "30"
    tab.salary_target_min_variable.value = "15"
    tab.salary_target_max_variable.value = "25"
    tab.work_scenarios_variable.value = (
        "传统行业AI智能体落地，企业数字化转型"
    )

    profile = tab._profile_from_form()
    tab.profile = profile
    tab._load_profile()

    assert profile.salary_min_k == 10
    assert profile.salary_max_k == 30
    assert profile.salary_target_min_k == 15
    assert profile.salary_target_max_k == 25
    assert profile.preferred_work_scenarios == [
        "传统行业AI智能体落地",
        "企业数字化转型",
    ]
    assert tab.salary_target_min_variable.value == "15"
    assert "传统行业AI智能体落地" in tab.work_scenarios_variable.value


def test_profile_loader_preserves_legacy_single_and_duplicated_values() -> None:
    tab = _tab_without_tk()
    tab.profile = CandidateProfile(
        certificates="旧版共用输入内容",
        links="旧版共用输入内容",
    )

    tab._load_profile()

    assert tab.certificates_text.value == "旧版共用输入内容"
    assert tab.links_text.value == "旧版共用输入内容"

    tab.profile = CandidateProfile(
        certificates="只有证书字段的旧档案",
        links="",
    )
    tab._load_profile()

    assert tab.certificates_text.value == "只有证书字段的旧档案"
    assert tab.links_text.value == ""


def test_ai_profile_summary_stays_unsaved_until_manual_confirmation(monkeypatch) -> None:
    tab = CareerTab.__new__(CareerTab)
    tab.capability_text = FakeText("原有能力摘要")
    tab.status_variable = FakeVariable()
    save_calls: list[bool] = []
    tab._save_profile = lambda show_confirmation=True: save_calls.append(  # type: ignore[method-assign]
        show_confirmation
    )
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "desktop_reply_agent.career_tab.messagebox.showinfo",
        lambda title, message: shown.append((title, message)),
    )

    tab._apply_profile_summary(
        {
            "capability_summary": "AI整理后的能力摘要",
            "career_directions": ["智能制造"],
            "missing_information": ["项目量化结果"],
        }
    )

    assert save_calls == []
    assert "AI整理后的能力摘要" in tab.capability_text.value
    assert "建议方向：智能制造" in tab.capability_text.value
    assert "待补充：项目量化结果" in tab.capability_text.value
    assert "尚未保存" in tab.status_variable.value
    assert "手动" in tab.status_variable.value
    assert shown and "尚未保存" in shown[0][1]
