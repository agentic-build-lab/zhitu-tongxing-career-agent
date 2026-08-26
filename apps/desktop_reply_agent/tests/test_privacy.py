from desktop_reply_agent.privacy import redact_sensitive_text


def test_redacts_credentials_and_identity_before_model_call() -> None:
    original = (
        "验证码: 839201，手机号 13812345678，身份证 11010519491231002X，"
        "API_KEY=sk-testfixture0"
    )

    redacted = redact_sensitive_text(original)

    assert "839201" not in redacted
    assert "13812345678" not in redacted
    assert "11010519491231002X" not in redacted
    assert "sk-testfixture0" not in redacted
    assert "已隐藏" in redacted


def test_keeps_normal_recruitment_context() -> None:
    text = "明天下午三点方便聊一下算法工程师岗位吗？"

    assert redact_sensitive_text(text) == text
