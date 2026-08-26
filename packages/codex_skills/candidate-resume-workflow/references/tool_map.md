# Tool map

## Contents

1. Preflight
2. Master workflow
3. Exact-job workflow
4. Review and rendering
5. Unsupported or gated actions

## 1. Preflight

Use the project career MCP instead of direct SQLite access.

| Purpose | Tool |
| --- | --- |
| Health, reasoner, queue, and external-write boundary | `career_get_status` |
| Minimized candidate profile | `candidate_get_profile` |
| Select one safe local job when none is named | `workflow_get_portfolio_plan`, then `workflow_seed_portfolio_next` |
| Read one job and its local derivations | `jobs_get` or `jobs_get_decision_dossier` |
| Check current profile/JD/research/assessment gates | `applications_get_readiness` |
| Read structured requirements | `requirements_list` |
| Read company-facing brief | `company_get_candidate_brief` |

Keep `liveExternalWritesEnabled=false`. Do not use a resume request to seed application execution or HR sending.

## 2. Master workflow

1. Call `resume_studio_list_documents` and identify the master for the profile.
2. Call `resume_studio_create_master` to create or refresh it from current legal facts.
3. Call `resume_studio_get_revision` and inspect the immutable content and fingerprints.
4. Use `resume_studio_save_revision` only for an append-only reviewed edit and pass the current expected head revision.
5. Use `resume_studio_diff` to explain changes.

The model cannot read or rewrite protected local identity/contact values. Preserve their blocks and references.

## 3. Exact-job workflow

1. Require one exact `opportunity_id` and current readiness context.
2. Refresh the master before creating the variant.
3. Call `resume_studio_create_job_variant` from the current master.
4. Treat the rules-created variant as deterministic ordering, not proof of semantic company personalization.
5. If the internal AI proposal/review workflow is not exposed through MCP, return `human_review_required` for wording changes. Do not bypass it with direct database or private service calls.
6. Save only legal fact-bound revisions and show the diff.

If a required job analysis is stale, process it through the auditable work-item lifecycle before resuming the variant workflow.

## 4. Review and rendering

- Run the product integrity/ATS audit exposed with the revision or workspace.
- Use the existing resume template registry and one render plan for Web/DOCX/PDF.
- The career MCP currently does not expose formal render or Word-native pagination tools. A structured MCP draft is not a formal one-page artifact.
- When local rendering is explicitly requested later, use the repository exporter and the document/PDF verification workflows. Keep the structured revision as the source of truth.
- Validate the intermediate plan with `scripts/validate_resume_plan.py` at `draft` stage. Run `release` stage only with actual artifact verification fields.

## 5. Unsupported or gated actions

Codex cannot:

- confirm candidate facts or approve a revision as the user;
- call an unexposed AI proposal review service through direct database access;
- claim a saved job-family resume document;
- guarantee one-page DOCX/PDF output from resume MCP alone;
- upload a resume, submit an application, send HR messages, log in, or handle CAPTCHA/OTP;
- turn JD, company evidence, learning plans, or AI demonstrations into candidate experience.

Return the missing gate and next safe action instead of simulating success.
