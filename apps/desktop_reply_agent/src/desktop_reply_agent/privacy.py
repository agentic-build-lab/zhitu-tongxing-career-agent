from __future__ import annotations

import re


SENSITIVE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])"
            r"(?P<keyquote>[\"']?)"
            r"(?P<label>api[_ -]?key|secret|access[_ -]?token|password|密码|口令|验证码)"
            r"(?P=keyquote)(?:\s*[:：=]\s*|\s+)"
            r"(?P<valuequote>[\"']?)[A-Za-z0-9_\-./+=]{4,}(?P=valuequote)"
        ),
        r"\g<label>：[敏感值已隐藏]",
    ),
    (
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])"
            r"(?P<namekeyquote>[\"']?)"
            r"(?P<namelabel>候选人姓名|真实姓名|姓名|candidate[_ -]?name|"
            r"full[_ -]?name|display[_ -]?name)"
            r"(?P=namekeyquote)\s*[:：=]\s*"
            r"(?P<namevaluequote>[\"']?)"
            r"(?:[\u4e00-\u9fff·]{2,20}|[A-Z][A-Za-z .'-]{1,60})"
            r"(?P=namevaluequote)"
        ),
        r"\g<namelabel>：[姓名已隐藏]",
    ),
    (re.compile(r"(?i)\b(?:sk|pk)[-_A-Za-z0-9]{16,}\b"), "[API 密钥已隐藏]"),
    (re.compile(r"\b\d{17}[\dXx]\b"), "[身份证号已隐藏]"),
    (re.compile(r"(?<!\d)(?:\d[ -]?){16,19}(?!\d)"), "[银行卡号已隐藏]"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[手机号已隐藏]"),
    (
        re.compile(
            r"(?i)(?<![A-Z0-9._%+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"
            r"(?![A-Z0-9.-])"
        ),
        "[邮箱已隐藏]",
    ),
)


def redact_sensitive_text(text: str) -> str:
    redacted = text
    for pattern, replacement in SENSITIVE_REPLACEMENTS:
        redacted = pattern.sub(replacement, redacted)
    return redacted
