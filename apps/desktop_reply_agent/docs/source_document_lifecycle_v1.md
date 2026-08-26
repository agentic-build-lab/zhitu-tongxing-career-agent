# Source document lifecycle v1

## Scope

Schema v15 adds a local, auditable lifecycle for candidate-side source documents. It does not call a network service or a model, and it does not send, publish, or apply anywhere. The lifecycle boundary covers visibility, Codex read authorization, impact preview, permanent purge, derived artifacts, and finite retention.

The implementation lives in:

- `source_document_lifecycle_schema.py`: additive v14-to-v15 migration and explicit data-loss rollback.
- `source_document_lifecycle_models.py`: versioned, path-free public contracts.
- `source_document_lifecycle_repository.py`: normal and verified read-only SQLite access.
- `source_document_lifecycle_service.py`: lifecycle transitions and purge orchestration.
- `source_document_repository.py`: active-only defaults and same-transaction lifecycle creation for new imports.

## State machine

```text
active --remove--> removed --preview_purge--> purge_pending --purge--> purged
  ^                   |                         |
  |                   +--restore--------------+--cancel/expiry--> removed
  +---------------- restore (Codex remains unauthorized)
```

Every transition uses a compare-and-swap lifecycle version. A retry of an already completed transition is idempotent; a genuinely stale version is rejected.

### Remove

`remove(document_id, expected_version=...)` changes `active` to `removed` and sets `source_documents.codex_access_granted = 0` in the same `BEGIN IMMEDIATE` transaction. Default document and segment reads join the lifecycle table and only expose `active` rows.

### Restore

`restore(...)` makes a removed document visible again. It deliberately keeps `codex_access_granted = 0`; the user must perform a new, separate authorization action.

### Impact preview

`preview_purge(...)` reports only identifiers, counts, hashes, safe locators, and policy dates. It never returns a source path or private document text. The report separates:

- `clearedBySystem`: source row, parsed segments, analysis runs, input cache, optional OCR/visual/index/cache rows, and an original file only if it is inside the explicitly configured managed vault root;
- `retainedUntil`: backup snapshots, minimal audit hashes, and the impact report, each with a finite policy and estimated purge timestamp;
- `userActionRequired`: source or exported copies outside the managed vault, dependent artifact choices, and confirmed-fact choices;
- `confirmedFacts` and `draftEvidence`;
- `dependentArtifacts`, each requiring `delete`, `invalidated`, or `regenerate`.

`persist=False` builds the same contract inside a read transaction and works with a verified read-only repository. It does not change lifecycle state.

### Permanent purge

An executable report is bound to:

- one document and lifecycle version;
- a dependency fingerprint;
- a finite expiry time;
- the current retention policy version.

The service recomputes dependencies immediately before purge. Changed or expired reports are rejected.

If confirmed candidate or offer facts depend on the document, the caller must choose one of:

- `deactivate`: rejects the linked facts with the explicit reason `source_document_purged_by_user`, clears confirmed offer resolutions, and then continues;
- `cancel`: cancels deletion and returns the document to `removed` without changing the confirmed facts.

Draft candidate evidence and unreviewed offer claims are deleted. Offer source anchors are removed before the source row, so no foreign-key reference is left dangling.

Derived artifacts require a choice per artifact:

- Resume revision: delete it, or move it to `fact_review_required` and clear approval bindings. `regenerate` records regeneration intent.
- Codex artifact: delete it, or cancel it and replace its body with a content-free invalidation marker.
- Application draft: delete it, or cancel it and replace the derived body with an invalidation/regeneration marker.

Artifact decisions are recorded in `source_document_artifact_invalidations`.

The database transaction removes source content, segments, analysis cache, and known optional multimodal/index/cache rows. A system-managed original is first atomically moved into a vault-local quarantine; a database rollback restores it to its original managed location, and a successful commit removes the staged file. An arbitrary imported user path is never deleted.

When an affected resume revision has project-managed exports under the explicitly configured `outputs/resumes` root, the service reads its bounded manifest, containment-checks every listed file, and binds their hashes to the impact-report dependency fingerprint. The report lists these as `system_saved_resume_exports` without exposing filenames or paths. Old export bodies and their manifests are quarantined with the source file, restored if the database transaction fails, and removed after commit for all artifact choices; an `invalidated` or `regenerate` choice can therefore never leave an old private export readable.

