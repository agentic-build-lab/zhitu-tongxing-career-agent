# Candidate location privacy and commute contract

Schema version 13 separates recruitment-process preferences, administrative
regions, commute preferences, job locations, route assessments, and location
authorizations from candidate facts. The migration creates a pre-migration
database backup through `CareerRepository` and applies the v13 DDL in a
savepoint. The explicit down migration requires `allow_data_loss=True`; it is
only for restoring a preserved backup or disposable test database.

## Privacy boundary

- `CandidateLocationAnchor` contains administrative divisions and a
  `hasPrivateLocation` flag. It cannot contain an address, station, landmark,
  or coordinate.
- `PrivateCandidateLocation` has no public serializer and suppresses its value
  representation. Only the dedicated private-write and route-calculation
  paths may receive it.
- Exact values are stored only in `candidate_location_private_values`, and
  only while a matching, active local-storage authorization exists.
- Local-storage and route-provider authorizations are separate records. Route
  authorization does not permit local persistence, and local-storage
  authorization does not permit provider transmission.
- Explicit purge uses the current anchor version and the authorization that
  owns the private row. Revoking local storage atomically revokes the grant and
  deletes its private rows. Revoking route access does not delete local data.
- One-time origins are held in memory for one calculation. They are not put in
  the assessment payload, fingerprint, audit event, public DTO, or model
  context.
- Opportunity source references may be stored for provenance, but public DTOs
  expose only HTTP(S) URLs or controlled source identifiers. Local paths are
  redacted.

## Route boundary and degradation

`RouteProvider` is an injected protocol. The core ships no network-backed
provider. Before a call, the repository atomically verifies profile, provider,
purpose, precision, and grant state with `BEGIN IMMEDIATE`. Single-use grants
are consumed before entering the provider boundary, so concurrent calls can
only transmit once. Provider exception text is discarded because it may
contain request data.

Only a validated provider result may populate `oneWayMinutesRange`. Without a
provider, authorization, or sufficient address, assessment degrades to:

- `straight_line`: coordinate distance only, never minutes;
- `administrative`: an administrative relationship hint, never minutes;
- `unknown`: explicit reason codes and no fabricated value.

Hybrid-office annual commute hours use the provider's one-way range, the
versioned `onsiteDaysPerWeek` preference, and the documented 52-week v1
annualization assumption. The default commute weight is 10, matching the
existing Offer comparison default.

## Concurrency and public DTOs

Recruitment and commute preferences use version plus fingerprint compare-and-
swap. Location anchors and preferred regions additionally use a collection
fingerprint that includes stable entity IDs. The fingerprint is recalculated
inside the same immediate write transaction as the update; stale writes raise
`CandidateLocationConflictError` or
`CandidateLocationVersionConflictError` for HTTP 409 mapping.

Public snapshots expose recruitment, administrative anchors, preferred
regions, commute preferences, authorization metadata, provider capabilities,
and privacy assertions. They never query the private-value table.

Legacy `JobOpportunity.city` values migrate to raw-only opportunity locations
with `structuredPrecision=unknown` and
`addressSufficientForRouting=false`. No administrative code, hierarchy, or
commute time is inferred. Explicit job-detail location input retains its raw
text, source URL, structured divisions, and optional job coordinates.
