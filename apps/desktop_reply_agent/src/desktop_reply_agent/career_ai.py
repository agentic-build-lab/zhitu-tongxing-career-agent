from __future__ import annotations

from dataclasses import replace
import json
from typing import Any

import httpx

from .career_models import CandidateProfile, JobOpportunity, OpportunityAssessment
from .config import ApiKeyStore, ConfigRepository
from .deepseek_provider import DEEPSEEK_CHAT_COMPLETIONS_URL
from .privacy import redact_sensitive_text
from .zhipu_provider import ReplyProviderError, _friendly_api_error


PROFILE_SYSTEM_PROMPT = """你是严谨的职业能力分析师。请把用户的原始经历提炼成可核验的职业档案。
不得虚构技术、数字、职责或成果；没有量化结果时明确标记为需要补充。
把项目描述优先改写为：背景/目标、个人行动、技术难点、结果与证据、适配岗位。
只返回合法 JSON object：
{"capability_summary":"200至500字能力摘要","project_highlights":["项目亮点"],"strengths":["优势"],"career_directions":["方向"],"missing_information":["需要用户补充的信息"]}
"""


OPPORTUNITY_SYSTEM_PROMPT = """你是求职策略分析师。只能依据提供的候选人档案、JD和已知公司情报分析，
不得把猜测写成事实。公司评价、融资、工时和面试流程没有来源时，必须列为待检索或待向HR确认。
区分：已经符合、短期可补、需要较长积累、硬性门槛。不要为了鼓励投递而夸大匹配度。
只返回合法 JSON object：
{"match_explanation":"分析","role_summary":"实际工作推断及不确定性","quick_learn_gaps":["短期可补"],
"blocking_gaps":["硬性或长期缺口"],"likely_interview_questions":["可能问题"],
"short_preparation_plan":["准备动作"],"hr_questions":["向HR确认的问题"],"research_queries":["检索词"]}
"""


LOCAL_ONLY_PROFILE_FIELDS = frozenset(
    {"email", "phone", "current_city", "github", "portfolio_url"}
)