After purge, `source_documents` is absent and cascading content is gone. The lifecycle row remains as a content-free tombstone: its display name and all content/path hashes are replaced with purge sentinels. A minimal audit row retains only hashed identifiers, a report hash, aggregate counts, and a finite `retain_until` value.

## Retention

The default versioned policy is:

| Item | Default |
|---|---:|
| Removed document retention | 30 days |
| Backup retention | 30 days |
| Minimal audit hash retention | 180 days |
| Impact report TTL | 7 days |

Only the user can save a new policy version. All values are bounded and finite. `cleanup_expired_retention()`:

- expires stale previews and returns `purge_pending` documents to `removed`;
- deletes expired minimal audit rows;
- deletes expired completed/cancelled/expired reports;
- deletes only database-specific backup files inside the repository's own `backups` directory after the configured retention window.

It never walks or deletes an arbitrary user directory.

## Analysis and estimated Token visibility

`DocumentContextProjectionService` now returns `analysisUsage` for a materialized context:

- selected segment identifiers and safe page/region locators;
- returned character count;
- proportional estimated tokens per segment and total;
- the explicit marker `tokenCountIsEstimated: true`.

`DocumentAnalysisOrchestrator` carries the same projection into both fresh and cached candidate/offer analysis responses. A fingerprint cache replay sets `cacheHit: true`, performs no model call, and reports `estimatedTokensSaved`. The estimate is a product-planning signal, not a billing promise.

`SourceDocumentLifecycleService.analysis_projection()` offers a read-only status projection across extraction, authorization, analysis, generated drafts, and user confirmation.

## Candidate Web integration

`CandidateWebServer` exposes the lifecycle through the existing loopback-only session boundary. All state-changing routes require the local authenticated cookie, same-origin request, CSRF token, JSON content type, bounded body, and an exact field allowlist.

The lifecycle workspace returns candidate-owned active, removed, and purge-pending documents with path-free lifecycle and analysis projections. Purged tombstones are not listed because ownership content has already been removed. A completed purge request may be replayed idempotently by its report identifier without restoring source content.

The Candidate Web routes are:

- `GET /api/documents/lifecycle-workspace`
- `POST /api/documents/retention-policy`
- `POST /api/documents/{document_id}/remove`
- `POST /api/documents/{document_id}/restore`
- `POST /api/documents/{document_id}/purge-preview`
- `GET /api/documents/purge-reports/{report_id}`
- `POST /api/documents/purge-reports/{report_id}/cancel`
- `POST /api/documents/purge-reports/{report_id}/execute`
- `POST /api/documents/{document_id}/analyze`

The Web CLI supplies the existing configured career model service to the analysis orchestrator. Analysis still requires an active document and a separate user-granted Codex read authorization. Lifecycle, impact preview, cancellation, purge, cleanup, and policy changes never call the model. A cached analysis response reports `modelCallPerformed: false`.

The React vault persists only its expanded/collapsed preference in device-local storage. Lifecycle status, deletion reports, retention configuration, authorization, analysis state, and review state always come from SQLite. Live API failures surface an error and retry action; they never substitute demo records.

## Migration and rollback

Opening a v14 repository creates a `before_v15` SQLite backup, applies all v15 tables in a savepoint, backfills lifecycle rows without copying private paths, records migration 15, and sets `PRAGMA user_version = 15`.

The lifecycle state stores only a SHA-256 of the old source path. Backfill failure rolls back every v15 DDL/data change. Downgrade requires `allow_data_loss=True` because it removes reports, policies, invalidations, and audit state; it returns `user_version` to 14.

## Operational invariants

- Removed and purge-pending documents are hidden by default and cannot be granted Codex access.
- Restore never grants Codex access.
- Read-only instances cannot persist a preview, policy, transition, cleanup, or purge.
- A purge cannot execute from a stale report or silently deactivate a confirmed fact.
- No public lifecycle contract contains a raw source path or source content.
- No network, browser, model, application, or HR message operation exists in this module.
