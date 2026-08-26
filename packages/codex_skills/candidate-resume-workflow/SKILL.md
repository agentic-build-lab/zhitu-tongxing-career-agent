---
name: candidate-resume-workflow
description: Build, tailor, audit, and locally prepare reusable evidence-grounded Chinese resumes from a candidate fact master, current job descriptions, structured requirements, sourced company research, and verified project evidence. Use when Codex needs to identify market-driven evidence gaps, propose projects that close those gaps, distinguish independent engineering from AI-tool assistance, create or refresh a resume master, produce an exact-job/company variant, diagnose stale or generic content, choose a template, remove repetition, target one A4 page, compare revisions, or verify local DOCX/PDF readiness without submitting an application.
---

# Candidate Resume Workflow

Treat the resume as a downstream artifact, not a place to invent missing facts. Reuse one candidate fact master across employers; bind every job variant to the exact current job and evidence fingerprints.

## Read the contracts

Read [references/resume_contract.md](references/resume_contract.md) before planning or validating content. Read [references/tool_map.md](references/tool_map.md) before using the project MCP or repository services.

Read [references/evidence_gap_closure.md](references/evidence_gap_closure.md) when the user wants company requirements to drive project selection, learning, evidence collection, or future resume facts.

## Keep four layers separate

1. Candidate facts: only current `profile:*`, protected local identity/contact blocks, and confirmed `claim:*` records permitted for resume use.
2. Job requirements: use `jd:*`, `job_requirement:*`, or requirement IDs only for coverage, selection, and ordering.
3. Company evidence: use sourced research IDs only for positioning and problem framing.
4. Model judgment: keep summaries, relevance scores, omissions, and questions as proposal metadata until reviewed.

Never place layers 2 through 4 in a candidate block's `factRefs`.

## Start safely

1. Call `career_get_status`. Require a healthy current database and confirm external writes remain disabled.
2. Select `master` mode for a reusable fact master or `exact_job` mode for one bound `opportunity_id`. Do not claim a persistent job-family document; the current product stores only master and exact-job variants.
3. If no job was named for `exact_job`, use the portfolio workflow to select one local candidate job.
4. Read the minimized candidate profile. For an exact job, also read application readiness, the complete current JD, structured requirements, current assessment, and company brief.
5. If candidate facts, JD, requirements, assessment, or research are missing or stale, return a readiness report and the smallest confirmation questions. Do not create a polished or ready-to-send resume.

## Build the reusable master

1. Create or refresh the master only from facts allowed for resume use.
2. Keep name and contact values in protected local blocks. Do not send those values to a model or rewrite them.
3. Give every visible factual block at least one legal fact reference.
4. Express each fact once. Prefer verified action, decision, and result over generic skill lists.
5. If a factual title, body, or reference changes, keep the revision in `fact_review_required`; Codex cannot self-confirm a fact-preserving rewrite.

## Close market-driven evidence gaps

1. Aggregate only current, complete JDs in the selected role scope. Rank requirement clusters by frequency, requiredness, interview likelihood, candidate evidence maturity, and time to prove.
2. Let employer demand decide evidence priorities, never historical facts. A requirement creates a project hypothesis or learning task; it does not create a candidate claim.
3. Prefer a small portfolio of independently runnable projects that each prove several requirement clusters. Record the exact requirement-to-artifact mapping.
4. Require source code, tests, run instructions, failure handling, evaluation results, and an ownership statement before proposing a project result as candidate evidence.
5. Apply the Codex-independence gate in `evidence_gap_closure.md`. AI-assisted development is allowed, but the candidate must own the architecture, code understanding, debugging, tests, and reproducible result.
6. Keep work in `planned`, `implemented`, or `verified` evidence states until the user confirms their personal role and the result. Only confirmed, resume-authorized evidence may become `claim:*`.

## Build an exact-job variant

1. Require a current master with no blocking integrity issue.
2. Bind the variant to the candidate-facts, opportunity-source, and analysis-context fingerprints.
3. Select and order existing facts by current JD relevance. Record supported-and-shown, supported-not-shown, and unsupported requirements.
4. Use company evidence only to explain emphasis. Never convert it into experience, metrics, responsibilities, or motivation stated as personal fact.
5. Treat the current rules-based variant as ordering only. If the AI proposal/review surface is unavailable, report that semantic rewriting still needs a reviewed local proposal; do not imply it already happened.
6. Save append-only revisions with the expected head revision. On a conflict or stale fingerprint, reread and restart from the current head.
7. Produce a diff that explains every wording, visibility, reference, and order change.

## Target one Chinese A4 page

- Default to `zh-CN`, one A4 page, one column, and no photo.
- Keep standard technical names such as Python, RAG, Agent, LangGraph, Docker, and API where useful; write responsibilities and outcomes in Chinese.
- Route online or unknown-platform delivery to `ats_single_column`. Always retain an ATS companion when preparing a human-reading template.
- Run `scripts/validate_resume_plan.py --stage draft` before any formal render.
- Resolve overflow in this order: remove semantic duplication, merge repeated facts, omit low-relevance supported blocks with an explicit reason, use compact spacing, then reduce body text from 10.0 pt to no lower than 9.5 pt.
- If the budget still fails, return `layout_budget_exceeded`. Do not silently hide facts, shrink further, or switch to two pages.

The draft budget is only a preflight estimate. Do not claim Word-native or PDF one-page success until the requested formal render gates pass.

## Review and release

1. Run the server integrity and ATS coverage audits on the newest revision.
2. Show the user the master-to-variant diff, unsupported requirements, omitted facts, and every block requiring fact review.
3. Never approve a revision for the user. A draft, a reviewed proposal, and an approved revision are distinct states.
4. When the user later requests DOCX/PDF output, render from the same immutable revision and render plan. Do not retype the resume into a separate document pipeline.
5. Run `scripts/validate_resume_plan.py --stage release` with actual artifact verification. Verify each requested formal format: PDF must be one A4 page with selectable text, while DOCX requires Word-native pagination to be `PASS` with one page.
6. Keep the result local. Do not upload, submit, send to HR, or operate a recruitment platform.

## Prepare a stable delivery artifact

1. For an approved exact-job revision, derive the display name as `简历（公司-岗位）.pdf` or `简历（公司-岗位）.docx`. Never expose sequence numbers such as `简历1` or recruiter names in the filename.
2. Bind the delivery artifact to the exact opportunity, resume revision, candidate-content fingerprint, source-analysis fingerprint, byte size, and SHA-256. Stage an immutable hash-addressed copy so later re-upload uses the identical reviewed bytes.
3. Use the exact JD, structured requirements, and sourced company research only to select, order, and emphasize confirmed candidate facts. Never copy company or JD statements into the resume as personal evidence.
4. Keep inventory planning and platform upload outside this Skill. Hand the immutable artifact and display name to the career-agent operator; do not claim it was uploaded or sent.

## Return a complete handoff

Return:

- mode, profile, exact opportunity when applicable, and all current fingerprints;
- master and variant revision IDs and statuses;
- legal fact references and protected block status;
- supported-and-shown, supported-not-shown, and unsupported requirements;
- template choice and rationale;
- diff and fact-review items;
- draft/release validation report and truthful pagination status;
- delivery display name, artifact ID, SHA-256, and immutable staging status when prepared;
- blockers and the next safe action.

When evidence is insufficient, the correct result is a partial readiness report, not a fabricated resume.
