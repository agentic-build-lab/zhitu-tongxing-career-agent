# Market-driven evidence gap closure

## Contents

1. Demand does not create history
2. Rank evidence gaps
3. Project evidence contract
4. Codex-independence gate
5. Promotion states
6. Handoff

## 1. Demand does not create history

Use employer requirements to decide what the candidate should learn, build, test, and document next. Never use them to rewrite the candidate's past.

Keep these statements distinct:

- `required_by_market`: a current JD or recurring requirement asks for it;
- `planned_evidence`: a bounded project or learning task could demonstrate it;
- `implemented_evidence`: code or an artifact exists but has not passed all gates;
- `verified_evidence`: the artifact runs and the stated result is reproducible;
- `candidate_confirmed`: the user confirmed their personal role and wording;
- `resume_authorized`: the confirmed fact may be used in a resume.

Do not skip states. A generated demo, AI interview answer, plan, screenshot, or dependency name is not proof of candidate ability.

## 2. Rank evidence gaps

Aggregate only current jobs with complete JD fingerprints. Group requirements by capability rather than exact keyword:

- data foundation and knowledge engineering;
- model integration and adaptation;
- agent state, tools, memory, routing, and human approval;
- API and backend engineering;
- concurrency, idempotency, timeout, retry, circuit breaking, and backpressure;
- evaluation, regression, failure taxonomy, safety, and cost/latency control;
- deployment, observability, incident recovery, and documentation;
- domain workflow and system integration;
- communication, ownership, and delivery constraints.

Rank each cluster with:

1. number of current jobs and companies;
2. required versus preferred status;
3. likely interview depth;
4. current evidence maturity, not profile keyword coverage;
5. time and cost needed to produce reliable evidence;
6. transferability across target companies.

Separate non-learnable constraints such as graduation year, degree, and work authorization. A side project cannot erase an experience-year requirement; it can only improve evidence compensation for a human review.

## 3. Project evidence contract

Prefer three to five coherent projects over one project per keyword. Every proposed project must declare:

- business problem and user;
- bounded scope and non-goals;
- architecture and owned modules;
- data source, schema, lineage, update, deletion, and permission rules;
- model/provider boundary and an offline or substitute path where practical;
- workflow state, tools, memory, persistence, and human gates;
- concurrency and at least three injected failure scenarios;
- evaluation dataset, baseline, metrics, thresholds, and regression gate;
- structured logs, traces, alerts, recovery, and runbook;
- unit, integration, end-to-end, load, and fault-injection evidence as applicable;
- reproducible commands, dependency lock, configuration example, and secret handling;
- exact artifacts that support each requirement ID;
- statements that remain unsupported.

Do not use a screenshot, generated README, or successful API response as the primary proof. Prefer test reports, benchmark JSON, trace samples, recovery logs, architecture decisions, deterministic fixtures, and a locally reproducible demo.

## 4. Codex-independence gate

AI assistance is acceptable and should be disclosed honestly. The project is not merely a Codex or API wrapper only when all applicable checks pass:

- it starts, tests, and performs its core deterministic workflow without an active Codex session;
- candidate-owned modules contain domain rules, state transitions, persistence, validation, recovery, or evaluation beyond provider calls;
- model providers are behind explicit adapters; one provider outage does not corrupt state;
- API calls have typed inputs/outputs, timeouts, retry policy, idempotency, rate limits, and cost accounting;
- deterministic fixtures or a local substitute exercise failure paths without paid model access;
- the candidate can explain data flow, concurrency model, trade-offs, failure modes, and test results line by line;
- repository history or an ownership log distinguishes candidate decisions from generated suggestions;
- secrets, private data, and external actions remain outside source control and behind explicit gates.

Fail this gate if removing prompts, generated text, or a hosted API leaves no meaningful system behavior.

## 5. Promotion states

Use this minimum sequence:

`required_by_market -> planned_evidence -> implemented_evidence -> verified_evidence -> candidate_confirmed -> resume_authorized`

At `implemented_evidence`, inspect source and run the smallest meaningful tests. At `verified_evidence`, reproduce the claimed metrics from immutable inputs and record the environment. At `candidate_confirmed`, ask the user to confirm their role, collaboration boundary, metric wording, and allowed usage scopes. Never confirm for the user.

Resume wording may mention the tool used, but lead with the owned engineering decision and verified outcome. For example, prefer “设计带持久化、幂等和人工审批的任务状态机” over “使用某AI编程工具搭建智能体”。

## 6. Handoff

Return:

- target job scope and current JD fingerprints;
- ranked requirement clusters and evidence maturity;
- project portfolio and exact requirement mappings;
- runnable artifacts and validation results;
- Codex-independence result;
- unsupported requirements and hard constraints;
- facts awaiting user confirmation;
- next bounded implementation or verification action.
