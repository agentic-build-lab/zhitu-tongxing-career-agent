# Candidate contribution hypotheses

This module implements the T-009 memory-assistance boundary for projects, papers,
and work evidence. A contribution hypothesis is a job-specific inference, not a
new candidate fact.

## State and truth boundary

- `draft`: generated or edited inference. It may appear in learning and memory
  prompts only.
- `needs_review`: the user remembers doing the work but needs to recover detail.
  The transition creates traceable review checklists, deep-dive questions, and
  minimum verification tasks.
- `confirmed`: only the user can enter this state, and the user must separately
  select one or more of `analysis`, `resume`, `recruiter_chat`, and `interview`.
  A hypothesis grant is an intersection with every bound atomic claim grant; it
  can never elevate a claim that was authorized only for `analysis`.
- `rejected`: retained for audit and excluded from all consumers.

Repository writes enforce this boundary as well as the service/UI. New records
must be revision-1 drafts, only `actor=user` may mutate them, rejected records
cannot be revived, source/trigger bindings are immutable, and compare-and-swap
checks compare the caller's full current-state fingerprint with the database.

Confirming a hypothesis does not copy its prose into the candidate fact master.
`authorized_snapshot()` returns the hypothesis as internal positioning guidance
and separately returns only the bound, still-current, user-confirmed atomic
claims as `copySafeClaims`. Resume and recruiter-chat validation must continue to
audit generated factual assertions against those claims.

For recruiter chat the product explanation is fixed as: "允许回复草稿引用；不会因此直接发送".

No operation in this module sends a message, applies for a job, calls a model, or
performs another external write. A reasoner is optional and injected; its output
is always persisted as a draft, and unknown claim references are rejected.

## Freshness and audit

Each hypothesis binds a semantic fingerprint of the exact source evidence and
atomic claims. Confirmation fails if the source changed between generation and
review. An already-confirmed hypothesis is excluded from an authorized snapshot
as soon as its source is edited, rejected, superseded, or otherwise ceases to be
user-confirmed.

Only a *user-confirmed* replacement supersedes the old evidence. A draft
replacement does not revoke an otherwise-current hypothesis. JD hypotheses also
bind the current JD plus structured requirement text, so any such change makes
the old hypothesis stale and gives regeneration a new identity. HR-question and
interview-direction consumers must supply the exact opaque trigger reference and
SHA-256 hash; they cannot accidentally reuse a hypothesis from another question
or direction.

`authorized_snapshot()` is fail-closed and transactionally reads the hypothesis,
event tail, source evidence, atomic claims, claim grants, replacement state, and
current JD context. Its diagnostic buckets distinguish stale sources, trigger
context mismatches, revoked claim permission, and privacy-blocked content.

Every generate, edit, review, confirm, reject, and user-completed learning action
is append-only audited. Optimistic revisions protect user operations from stale
browser tabs. Learning tasks can be marked complete only by a user and require a
short completion-evidence note. Completion is rejected when its source or JD
context has changed. AI/system actors cannot mark a learning task complete.

The database enforces event action/status/actor/fingerprint semantics and blocks
event `UPDATE` and `DELETE`. Readers verify the origin event, every fingerprint
link, and that the event tail matches the current hypothesis state.

## Privacy and trigger handling

- Trigger text is used transiently and persisted only as a SHA-256 digest.
- Trigger references are bounded opaque identifiers. File paths, UNC paths,
  local-file schemes, and credential-like values are rejected.
- Source-reference paths participate in freshness only through hashes and never
  appear in authorized snapshots or audit metadata.
- Private path or credential-like claim fields cannot enter resume, recruiter
  chat, or interview copy-safe context.
- Optional reasoners receive redacted candidate labels/statements when a private
  locator is detected, and their output is rejected if it reintroduces one.

## Candidate Web HTTP boundary

The private loopback Candidate Web exposes the workspace, generation, edit,
needs-review, confirm, reject, and learning-task completion operations under the
`/api` routes consumed by `web_frontend/src/api.ts`. Every route requires the
existing authenticated local session, same-origin validation, and CSRF token.
All request bodies are exact camelCase JSON objects capped at 1,024 bytes;
unknown fields, snake_case aliases, invalid identifiers, and stale revisions are
rejected. Successful responses use the single `{ "data": ... }` envelope.

JD generation always binds the current stored JD. A display excerpt supplied by
the browser is not accepted as a second source of truth. The web projection
redacts local locators, credentials, and the candidate's private-constraint text
while preserving the frozen DTO shape. Error messages never reflect unknown
field names or submitted private text. These routes only update the local,
auditable hypothesis ledger and always report `externalWritePerformed: false`.

## Idempotency and concurrency

The generation identity includes opportunity, source, trigger kind, opaque
trigger reference, trigger-text hash, and source fingerprint. Sequential retries
return the current row before invoking the optional reasoner again. Concurrent
requests are serialized at the transaction boundary and `INSERT OR IGNORE`
returns one created row rather than duplicate hypotheses.

## Storage

The additive schema creates:

- `candidate_contribution_hypotheses`
- `candidate_contribution_hypothesis_scopes`
- `candidate_hypothesis_learning_tasks`
- `candidate_contribution_hypothesis_events`

The standalone repository applies these tables transactionally for current
installations. The consolidated release migration must register them after the
document multimodal schema so schema-version ordering remains deterministic.
