from __future__ import annotations

import json
from zipfile import ZipFile

from desktop_reply_agent.career_models import CandidateProfile
from desktop_reply_agent.profile_document_import import build_profile_document_draft


def test_text_resume_builds_unsaved_profile_draft(tmp_path) -> None:
    path = tmp_path / "resume.txt"
    path.write_text(
        """姓名：演示用户
学历：硕士
专业：自动化
目标岗位：AI工程师，控制算法工程师
目标城市：北京，上海
技能：Python、PyTorch
项目经历
机器人视觉控制项目，使用Python和PyTorch完成模型训练。
工作经历
某实验室算法实习。
""",
        encoding="utf-8",
    )

    draft = build_profile_document_draft(path)

    assert draft.profile.education == "硕士"
    assert draft.profile.major == "自动化"
    assert draft.profile.target_roles == ["AI工程师", "控制算法工程师"]
    assert "Python" in draft.profile.skills
    assert "机器人视觉控制" in draft.profile.projects


def test_json_profile_preserves_confirmed_base_fields(tmp_path) -> None:
    path = tmp_path / "profile.json"
    path.write_text(
        json.dumps(
            {
                "education": "本科",
                "major": "计算机",
                "skills": ["Python", "SQL"],
                "projects": "项目草稿",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    base = CandidateProfile(education="硕士", major="自动化")

    draft = build_profile_document_draft(path, base)

    assert draft.profile.education == "硕士"
    assert draft.profile.major == "自动化"
    assert draft.profile.skills == ["Python", "SQL"]
    assert draft.to_dict()["saved"] is False


def test_json_import_preserves_non_full_time_and_all_confirmed_preferences(
    tmp_path,
) -> None:
    path = tmp_path / "profile_preferences.json"
    path.write_text(
        json.dumps(
            {
                "preferred_industries": ["互联网"],
                "excluded_industries": ["外包"],
                "preferred_company_stages": ["上市公司"],
                "preferred_employment_types": ["全职"],
                "preferred_work_modes": ["坐班"],
                "acceptable_work_schedules": ["996"],
                "salary_min_k": 10,
                "salary_max_k": 20,
                "personal_constraints": "可长期出差",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    base = CandidateProfile(
        preferred_industries=["机器人"],
        excluded_industries=["高风险金融"],
        preferred_company_stages=["成长期"],
        preferred_employment_types=["实习"],
        preferred_work_modes=["远程"],
        acceptable_work_schedules=["双休"],
        salary_min_k=15,
        salary_max_k=25,
        personal_constraints="不能长期出差",
    )

    draft = build_profile_document_draft(path, base)

    assert draft.profile.preferred_industries == ["机器人"]
    assert draft.profile.excluded_industries == ["高风险金融"]
    assert draft.profile.preferred_company_stages == ["成长期"]
    assert draft.profile.preferred_employment_types == ["实习"]
    assert draft.profile.preferred_work_modes == ["远程"]
    assert draft.profile.acceptable_work_schedules == ["双休"]
    assert draft.profile.salary_min_k == 15
    assert draft.profile.salary_max_k == 25
    assert draft.profile.personal_constraints == "不能长期出差"
    assert draft.to_dict()["saved"] is False


def test_explicit_preference_update_replaces_only_whitelisted_preferences(
    tmp_path,
) -> None:
    path = tmp_path / "preference_update.json"
    path.write_text(
        json.dumps(
            {
                "candidate_preference_update": True,
                "target_roles": ["AI应用工程师", "AI解决方案工程师"],
                "preferred_industries": ["餐饮", "制造业"],
                "preferred_work_scenarios": ["传统行业AI智能体落地"],
                "salary_min_k": 10,
                "salary_max_k": 30,
                "salary_target_min_k": 15,
                "salary_target_max_k": 25,
                "career_goal": "帮助传统企业完成AI智能体化。",
                "education": "博士",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    base = CandidateProfile(
        education="本科",
        target_roles=["量化研究工程师"],
        preferred_industries=["量化科技"],
        salary_min_k=5,
        salary_max_k=8,
        skills=["Python"],
        projects="已确认项目事实",
    )

    draft = build_profile_document_draft(path, base)

    assert draft.profile.education == "本科"
    assert draft.profile.skills == ["Python"]
    assert draft.profile.projects == "已确认项目事实"
    assert draft.profile.target_roles == ["AI应用工程师", "AI解决方案工程师"]
    assert draft.profile.preferred_industries == ["餐饮", "制造业"]
    assert draft.profile.salary_min_k == 10
    assert draft.profile.salary_target_min_k == 15
    assert any("手动保存" in warning for warning in draft.warnings)


def test_text_import_uses_detected_preferences_only_when_base_is_empty(tmp_path) -> None:
    path = tmp_path / "profile_preferences.txt"
    path.write_text(
        """求职类型：兼职
目标行业：工业机器人
排除行业：保险
公司阶段：成长期
工作模式：混合办公
可接受作息：双休
最低期望薪资：12K/月
最高期望薪资：18K/月
核心目标薪资下限：14K/月
核心目标薪资上限：17K/月
优先工作场景：传统行业AI智能体落地，企业数字化转型
个人限制：每月出差不超过一周
""",
        encoding="utf-8",
    )

    draft = build_profile_document_draft(path)

    assert draft.profile.preferred_employment_types == ["兼职"]
    assert draft.profile.preferred_industries == ["工业机器人"]
    assert draft.profile.excluded_industries == ["保险"]
    assert draft.profile.preferred_company_stages == ["成长期"]
    assert draft.profile.preferred_work_modes == ["混合办公"]
    assert draft.profile.acceptable_work_schedules == ["双休"]
    assert draft.profile.salary_min_k == 12
    assert draft.profile.salary_max_k == 18
    assert draft.profile.salary_target_min_k == 14
    assert draft.profile.salary_target_max_k == 17
    assert draft.profile.preferred_work_scenarios == [
        "传统行业AI智能体落地",
        "企业数字化转型",
    ]
    assert draft.profile.personal_constraints == "每月出差不超过一周"
    assert draft.to_dict()["saved"] is False


def test_docx_uses_local_standard_library_extraction(tmp_path) -> None:
    path = tmp_path / "resume.docx"
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>学历：本科</w:t></w:r></w:p>
    <w:p><w:r><w:t>专业：自动化</w:t></w:r></w:p>
    <w:p><w:r><w:t>技能：Python、MATLAB</w:t></w:r></w:p>
  </w:body>
</w:document>"""
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)

    draft = build_profile_document_draft(path)

    assert draft.profile.education == "本科"
    assert draft.profile.major == "自动化"
    assert "MATLAB" in draft.profile.skills
