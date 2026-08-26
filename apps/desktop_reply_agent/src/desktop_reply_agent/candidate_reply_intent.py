from __future__ import annotations

INTENT_PRIORITY = {
    "protected_information": 1000,
    "interview_scheduling": 900,
    "resume_request": 800,
    "contact_request": 700,
    "compensation": 650,
    "project_question": 620,
    "technical_question": 600,
    "experience_question": 580,
    "location": 500,
    "other": 400,
    "greeting": 300,
    "rejection": 100,
}


def classify_inbound_reply_intent(message: object) -> str:
    text = " ".join(str(message or "").casefold().split())[:4000]
    if any(
        term in text
        for term in (
            "身份证", "身份证号", "护照", "银行卡", "验证码", "密码",
            "婚育", "婚姻", "生育", "怀孕", "民族", "宗教", "病史",
        )
    ):
        return "protected_information"
    if any(term in text for term in ("不合适", "暂不考虑", "岗位已关闭", "感谢关注")):
        return "rejection"
    if any(term in text for term in ("简历", "resume", "cv", "附件")):
        return "resume_request"
    if any(
        term in text
        for term in (
            "面试", "约时间", "时间方便", "会议", "面谈", "约面",
            "方便电话", "什么时候到岗", "入职时间",
        )
    ):
        return "interview_scheduling"
    if any(term in text for term in ("薪资", "薪酬", "期望待遇", "salary")):
        return "compensation"
    if any(
        term in text
        for term in ("办公地点", "工作地点", "地址", "通勤", "坐班", "居家", "远程", "到岗")
    ):
        return "location"
    if any(term in text for term in ("微信", "手机号", "电话", "联系方式", "邮箱")):
        return "contact_request"
    if any(term in text for term in ("项目", "作品", "开源", "github", "黑客松", "论文", "量化系统")):
        return "project_question"
    if any(
        term in text
        for term in (
            "技术", "架构", "怎么实现", "如何实现", "python", "pytorch",
            "llm", "rag", "agent", "tool", "skill", "模型", "算法",
        )
    ):
        return "technical_question"
    if any(term in text for term in ("经验", "经历", "做过", "熟悉", "会不会", "几年")):
        return "experience_question"
    if len(text) <= 40 and any(
        term in text for term in ("你好", "您好", "方便聊", "可以聊", "在吗", "感兴趣吗")
    ):
        return "greeting"
    return "other"


def inbound_reply_priority(intent: object) -> int:
    return INTENT_PRIORITY.get(str(intent or "").strip(), INTENT_PRIORITY["other"])
