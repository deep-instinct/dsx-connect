# Scope Engine Migration Checklist

Use this checklist to migrate from connector-owned scope/filter/policy to core-owned `Integration + ProtectedScope`.

## Backlog: Advanced filters for super users

Requested December 3, 2026. Discovery and profile protection filters are implemented in source; deployment and provider validation remain. Profile-owned monitoring enablement is still pending.

- [x] **Deployment discovery filters (source implementation):** allow the person deploying a connector to constrain what it discovers, similar to V1. Apply these limits before assets enter inventory. This is inventory selection, not authorization: repository permissions govern access. Discovery filtering does not revoke existing protection or replace protection filters.
- [x] **Protection filters (source implementation):** configure rules per protected asset that govern which files/subdirectories enumeration and monitoring return for protection. Apply the same semantics to manual scans, scheduled scans, and monitoring; do not filter only the displayed inventory.
- [ ] Treat filter configuration as an advanced/super-user feature. Define its access controls when console roles are introduced; RBAC is not available yet.
- [ ] Define shared path matching, include/exclude precedence, normalization, validation, and provider-specific behavior before implementation. Document how existing V1 connector filters map to the two layers.
- [ ] Provide a review/preview of effective scope and explain exclusions. Keep console table search separate: it changes displayed rows, not discovery or protection behavior.
- [ ] Specify how filter changes affect cached inventory, continuation cursors, monitoring checkpoints, and already queued work. Saving a filter must not silently start a scan.

This requirement refines the migration below: core owns protection-filter definitions and policy, while connector deployment discovery limits remain supported. Discovery rules select visible assets; protection rules select enumeration/monitoring results within protected assets. Both use ordered, first-match rsync-style semantics. Neither grants or revokes provider access.

## 1. Design Freeze
- Confirm target model:
  - Connector = integration adapter only
  - Core = scope matching, filtering, policy, remediation
- Confirm constraints:
  - No-overlap scopes per integration
  - Clone defaults at scope creation (no inheritance)
- Pick pilot connector (`sharepoint` recommended).

## 2. Data Model Readiness
- Add `integrations` object (platform connection + credentials + health).
- Add `protected_scopes` object (locator + filter + policy + enabled).
- Add normalized scope locator fields:
  - ID-based: stable IDs (site/drive/item)
  - Path-based: canonical path/prefix
- Add write-time overlap validation.

## 3. Event Contract Readiness
- Define normalized event envelope from connector to core:
  - `integration_id`
  - stable resource identity (or canonical path)
  - optional ancestry/container fields
  - event type + timestamp + source cursor/sequence
- Version the contract (`event_schema_version`).

## 4. Scope Matching Engine
- Implement matcher in core:
  - ID path: exact lookup
  - Path path: canonical prefix lookup
- Guarantee match cardinality: `0 or 1` scope.
- Reject ambiguous scope definitions at write-time.

## 5. Dual-Path (Shadow) Mode
- Add feature flags:
  - `SCOPE_ENGINE_ENABLED`
  - `SCOPE_ENGINE_SHADOW_MODE`
- In shadow mode:
  - Keep legacy execution path active
  - Compute new-engine decision side-by-side
  - Emit decision diff logs/metrics only

## 6. Metrics and Observability
- Add counters:
  - `scope_match_hit_total`
  - `scope_match_miss_total`
  - `scope_overlap_reject_total`
  - `scope_shadow_diff_total`
- Add latency histograms:
  - `scope_match_latency_ms`
- Add safety counters:
  - duplicate scan suppression count
  - unscoped event drop count

## 7. Pilot Rollout
- Enable shadow mode for one integration first.
- Validate:
  - No unexpected shadow diffs
  - No duplicate scans
  - No event loss
  - Stable matcher latency
- Enable active mode for pilot integration only.

## 8. Cutover Gates
- Gate A: Shadow diff rate below threshold for agreed window.
- Gate B: No critical remediation mismatches.
- Gate C: No throughput regression on core pipeline.
- Gate D: Ops runbook updated and tested.

## 9. Rollback Plan
- Rollback switch: disable `SCOPE_ENGINE_ENABLED`.
- Preserve incoming event ingestion during rollback.
- Keep scope data; only route decisions back to legacy path.
- Alert on rollback trigger and capture root-cause artifacts.

## 10. Legacy Decommission
- Remove legacy connector-owned protection policy/filter configuration after migration; retain deployment discovery limits as described above.
- Keep connector config compatibility as read-only shim during grace period.
- Migrate docs and UI terminology:
  - Connector -> Integration
  - Asset/Filter in connector -> Protected Scope in core

## 11. Acceptance Criteria (Done)
- All new scopes are core-managed.
- No-overlap enforcement active in production.
- Connectors no longer make policy decisions.
- Event-to-scope routing deterministic and observable.
