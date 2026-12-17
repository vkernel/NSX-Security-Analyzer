# Claude Code project handover

Updated 15 December 2026. Continue development of the Django NSX Security Analyzer
workspace from the same checkout. The latest application work makes NSX deletion
faster and more reliable (shared live scan per run, in-request dependency order,
paced reads, "Not attempted" for time limits) and hardens collection (publication
time reserve, 429/transport retries, single backoff per burst), followed by
interface clean-up, a task-based in-app user guide, live collection progress
counts and corrected GitHub documentation, then publication before indexing,
warm-start pacing, restructured guides and the coss ui visual language (tokens in
`design-system.css`, component layer in `coss.css`; see docs/ui-patterns.md). That
application build is published;
verification of the user's running deployment is the next operational check if
requested. The remaining review backlog is listed under "Suggested next actions".

## First session

1. Read [project guidance](../CLAUDE.md), [contributor setup](../CONTRIBUTING.md)
   and [architecture](architecture.md). Inspect the current branch and working tree.
2. Review `git log -8 --oneline` and the difference from the application baseline
   below. Documentation commits can be newer than the published runtime image.
3. Read ignored `CLAUDE.local.md`, if present, for this machine's existing isolated
   containers and temporary tools. Keep those local details private.
4. State the current state and the next concrete action. Continue the user's
   new request; the suggestions below are not unfinished implementation tasks.

## Published application baseline

