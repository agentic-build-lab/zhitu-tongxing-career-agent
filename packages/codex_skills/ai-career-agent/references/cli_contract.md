# CLI contract

Run all examples through `python scripts/run_career_agent.py` from the skill directory, or call the script by absolute path.

## Capability and context

```powershell
python scripts/run_career_agent.py --json codex status
python scripts/run_career_agent.py --json codex context --opportunity <opportunity_id> --purpose job_analysis
python scripts/run_career_agent.py --json codex dossier <opportunity_id>
```

`codex context` returns the candidate profile, purpose-filtered confirmed candidate evidence, scoring settings, job, assessment, JD requirements, sourced research, application history, prior Codex artifacts, and—except for candidate-independent collection purposes—the same read-only decision dossier. Candidate evidence source paths are removed from this context. Use the intended work type as `--purpose` (for example `job_analysis`, `application_draft`, `hr_reply_draft`, or `interview_preparation`). An empty opportunity returns a bounded opportunity summary. `codex dossier` is the smaller direct entry when only the unified job decision view is needed.

Import researched public jobs from a normalized JSON file with:

```powershell
python scripts/run_career_agent.py --json jobs import-json --input <public_jobs.json>
```

Each job must include `company_name`, `job_title`, `detail_url`, and preferably `jd_text`, `salary_text`, `city`, `employment_type`, `source`, a stable `external_id`, and the platform company page as `company_url`. A validated `company_url` becomes the stable cross-job company identity; the display name never does. The importer extracts structured requirements and recalculates fit automatically.

Write a researched detail page back to an existing stable job without changing its company or title:

```powershell
python scripts/run_career_agent.py --json jobs record-details <opportunity_id> `
  --jd-text "完整岗位描述" `
  --responsibilities "结构化岗位职责" `
  --source-url "https://example.com/jobs/123" `
  --source-title "企业招聘官网｜岗位详情" `
  --captured-at "2026-07-13T12:00:00+08:00" `
  --source-type company_official
```

The command records per-field provenance, recalculates data quality, clears requirements and analysis derived from the previous JD, and makes old draft approval fingerprints stale. It never changes `company_name`, `job_title`, `opportunity_id`, or platform identity fields.

## Work queue

```powershell
python scripts/run_career_agent.py --json codex seed-next-company
python scripts/run_career_agent.py --json codex work enqueue --type job_analysis --opportunity <id> --priority 80 --input-json '{"focus":"岗位匹配"}'
python scripts/run_career_agent.py --json codex work next --actor codex --lease-minutes 30
python scripts/run_career_agent.py --json codex work get <work_item_id>
python scripts/run_career_agent.py --json codex work list --status pending --limit 20
python scripts/run_career_agent.py --json codex work renew <work_item_id> --actor codex --claim-token <claim_token> --lease-minutes 30
python scripts/run_career_agent.py --json codex work complete <work_item_id> --actor codex --claim-token <claim_token> --result-json '{"summary":"已完成"}'
python scripts/run_career_agent.py --json codex work fail <work_item_id> --actor codex --claim-token <claim_token> --reason "缺少完整JD"
python scripts/run_career_agent.py --json codex work cancel <work_item_id> --actor user --reason "任务优先级调整"
```

Supported work types:

- `company_research`
- `job_detail_collection`
- `requirements_sync`
- `job_analysis`
- `skill_gap_analysis`
- `application_draft`
- `hr_reply_draft`
- `interview_preparation`
- `offer_analysis`

Only the actor holding the active one-time claim token may renew, save an artifact, complete, or fail an item. Expired leases return to the pending queue until the maximum attempt count; then they enter `dead_letter`. An old token can never overwrite a newer claim.

Deterministic workflow commands:

```powershell
python scripts/run_career_agent.py --json codex workflow plan <opportunity_id>
python scripts/run_career_agent.py --json codex workflow seed-next <opportunity_id>
python scripts/run_career_agent.py --json codex workflow portfolio-plan --limit 20
python scripts/run_career_agent.py --json codex workflow seed-portfolio-next --limit 20
```

The portfolio commands do not require a job id. They finish requirements, verified research, analysis, and application drafts already close to completion before expanding job-detail leads. A recognized employment type must satisfy `preferred_employment_types`; unknown type may continue conservatively. Soft city preference, manual priority, salary, and source completeness refine ranking. Active same-job/same-type work, approval gates, live-write gates, applied jobs, and HR chats waiting for a real incoming message are never auto-seeded.

## Evidence

```powershell
python scripts/run_career_agent.py --json research record <opportunity_id> `
  --category company_stage `
  --source-url "https://example.com/source" `
  --source-title "公开资料" `
  --summary "可由来源支持的简洁事实" `
  --confidence 80 `
  --stance neutral `
  --claim-type verified_fact `
  --source-type company_official `
  --source-tier primary `
  --source-excerpt "支持摘要的有限原文"
```

Use the research plan's allowed categories. Record conflicting positive and negative evidence separately instead of collapsing uncertainty.

## Artifacts

```powershell
python scripts/run_career_agent.py --json codex artifact submit <work_item_id> --actor codex --claim-token <claim_token> --type job_analysis --content-json '{"evidenceIds":["jd:<opportunity_id>"],"assessment":{"total_score":78,"fit_score":82,"salary_score":70,"company_score":72,"competition_score":76,"long_term_score":84,"recommendation":"建议申请并针对性准备"}}'
python scripts/run_career_agent.py --json codex artifact submit <work_item_id> --actor codex --claim-token <claim_token> --type application_draft --content-json '{"resumeMarkdown":"# 候选人","messageDraft":"您好……"}'
python scripts/run_career_agent.py --json codex artifact list --opportunity <opportunity_id>
```

Artifact JSON must be an object. Keep factual claims traceable to the context or recorded research evidence.

`complete` is not a status-only shortcut. Analysis, draft, HR reply, interview preparation, and offer analysis require a matching saved artifact; job-detail and requirements tasks require the authoritative domain state to be updated first.

## Stable output

With `--json`, every command returns an envelope containing `ok`, `command`, `data`, and `meta`. On failure it returns `ok: false` with a bounded error object. `meta.liveSendEnabled` remains false until the separate external-write policy is explicitly enabled.