class CareerAiService:
    def __init__(
        self,
        config_repository: ConfigRepository,
        api_key_store: ApiKeyStore,
        deepseek_client: httpx.Client | Any | None = None,
        zhipu_client: Any | None = None,
    ) -> None:
        self.config_repository = config_repository
        self.api_key_store = api_key_store
        self._deepseek_client = deepseek_client
        self._zhipu_client = zhipu_client

    @staticmethod
    def _json_content(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            content = payload["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ReplyProviderError(f"职业分析模型返回格式无效：{exc}") from exc
        if not isinstance(parsed, dict):
            raise ReplyProviderError("职业分析模型必须返回 JSON 对象")
        return parsed

    def _generate_json(self, system_prompt: str, payload: dict[str, Any]) -> dict[str, Any]:
        config = self.config_repository.load()
        settings = config.model
        api_key = self.api_key_store.get(settings.provider)
        if not api_key and self._deepseek_client is None and self._zhipu_client is None:
            raise ReplyProviderError("尚未配置当前模型的 API Key")
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": redact_sensitive_text(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                ),
            },
        ]
        if settings.provider == "deepseek":
            owns_client = self._deepseek_client is None
            client = self._deepseek_client or httpx.Client(
                timeout=httpx.Timeout(timeout=120.0, connect=5.0),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
            )
            try:
                request_payload = {
                    "model": settings.model,
                    "messages": messages,
                    "thinking": {
                        "type": (
                            "enabled"
                            if settings.thinking_enabled
                            else "disabled"
                        )
                    },
                    "response_format": {"type": "json_object"},
                    "temperature": 0.2,
                    "max_tokens": max(4096, settings.max_tokens),
                    "stream": False,
                }
                last_format_error: ReplyProviderError | None = None
                for attempt in range(2):
                    try:
                        response = client.post(
                            DEEPSEEK_CHAT_COMPLETIONS_URL,
                            json=request_payload,
                        )
                    except (httpx.TimeoutException, httpx.NetworkError):
                        if attempt == 0:
                            request_payload["thinking"] = {
                                "type": "disabled"
                            }
                            request_payload["max_tokens"] = min(
                                8192,
                                max(
                                    6144,
                                    int(request_payload["max_tokens"]) * 2,
                                ),
                            )
                            continue
                        raise
                    if response.status_code >= 400:
                        raise ReplyProviderError(
                            "DeepSeek 职业分析请求失败，"
                            f"HTTP {response.status_code}"
                        )
                    try:
                        return self._json_content(response.json())
                    except ReplyProviderError as exc:
                        last_format_error = exc
                        if attempt == 0:
                            # Rich interview audits may exhaust the reasoning
                            # budget and leave a truncated JSON object. Retry
                            # once with text-only generation and more output
                            # room; this never repeats an external action.
                            request_payload["thinking"] = {"type": "disabled"}
                            request_payload["max_tokens"] = min(
                                8192,
                                max(
                                    6144,
                                    int(request_payload["max_tokens"]) * 2,
                                ),
                            )
                assert last_format_error is not None
                raise last_format_error
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                raise ReplyProviderError("职业分析请求网络失败或超时") from exc
            finally:
                if owns_client:
                    client.close()

        client = self._zhipu_client
        if client is None:
            from zai import ZhipuAiClient

            client = ZhipuAiClient(
                api_key=api_key,
                timeout=httpx.Timeout(timeout=60.0, connect=5.0),
                max_retries=2,
            )
        try:
            response = client.chat.completions.create(
                model=settings.model,
                messages=messages,
                thinking={
                    "type": "enabled" if settings.thinking_enabled else "disabled"
                },
                response_format={"type": "json_object"},
                temperature=0.2,
                max_tokens=max(4096, settings.max_tokens),
            )
            content = response.choices[0].message.content
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("根对象不是 JSON object")
            return parsed
        except (json.JSONDecodeError, AttributeError, IndexError, ValueError) as exc:
            raise ReplyProviderError(f"智谱职业分析返回格式无效：{exc}") from exc
        except Exception as exc:
            raise _friendly_api_error(exc) from exc

    def generate_structured(
        self,
        system_prompt: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Run one provider-neutral structured reasoning request.

        Domain workspaces own their schemas and validation.  This method only
        exposes the configured DeepSeek/Zhipu transport without making those
        workspaces depend on a private implementation detail.
        """

        if not system_prompt.strip():
            raise ValueError("结构化推理提示词不能为空")
        if not isinstance(payload, dict):
            raise ValueError("结构化推理输入必须是JSON对象")
        return self._generate_json(system_prompt, payload)

    def selected_reasoner(self) -> dict[str, str]:
        settings = self.config_repository.load().model
        return {
            "provider": settings.provider,
            "model": settings.model,
        }

    @staticmethod
    def safe_profile_payload(profile: CandidateProfile) -> dict[str, Any]:
        """Exclude local contact channels from every remote model request."""

        return {
            key: value
            for key, value in profile.to_dict().items()
            if key not in LOCAL_ONLY_PROFILE_FIELDS
        }

    def summarize_profile(self, profile: CandidateProfile) -> dict[str, Any]:
        payload = self.safe_profile_payload(profile)
        return self._generate_json(PROFILE_SYSTEM_PROMPT, payload)

    def enrich_assessment(
        self,
        profile: CandidateProfile,
        opportunity: JobOpportunity,
        assessment: OpportunityAssessment,
        candidate_evidence: dict[str, Any] | None = None,
    ) -> OpportunityAssessment:
        safe_candidate_evidence: dict[str, Any] = {}
        if isinstance(candidate_evidence, dict):
            raw_claims = candidate_evidence.get("claims", [])
            safe_claims = []
            if isinstance(raw_claims, list):
                for raw_claim in raw_claims:
                    if not isinstance(raw_claim, dict):
                        continue
                    safe_claims.append(
                        {
                            key: value
                            for key, value in raw_claim.items()
                            if key != "sourceRef"
                        }
                    )
            safe_candidate_evidence = {
                "fingerprint": str(candidate_evidence.get("fingerprint", "")),
                "summaryMarkdown": str(
                    candidate_evidence.get("summaryMarkdown", "")
                ),
                "claims": safe_claims,
            }
        result = self._generate_json(
            OPPORTUNITY_SYSTEM_PROMPT,
            {
                "candidate": self.safe_profile_payload(profile),
                "confirmed_candidate_evidence": safe_candidate_evidence,
                "opportunity": opportunity.to_dict(),
                "rule_based_assessment": assessment.to_dict(),
            },
        )

        def strings(name: str, fallback: list[str]) -> list[str]:
            value = result.get(name)
            if not isinstance(value, list):
                return fallback
            cleaned = [str(item).strip() for item in value if str(item).strip()]
            return list(dict.fromkeys(cleaned)) or fallback

        return replace(
            assessment,
            explanation=str(result.get("match_explanation", "")).strip()
            or assessment.explanation,
            role_summary=str(result.get("role_summary", "")).strip()
            or assessment.role_summary,
            quick_learn_gaps=strings("quick_learn_gaps", assessment.quick_learn_gaps),
            blocking_gaps=strings("blocking_gaps", assessment.blocking_gaps),
            likely_interview_questions=strings(
                "likely_interview_questions", assessment.likely_interview_questions
            ),
            short_preparation_plan=strings(
                "short_preparation_plan", assessment.short_preparation_plan
            ),
            hr_questions=strings("hr_questions", assessment.hr_questions),
            research_queries=strings("research_queries", assessment.research_queries),
        )