| Item | Value |
| --- | --- |
| Repository | [vkernel/NSX-Security-Analyzer](https://github.com/vkernel/NSX-Security-Analyzer) |
| Branch | `development` |
| Application commit | `29bc61f16f4a6ada9fcf5ab51d94dbf81cd8f645` |
| Application version | `0.5.3`; inspect the build revision as well as the version |
| Mutable image | `vkernel/nsx-security-analyzer:development` |
| Pinned image | `vkernel/nsx-security-analyzer:development-29bc61f` |
| Published image digest | `sha256:5b419fed2ec0785596d4668ccdb94baf47f4241d07b28f7e5c1733cabe943760` |
| Platforms | `linux/amd64` and `linux/arm64` |
| Latest migration | `0073_approvalrule_batch_approval` |

These publication results were verified on 17 December 2026 (build date
`2026-12-17T15:01:40Z`). Recheck mutable tags
and the remote branch before a later publication. The handover documentation is
published separately from the application image. The running cluster's revision
and migration state must be inspected before claiming that a rollout is complete.

## Architecture and code map

The web process reads prepared PostgreSQL snapshot data and handles user actions.
The collector saves inventory and evidence; the scheduler queues scheduled work.
Plain JavaScript and Django templates implement the UI. This is not a React app.
Application work belongs in this checkout; standalone synchronization scripts in a
user's Downloads directory are not the web application's collector.

| Area | Entry points |
| --- | --- |
| Collection and pacing | `webapp/inventory/collector.py`, `request_pacing.py`, `member_collection_budget.py` |
| Direct VM associations | `webapp/inventory/vm_associations.py`, `resolved_membership.py` |
| VM interface attachments | `webapp/inventory/network_membership.py` |
| Saved VM addresses and IP matches | `webapp/inventory/vm_addresses.py`, `ip_references.py` |
| Saved VM and firewall references | `webapp/inventory/vm_relationships.py`, `confirmed_references.py`, `firewall_reference_context.py` |
| Current cached observations | `webapp/inventory/current_membership.py`, `group_membership_paging.py` |
| Group, service and tag references | `webapp/inventory/object_references.py`, `tag_relationships.py` |
| Prepared snapshot browsing | `webapp/inventory/snapshot_index.py`, `report_views.py` |
| Shared evidence drawers | `webapp/static/evidence.js`, `report-data.js`, `application.js`, `workspace-panels.css` |
| Export service and formats | `webapp/inventory/reference_exports.py`, `reference_export_data.py`, `reference_export_formats.py` |
| Export dialog | `webapp/static/reference-exports.js` |
| Naming assessments | `webapp/inventory/naming.py`, `naming_views.py`, `naming_forms.py`, `naming_catalog.py` |
| Finding reviews and My work | `webapp/inventory/history_views.py`, `finding_workflow.py`, `findings.py` |
| Workers and migrations | `webapp/inventory/management/commands/audit_worker.py`, `worker_lanes.py`, `models.py`, `migrations/` |

The supervisor has six independently leased lanes: `collection`, `recalculation`,
`comparison`, `deletion_preview`, `deletion_execution` and `exports`. Their shared
PostgreSQL advisory-lock namespace also contains claim and manager locks: check
all usages before adding a lock ID. Do not reuse a claim lock as a lifetime lease.
Subprocesses still share container CPU, memory and database resources.

## Product decisions to preserve

### Membership and firewall references

The user reported inflated tag-based VM group counts, missing saved memberships,
segment groups with zero direct VM members, missing firewall references through
segment attachments, and missing runtime VM addresses. Treat those as important
regression scenarios, not evidence that the current build has been verified in
production.

Direct VM membership comes from NSX VM/group associations. Segment-based groups
can have zero direct VM members while their effective member ports are attached
to VMs. Attachment links require exact saved VM/VIF/port/segment identities;
matching a segment name or tag is insufficient. Parent-group links must respect
authoritative effective-port evidence rather than inventing parent membership
from arbitrary child definitions.

IP/subnet references use saved runtime VM addresses and supported saved group IP
definitions. They are labelled configuration matches, not confirmed membership,
live address evidence or effective policy. Shared/ambiguous addresses and missing
coverage retain uncertainty. Names and tag values are not address evidence.

Current checks are cached separately. The historical snapshot must remain
unchanged, with its original collection times. Complete-empty direct membership
must not erase a separately verified saved attachment. Retain identity validation,
project/scope separation, pagination checks, partial positives and excluded fields.

### Workspace redesign (published in `development-e7f1f13`)

The accepted redesign is being implemented screen by screen; see
[UI patterns](ui-patterns.md) for each pattern. Done so far: grouped sidebar with
collapsible rail, flyouts, command palette (`api/search/`, saved snapshot names
only, never NSX) and breadcrumb (`nav-shell.js`, `nav-shell.css`); Overview KPI
tiles and finding qualification; Reviews list with a server-rendered side panel
(`reviews_region.html`, `reviews.js`); Inventory overview summary from saved
projections only (`overview_summary.py`); Groups/VMs docking the shared evidence
drawer beside the list on wide screens (`inventory-dock.js`); report views as
chip links; Firewall Rules and Policies in NSX order with a policy panel
(`rule-order.js`, `rule_order.py`, `policy_order.py`); a page per collection
with a result view once completed (`collection_detail.py`); the docked evidence panel has Docked, Wide and Full
screen widths, rule cards when narrow, a resize handle and an Open in new tab link; reference exports let users choose
categories and columns (`reference_export_columns.py`, evidence basis always
included) with per-category CSV (ZIP), Excel, PDF, HTML, JSON and YAML; deletion requests
with a stage title and step cards (presentation only); Services and Tags & scopes
overviews (`catalog-views.js`, `catalog_views.py`); a References page under
Firewall (`object-references.js`); Segmentation application cards and Naming
outcome cards; Get started and Notifications pages; a centered sign-in card. New snapshots record a VM count in `Snapshot.summary['vms']`; older
ones show it as not recorded. `load_demo_data` builds synthetic environments by
running the real collector against an in-process fake NSX on `*.example.invalid`.
All designed screens are built or covered (My work by the Reviews queues,
Preferences by Personal settings); the Rule proposal page shows the proposed rule
and notes. Not built: the Naming name-component side panel and a service
"duplicate of" observation. Group list count columns (direct VMs, interfaces,
IP matches, rules) need collection-time projections and are not built.

### Interface and review workflow

The evidence drawer uses shared table-based references for VMs, groups and
services, including navigation from one referenced object to another. Firewall
reference tables widen the drawer and show Category, Name (with the rule
sequence), ID, Sources, Destinations, Services, Context profiles (only when the
snapshot uses them), Applied to, Action, State, Matched in and Reason / limits.
Rows follow configured NSX order before paging: category (Ethernet, Emergency,
Infrastructure, Environment, Application, then unknown), policy sequence, rule
sequence. Category and policy heading rows carry totals across all pages and
repeat as "continued" on later pages. Missing sequences sort last and show
"Order not recorded". This is configured order, not an effective-policy verdict.
Matched objects are marked in place; negated fields show NOT; a policy-level
Applied To is labelled "From policy". A policy's Applied To selects every rule in
that policy: VM and group references include those rules (read from saved rule
configuration, so existing snapshots benefit) with "Applied to (policy)" in
Matched in. Tag references gain them from new collections only, because tag
firewall edges are prepared at collection time. Tag firewall tables show one row
per rule; a rule reached through several tag-using groups lists every group and
both tag uses (condition and/or group assignment). Exports use the same order and start
with Rule category, adding Policy sequence and Rule sequence columns. Avoid restoring nested collapsible
lists, character-by-character path wrapping or large repeated notices.

VM References contains groups, saved network links, firewall rules and IP/subnet
matches. Assigned tags are metadata; do not reintroduce tag candidates as confirmed
VM memberships or tag-based firewall rules. Collection messages should say
"collection", not "audit", in the product UI even where internal class names retain
legacy terminology.

Finding reviews are the shared review workflow; My work is a scoped work queue.
Keep consistent actions and links rather than creating two competing review
systems. See [the review workflow](finding-review-workflow.md),
[history and reviews](history-and-review.md), [naming policies](naming-policies.md)
and [the UX implementation record](design/production-ux-implementation-2026-11-03.md).
That dated UX record contains earlier states; current code and tests take priority
when later changes supersede an older description.

### Reference exports

The latest feature supports CSV, PDF, JSON, YAML and standalone HTML for VMs,
groups, custom services, tags and scopes. It includes all retained pages in the
selected category or all categories. Current direct observations, when selected,
are frozen from the local cache at request time. No export may initiate NSX calls.

Preserve per-category coverage, source labels and timestamps; an empty export is
not proof of complete collection or non-use. Downloads belong to the requesting
user, expire after 24 hours and have explicit size, queue and storage limits.
Artifacts are compressed in PostgreSQL. The export lane has a five-minute process
deadline and its own heartbeat. Read [reference exports](reference-exports.md)
before changing format schemas, job lifecycle or deployment requirements.

### Collection reliability (published in `development-2e470ec`)

Migration `0070` adds `AuditJob.not_before`, `retry_of` and `worker_slot`.
Collection lanes `collection`, `collection_2`…`collection_4` each hold their own
advisory lock (IDs 781249311 and 781249331–333); `NSX_COLLECTION_SLOTS` (default 1)
chooses how many run. A lane that takes its lock fails collections still running
for its slot (`WORKER_ORPHANED`). `services.failure_code` classifies failures by
exception type and HTTP status; `schedule_retry` queues one delayed retry for
temporary codes only. Reference-search gaps publish with `search_coverage.failed`
and unknown usage instead of failing the collection; unused findings pause.
The network phase starts once search and membership finish (`OVERLAP_NETWORK_PHASE`)
and must reuse the same VM records saved in `tags.virtual_machines`, because it
adds interface details to them. Two bulk counter probes run only with eight or more
counter workers. `summary.performance` feeds the staff-only performance trend.
Tests: `inventory.test_collection_resilience` and `test_collector.py`.

### Firewall Summary (published in `development-457a760`)

`collector.dfw_figures` computes the Firewall Summary figures (version 1). Publication
saves them in `summary.firewall`; `firewall_overview.py` reads that key, or for older
snapshots computes the same figures once from the saved `dfw` index rows and the
`summary.evidence_coverage` key (cached per process). The snapshot page must never
read report JSON (`test_snapshot_index` enforces this). `firewall_overview_summary.html` is a `<template>` that
`application.js` swaps into `#dfw-overview`, replacing the legacy report HTML (still
generated by `collector.dfw_overview` for the stored report). The segmentation figure
stays a rule configuration proxy: Not assessed for testing or incomplete evidence,
N/A without enabled ALLOW rules. Tests: `inventory.test_firewall_overview`.

### Drawer design (published in `development-937fe7f`)

`application.js` builds every evidence drawer's Summary in one place
(`evidenceSummary`, `ruleCards`, `summaryCards`): state badges, the per-kind
membership strip (unknown shows a dash, never zero), count tiles and cards.
Rule fields mark excluded Source/Destination with NOT and a policy Applied To
with From policy. Drawer styles live at the end of `content.css`, scoped to
`#detail-body` and `.rule-evidence-drawer`. The segmentation scope check and
drawer share `workload_rules.effective_scope` (policy Applied To other than ANY
takes precedence). Tests: `tests-js/evidence-summary.test.cjs` and
`inventory.test_workload_rules`.

### Antrea and Kubernetes groups (published in `development-4a9dd58`)

`collector.container_group` returns `antrea` (Group Type Antrea) or `kubernetes` (own
expression uses Pod, Namespace, Service, Cluster or Kubernetes*/Antrea* member types).
`membership()` probes `<group>/members/pods` (page size 1000) first for those groups:
pods found → `nonempty`; empty, 404 or 403 change nothing, so the Antrea limitation keeps
them `not_supported` and `check_membership` adds `CONTAINER_NOTE`. `resolved_membership`
saves a `pods` endpoint (reusing the probe page; Antrea groups mark VM/port/segment lists
not applicable), `group_memberships.read` serves `section=pods`, rows carry
`container_membership`, and the list, index columns and drawer show the Antrea/Kubernetes
tag and "Container membership not checked". NSX computes Antrea effective members only
for groups used in DFW rules, so an empty pod list is never negative evidence. The demo
Production NSX has `PRD-K8S-PORTAL` (2 pods) and `PRD-K8S-BATCH` (none). Tests:
`test_container_membership`, `test_demo_data`, `tests-js/evidence-summary` and
`evidence-tables`.

Fix published in `development-218eff4`: a live NSX returned the documented nested pod
page (`results[] -> cluster[] -> namespaces[] -> pods[] {display_name, id, path}`), and
4a9dd58 read each cluster record as a pod ("Member has no stable identity").
`resolved_membership.pod_records` now flattens nested pages (also the API example's
`{cluster_id, pods[]}` and flat records), adds namespace/cluster context, and qualifies
pod identities as `cluster/namespace/pod` unless a path exists. A pods `result_count`
counts cluster records, so it is used only for completeness and not saved as
`reported_count`. The `membership()` probe counts actual pods only. The demo transport
returns the nested shape. Open check: confirm against a live manager after publication.

### No new hits (published in `development-fc9bcb8`)

`collector.retain_counter_trend` (called from `retain_hit_history`) compares the
current rule counters with the previous full collection via `counter_values` /
`counter_change` and saves `hit_trend`, `counters_unchanged_since` and
`last_increase_observation`; `previous_evidence.RULE_FIELDS` now keeps
`statistics` and `configuration_fingerprint` for this. Finding kind `stale_hits`
("No new hits") is registered in findings, observation (fresh unchanged counters
per collection; `increased` clears), finding_workflow, approval evidence/live
checks, deletion (`counter_change` of approved evidence vs live must be
`unchanged`), reviews, approval modes and evidence coverage.
`FindingPolicy.stale_hits_days` (migration 0071, default 90). Recalculation
replays only collections that saved `hit_trend`; there is no backfill. UI: Rules →
No new hits panel (`stale-hit-rules`), badge and list text, drawer counter card
lines, firewall overview card (only for snapshots with trends), and
`history.analyze` statuses `stale` / `stale_limited` with `increases` and
`last_increase`. Demo: production "Jump hosts SSH to servers" counters freeze after
the second collection. Tests: `test_counter_trend`, `test_demo_data`,
`tests-js/evidence-summary`.

### Approval rules (published in `development-8f0ed5a`)

`models.ApprovalRule` (migration 0072) holds attribute rules: `applies_to`
(groups/rules/policies), JSON lists `finding_kinds`, `membership_types`, `actions`,
`categories`, `vdi_policy_ids`, choices `usage`, `vdi_match`, `applied_to`, plus
`required_approvals` and `execution_mode`. `approval_modes.decide` evaluates enabled
rules against saved finding evidence (cached per settings object via
`active_rules`); a missing value never matches; strictest match wins, otherwise the
category override/default (`fallback`). `required(kind, policy, evidence, env)` is
used at finding creation, recalculation, assignment/reopen, the finding page and
`apply_approval_policy` (which now loads evidence only when rules exist). Rule-only
safety (`rule_floor` / `finding_floor`): first owner approval records a stricter rule,
`findings.synchronize` invalidates second-review/ready findings whose rule floor rose,
and `deletion.approvals_valid` blocks; default/category changes deliberately keep their
assignment/reopen/save timing (see `test_finding_workflow`). Reference cleanup
`requirement(finding, plan)` adds `cleanup_requirement` over edited rules (finding
type ignored, stricter); `execution_policy.eligible_ids` intersects rule execution
modes. Saving a VDI policy re-applies approvals when a rule uses `vdi_match`. UI:
rules list on `review_approvals.html`, editor `approval_rule.html` with
`rule_preview`, `static/approval-rules.js` (scope switching clears hidden choices),
deciding rule link and outdated notice on the finding page. Audited via
`audit_signals`. Tests: `test_approval_rules`, `tests-js/approval-rules`.

### Finding page group members (published in `development-29bc61f`)

`inventory/membership_insight.py` reads saved evidence only: `members(row)` lists
`resolved_membership.endpoints` categories (not-applicable ones dropped; counts only
for `complete`/`configured`, otherwise "at least N" or the status), `summary(evidence,
expression)` describes the definition (flattens `NestedExpression`), `tag_conditions(
snapshot_id, expression)` counts saved VMs (`view='vms'`, `data.tags`) per VM Tag
condition using `collector.tag_condition_parts`/`tag_matches` (EQUALS, CONTAINS,
STARTSWITH, ENDSWITH; other operators "Not evaluated"); the combined count is only
computed for AND-only, tag-only definitions without static members. These are
diagnostic counts, never membership. `approval_evidence.saved` adds the Definition
fact, member counts, remote member sections and `membership`; new view
`approval_evidence.members` (`finding-members`) pages/searches the saved list.
`approval_live.member_diff` compares live member reads with the saved list by
`resolved_membership.member_record` identity when it was complete, stores
`result['member_diff']` and lists changes first (`_change` added/removed).
`static/approval-evidence.js` adds the Saved / Current (live) switch (skipped for stale
checks). Tests: `test_membership_insight`, `tests-js/finding-members`.

### Batch review (published in `development-53a3bd9`)

`inventory/batch_review.py`: bulk actions `approve` / `reject` on findings
(`bulk_actions.ACTIONS['findings']`) route to `batch_review.review`. `eligibility`
mirrors `decide` reviewer rules plus readiness (`blocked`/`manual` skipped) and
`approval_modes.batch_blockers` (rules with `ApprovalRule.batch_approval=False`,
migration 0073). Confirmation re-locks Environment then Finding
(`select_for_update(of=('self',))`; the nullable owner join cannot be locked in
PostgreSQL), checks the revision and eligibility again, then calls
`finding_workflow.decide(..., batch={'id','size','action'})`, which stores `batch` on
the approval decision and event details; `finding.batch_decision` audit event per
batch. `compare` splits saved-evidence facts into shared values and differing columns
(majority vs outliers). Reviews `row.can_decide` adds `approve reject` to
`data-bulk-allowed`; `reviews.similar_key/parse_similar/apply_similar/similar_groups`
provide `?similar=<env>:<kind>[:<VDI policy name>]` (groups of 2+, top 8, capped scan of
5,000 rows, skipped for review navigation). Finding page: similar link and batch note.
Tests: `test_batch_review`.

### DFW exclusion list (published in `development-4a9dd58`)

`collector.read_exclusion_list` reads `/infra/settings/firewall/security/exclude-list`
inside `read_dfw` and saves `dfw.exclusion_list` (`status` complete, not_found,
access_denied or unavailable; `members`; per-member `groups` with saved membership and
direct VM identities). A complete list is fed to `collect_references` as a
`PolicyExcludeList` resource, so members are referenced by the list path (labelled
via `reference_details`). Unreadable lists make unreferenced groups `unknown`. Members
get the `EXCLUSION_REASON` audit exclusion and note (membership is still collected);
`observation.absent` clears their open findings with an explicit reason.
`deletion.validate_live` reads the list fresh for every group and blocks members or an
unreadable list, even with reference cleanup. `dfw_figures` adds `exclusion` (unique
VMs; unknown stays `None`); `firewall_overview.exclusion_view` renders the card and
table. Settings references are not openable objects (`navigable: false`). The demo
NSX serves an empty `Excluded_VMS` placeholder and, in Production, backup appliances.
Tests: `test_collector.py` (exclusion), `inventory.test_deletion`,
`test_firewall_overview`, `test_observation`, `test_object_references` and
`tests-js/object-references.test.cjs`.

### Review queue continuation (published in `development-e0e1635`)

After a decision in `finding_detail`, `review_navigation.after_decision` uses the
neighbours captured before `decide` (`neighbours`, shared with Previous/Next).
Approve, reject and unassign continue with the task that followed the finding in
the originating queue when the decision removed it from that list; the original
return URL (and page) is kept, because the next task takes the finding's place.
The last task returns to the queue with a remaining count. Assign, reopen and any
decision that keeps the finding listed stay on the finding. `workspace-panels.js`
refreshes `#review-results` when the record panel closes, and closes the panel
(keeping the page notice) when a decision returns to the review board. Tests:
`inventory.test_reviews_workspace` and `tests-js/workspace-panels.test.cjs`.

## Verification baseline

The published application baseline (`29bc61f`) passed 1,163 Django tests,
153 JavaScript tests and 117 offline collector tests on PostgreSQL 17 on
17 December 2026. Both platform images, run by digest as the non-root user against
separate empty databases, reported the build revision and date, ran fresh
migrations to `0073`, passed the system check, evaluated the definition summary and
tag-condition matching, resolved the `finding-members` URL, and contained the updated
evidence script and no `.env` file. The previous published baseline (`53a3bd9`)
passed 1,155 Django tests the same day. The previous published baseline (`8f0ed5a`) passed 1,144 Django tests the same day.
The previous published baseline (`fc9bcb8`) passed 1,129 Django tests and
148 JavaScript tests the same day. The previous published baseline
(`218eff4`) passed 1,117 Django tests and 147 JavaScript tests the same day.
The previous published baseline (`e0e1635`) passed 1,099 Django tests and
144 JavaScript tests on 15 December 2026. Before that (`937fe7f`) passed 1,095 Django tests and
142 JavaScript tests on 17 November 2026; the offline collector tests (113, 9
skipped) last ran on `457a760` and the collector is unchanged since. Both registry platforms ran by digest against separate empty databases:
non-root user, build revision and date, fresh migrations to `0070`, system check
and static assets passed. The collection-slot work (`2e470ec`) also passed a
live PostgreSQL check with two slots: a worker killed with SIGKILL mid-collection
left the job running, and restarting the lane failed it as `WORKER_ORPHANED` with
exactly one queued retry. `test_workload_rules` failed once in
an earlier full run and passed alone and in the next full run; treat it as
order-sensitive until investigated. The
table below records the earlier 13 November baseline checks.

| Check | Result |
| --- | --- |
| Django inventory tests on isolated PostgreSQL | 1,025 passed |
| JavaScript tests | 114 passed |
| Offline collector tests | 113 run; successful result |
| Browser export acceptance | 1,001 synthetic firewall references, all five formats, no export-triggered NSX requests (11 November); 13 November: synthetic VM/group/tag/custom-service exports through the worker lane in NSX order |
| UI and PDF review | Light/dark, mobile, keyboard focus/return, 44-page landscape PDF with final rule present; 13 November: firewall drawers (VM, group, tag, custom service) and PDF header wrapping |
| Image checks on both CPU architectures | Registry images pulled by digest: non-root execution, build revision, fresh migrations, assets, export lane/heartbeat and all renderers passed |

Use [the committed synthetic acceptance record](performance/reference-exports-2026-11-11.json)
for browser measurements. Its earlier full-suite count predates the final
publication rerun of 987 tests. These are synthetic checks, not production
collection-time guarantees. No production acceptance check is claimed.

After configuring a disposable PostgreSQL test environment as described in
[Contributing](../CONTRIBUTING.md), run from the repository root:

```sh
python -m unittest discover -s . -p test_collector.py
python webapp/manage.py test inventory --noinput
python webapp/manage.py check
python webapp/manage.py makemigrations --check --dry-run
python webapp/manage.py collectstatic --noinput
```

Run the separate Node suite using the instructions in
[JavaScript validation](../CONTRIBUTING.md#javascript-validation). Django/JSONB and
concurrency behavior requires PostgreSQL; a SQLite smoke test is not a substitute.
Useful focused tests include `test_vm_associations`, `test_network_membership`,
`test_resolved_membership`, `test_vm_addresses`, `test_ip_references`,
`test_vm_relationships`, `test_naming_consistency`, `test_reference_exports` and
`test_worker_lanes`, all under `inventory`.

For UI changes, exercise a different object's drawer and Back navigation, not only
an isolated renderer. Use synthetic fixtures; do not request real VM names,
snapshots or credentials to establish correctness.

## Deployment and publication

Use [operations](operations.md), [Docker installation](docker-hub.md) and
[Kubernetes installation](../deploy/kubernetes/README.md). Apply migrations with
matching web, worker, scheduler and migration-job images. Release installation
manifests can still default to `0.5.3`; explicitly select a development tag when
validating development features.

Migration `0069` creates the export job table. An installation that starts explicit
worker lanes must add `exports`; the default supervisor already includes it.
Check its heartbeat after upgrading. Existing snapshots can be exported without
collecting again, subject to the evidence actually retained in those snapshots.

Migration `0063` builds projection indexes concurrently and includes progress
logging/recovery checks. Prior builds encountered existing index relations and
long WAL/index work. The native Kubernetes migration Job currently allows
`activeDeadlineSeconds: 3600`. Inspect database progress and blocking before
changing deadlines, cancelling index work or faking a migration. A previous
successful upgrade does not establish every later installation's migration state.

For another application publication, use a clean committed checkout, full
`APP_REVISION`, UTC `APP_BUILD_DATE` and a unique development image tag. Test the
actual built images, inspect both registry platforms, then update `development`.
Do not overwrite stable release tags or imply that publishing deployed a cluster.
This handover updates GitHub documentation and does not rebuild the runtime image.

## Suggested next actions

1. If the user wants deployment acceptance, verify the selected image revision on
   every component, migration `0069`, worker heartbeat and an export from an
   existing snapshot. Confirm with a read-only NSX policy read that security
   policies return `scope` (Applied To) and how whole-DFW is represented. Prefer read-only checks; ask for missing access only when
   necessary, and use synthetic data for reproduction.
2. Keep a synthetic regression case for every membership/address/reference issue.
   Measure request counts and phase times before optimizing collection. Preserve
   coverage and identity checks when reducing API work.
3. Extend synthetic export tests for unusually long names, dense provenance,
   incomplete evidence, missing cache observations and large files before raising
   limits. Preserve the existing owner, expiry and format contracts.
4. Keep shared drawer/table components consistent across object navigation. Treat
   obsolete mockups and dated screenshots as historical design references.
5. Add the separate JavaScript suite to GitHub Actions as a scoped follow-up task.
   The current workflow installs Node for collector checks but does not run
   `webapp/tests-js/*.test.cjs`; those 114 checks currently need a separate run.
6. Open review backlog from 13 November 2026. P2 items done on development: UI
   caveats and "audit" wording, Reviews terminology, task-based in-app help
   (`feature_guide()` in `collector.py`), GitHub doc corrections and live collection
   progress counts. Also done: restructured `finding-review-workflow.md` and
   `collection-performance.md`; browsing index built after publication (status
   `indexing`, background rebuild on failure); warm-start pacing; parallel VIF read;
   chart colour tokens; more pages on the shared page header. Still open: measure
   real phase times before moving the whole network phase earlier; unify the two
   reference passes in collection; the remaining hand-written page headings and
   empty states. The standalone report shell in `collector.py` is not dead code: the
   workspace splits it into fragments. Earlier P3 notes for reference — warm-start pacing, collection CPU clean-ups, shared page header/empty
   state components, theme tokens for chart colours and removal of the dead
   standalone report code.
7. Update this baseline when significant code or publication state changes. Track
   new work as separate scoped tasks rather than assuming old chat proposals are
   still outstanding.

## Starting prompt for Claude Code

```text
Read CLAUDE.md and docs/claude-code-handover.md, then CLAUDE.local.md if it exists.
Check the current branch and working tree, and identify changes since application
build 5bf667c. Preserve unrelated edits and use synthetic data for verification.
Summarize the current implementation and proposed next steps, then continue with
my next task. Do not publish an image or change a deployment unless I request it.
```

The root entry point follows [Claude Code's project memory guidance](https://code.claude.com/docs/en/memory).
The project's shared guidance stays short; machine-specific context belongs in
ignored `CLAUDE.local.md` rather than a copied chat transcript or credential files.
