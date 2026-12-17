# Changelog

## Unreleased

- Group members on finding pages: unused and empty-group findings now show who is in the group, not only the criteria. **Resolved member counts** lists the saved members per category (for example "VMs 29 · IP addresses not collected"); partial lists read "at least N" and uncollected categories are never shown as 0. New tabs (**VM members**, **IP members**, **Port members**, **Segment members**, **Pod members**, only for categories that apply) page and search the members saved by the collection without contacting NSX. After **Verify current state**, these tabs offer **Saved / Current (live)**; the live list puts members added or removed since the collection first and marks them, when the saved list was complete. A **Definition** line summarises the criteria (for example "Dynamic · 3 conditions on tags for VirtualMachine combined with AND · no static members"). For VM tag conditions, **VM tag conditions in the saved inventory** shows how many VMs in the collection carry each tag and, for AND-only tag definitions, how many carry all of them, so a condition that matches no VM stands out. These VMs are labelled as not group members. No migration.
- Batch review: in Reviews, select findings and choose **Approve selected** or **Reject selected**. A batch page lists the facts all selected findings share (type, stage, approval mode, membership, usage, references, or rule action, category and Applied To) and highlights values that differ from most of the selection. One reason and the confirmation "I reviewed the evidence of all N findings" are required. Each finding is still decided separately with the single-review checks: unchanged since selection, owner-only first decision, a different reviewer for the second approval, current evidence, and approval rules. Findings that need manual dependency verification, have blocked evidence, or match an approval rule with **Allow batch approval** turned off are listed as skipped and stay unchanged. Each decision and event records the batch ID and size; the finding page shows "Approved in a batch of N findings" and an audit event summarises the batch. Approval never deletes anything: NSX deletion keeps its own preview and live revalidation. **Similar findings** on Reviews groups findings with the same type and environment (and VDI policy) so a group can be selected together; the finding page links to its similar findings. Up to 100 findings per batch (one page). Migration 0073 adds Allow batch approval (on by default) to approval rules.
- Approval rules: under Administration → Review approvals, administrators can set the approval mode by object details. A rule applies to groups, firewall rules or firewall policies and can match the finding type, group membership type (static, dynamic, mixed or nested, Antrea/Kubernetes), whether firewall rules use the group, VDI (expected transient emptiness) policies, rule action, policy category and Applied To. It sets single approval or four-eyes and, optionally, who can confirm execution. Rules take precedence over the category overrides and the default; when several match, the strictest applies. Rules read saved evidence only. The editor previews how many open findings match and which reviews restart; saving or deleting a rule restarts open reviews whose approval count changes. Finding pages name the deciding rule. A rule that becomes stricter is applied to reviews in progress: the first approval records it, the next collection restarts affected second-approval and ready reviews, and NSX deletion is blocked until the review meets it. Reference cleanup requires the strictest mode of the group and every edited rule. Rule changes are audited. Migration 0072 adds the rules; there are none after upgrade, so nothing changes until a rule is added.
- No new hits: NSX rule counters are cumulative, so a rule hit long ago kept showing "Traffic recorded". Each full collection now compares every enabled rule's counters (hits, packets, bytes, sessions per enforcement point) with the previous full collection. Positive counters that did not increase are marked **No new hits** in the rules list, the drawer (with "Counters unchanged since" and "Last counter increase"), the firewall overview and a new Rules → No new hits view. A new review finding, **No new hits**, follows the same observation, approval and live revalidation workflow as zero-hit rules, with its own waiting period (Firewall rules with no new hits, default 90 days). Before deletion, live counters must equal the approved counters; any increase, decrease (possible reset), changed enforcement point or unavailable read blocks deletion. Firewall activity over time adds No new hits and No new hits · limited coverage statuses from saved snapshots, and "Traffic recorded" there is now "New hits recorded". Comparison starts with the first collection after upgrade; earlier snapshots are not used for findings. Migration 0071 adds the waiting period.
- Antrea and Kubernetes groups: groups with Group Type Antrea, or with Pod, Namespace, Service, Cluster or Kubernetes/Antrea member types, are marked as container groups. Collection reads their pod members once (`<group>/members/pods`, read-only). Pods found make the group **Has members**; an empty or unavailable pod list never makes it empty, because NSX computes Antrea effective members only for groups used in distributed firewall rules. Such groups show **Container membership not checked** instead of "Not supported", are never empty-group candidates, and are tagged **Antrea** or **Kubernetes** in the groups list (filter the Type column or search "Antrea"). The drawer's Members tab opens with a Pods list (pod, namespace, cluster) and a note that the VM, IP, port and segment lists do not show emptiness; for Antrea groups those lists are marked not applicable. Membership that is not supported for other reasons now reads "Not checked". Earlier snapshots keep their saved evidence. No migration.
- Fixed: pod member reads failed with "Member has no stable identity" because NSX nests pods under cluster and namespace records. Pods are now read from that nested response with their namespace and cluster; a cluster record without pods no longer counts as a member.

- DFW exclusion list: each collection reads the distributed firewall exclusion list (`/infra/settings/firewall/security/exclude-list`, one read-only request). Groups on the list are referenced by **Distributed Firewall › Settings › Exclusion List**, are no longer unused or empty-group candidates (an empty exclusion group means no workloads are excluded), keep their membership and show "Excluded from findings" with a note. Open findings for them clear with that reason on the next collection. If the list cannot be read, groups without another reference get unknown usage instead of unused. Deletion reads the list live for every group and blocks a group that is on it, or when the list cannot be read; this application never changes the exclusion list. The Firewall Summary adds an **Excluded from DFW** card (unique directly associated VMs; unknown is never shown as zero) and a DFW exclusion list table. Earlier snapshots show "Not recorded". The service account needs read access to the exclusion list. No migration.

- Reviews: approving, rejecting or returning a finding opens the next task in the same queue (same filters and order) with the number left; the last task returns to the queue. Assigning and reopening stay on the finding. Closing the review panel refreshes the task list and counts, and a queue finished inside the panel closes it. No migration.

- Segmentation VM-to-VM rules: the Applied To scope check now follows NSX precedence. A policy Applied To other than ANY takes precedence over the rule's own, so a rule with Applied To ANY in a policy scoped to unrelated groups now shows "Scope requires manual assessment" instead of a potential scope match. The drawer and the CSV export use the same scope. Candidate and needs-assessment lists are otherwise unchanged; no migration.

- Object drawers (VMs, groups, services, tags, scopes, rules and policies) open with a redesigned Summary: status badges instead of stored values (Running, Drop, Enabled, Zero recorded hits, Usage unknown), an evidence strip that shows direct VM, interface and all saved group counts each with its own completeness (unknown shows a dash, never zero), count tiles, a Details card with Impact preview, and Review readiness and Notes cards. The title shows the object name and the context line starts with its type. Firewall rules get Rule fields (NOT on excluded Source/Destination, From policy when the policy's Applied To takes precedence, linked groups), Counters and Empty group references cards in place of the old "Counter & rule details" block. References and Members sections are cards with their status in the header and pagination as the footer, coverage notes fold into "About this evidence" at every width, Technical details opens with an Identity card, and History has an empty state. The Reviews panel shows days observed, observations and approvals as tiles and its facts as card rows. The segmentation (VM-to-VM rules) rule drawer uses the same header, tabs, badges and cards: a Rule card with direction and logging as labels and Applied to marked From policy when the policy's Applied To takes precedence, match explanations as cards and an empty History state. Presentation only; no NSX requests and no migration.

- Firewall Summary redesigned to match the Inventory overview: a coverage callout when firewall evidence is incomplete, one row of count cards (Policies, Rules, Recording traffic, Zero recorded hits, Unknown activity), a Segmentation indicator card with its calculation in "How this is calculated", a "Rules and policies to review" card with linked counts, Policy categories, Enabled rule actions and Changes since the previous snapshot. It is rendered from saved evidence when the page opens, so earlier snapshots get the new layout too; new snapshots save the figures in their summary. No NSX requests and no migration.

- The breadcrumb and sidebar selection follow the report page that is actually shown. Opening a page by an alias (such as `#inventory-overview`), a page without its own sidebar entry (Coverage & definitions, User guide, Groups & services) or an unknown link no longer leaves the previous page's breadcrumb, such as "Firewall / Summary" on the Inventory overview. No migration.

- Faster, more reliable collections. A worker that dies no longer blocks collections for about an hour: when a collection lane takes its lock, collections it left running are failed at once (`WORKER_ORPHANED`). Temporary failures (NSX 429/5xx, network timeouts and connection errors, database lock timeouts and deadlocks, stopped or orphaned workers) queue one automatic retry after `NSX_COLLECTION_RETRY_SECONDS` (default 900); authentication, TLS, deadline, testing, manual stops and paused environments never retry, and starting a collection by hand starts a waiting retry now. Reference-search gaps no longer fail the collection: the snapshot publishes with a coverage warning, unreferenced groups and services get unknown usage, and unused-object findings pause. `NSX_COLLECTION_SLOTS` (1–4, default 1) runs collections for different environments in parallel. Network member lists start once search and membership finish, overlapping the firewall counter tail, and two bulk counter probes may run at once when at least eight counter workers are available. Staff can open **Collection history → Performance trend** for the last 30 collections of an environment. Apply migration 0070.

- License: Apache License 2.0 with the Commons Clause License Condition v1.0. The software stays free to use, modify and share, but may not be sold, nor offered as a paid product or service whose value derives substantially from it. Releases published earlier remain available under Apache License 2.0.

- Redesigned workspace: grouped sidebar with search and breadcrumb; Overview, Reviews (list with detail panel), Inventory overview, Groups and VMs with a docked evidence panel (Docked, Wide and Full screen widths, rule cards when narrow, resize, Open in new tab), Firewall Rules and Policies in NSX order, a References page, Services and Tags & scopes overviews, a page per collection with a result view, step-by-step deletion requests, Segmentation application cards, Naming outcome cards, Get started and Notifications pages and a centered sign-in card. Snapshots now record a VM count in their summary. No migration.

- Reference exports: choose categories and columns per category (the evidence basis is always included), one table per category as CSV (ZIP), Excel, PDF, HTML, JSON or YAML, context in a separate about file or on every row, and optional raw evidence. Exports still read saved evidence only. No migration.

- New visual language based on coss ui: neutral light and dark tokens, a light navigation rail, outline default buttons with a neutral primary, 36px controls (44px on phones), framed cards with hairline borders and soft shadows, quiet table headers, segmented in-panel tabs and rounded drawers. Implemented as tokens plus a `coss.css` component layer; markup is unchanged. No migration.

- Collection publishes the snapshot and findings before building the browsing index; a failed, stopped or timed-out indexing step leaves the collection published and hands the index to the background rebuild, and the snapshot shows **Preparing browsing data** meanwhile. Collections against a manager that showed no throttling start at 75% of the previous run's settled request rate and concurrency. The VIF inventory is read alongside group member lists. Tag-condition matching does less repeated work. Usage-chart colours use theme tokens with dark-mode variants and at least 4:1 contrast. More pages use the shared page header. `finding-review-workflow.md` and `collection-performance.md` are restructured by task. No migration.

- Clearer interface and help: the in-app user guide is rewritten as 16 task-based topics (was 39 feature-history topics) covering membership evidence, firewall references, exports, reviews and deletion; operator internals moved to the documentation. Repeated "not effective policy" caveats are shown once per view; user-facing "audit" wording now says "collection" (audit history keeps its name); Reviews naming is consistent; review counts and status badges use readable labels. Collection progress shows live counts for VM associations, group checks and network member lists. GitHub documentation corrected (worker lanes, concurrency setting, roles, PostgreSQL test setup, documentation index, historical design records). No migration.

- Faster, more reliable NSX deletion: one live dependency scan per run, reused for up to 120 seconds (per-object identity, condition and pre-DELETE reads stay fresh); referencing objects in the same request are deleted first instead of blocking each other; objects verified absent earlier in the run are not counted as references; read-only verification requests are paced with bounded retries (DELETE/PUT never retried); unrelated republication of a finding no longer blocks a queued deletion; objects that cannot finish before the authorization or worker limit are marked **Not attempted** with **Preview remaining work**; armed automatic execution stops after two refreshes instead of looping; progress shows per-object timings and time remaining. No migration.

- More reliable collection: NSX retrieval stops early enough to save, index and publish the snapshot (reserve of 15% of the worker limit, 300–40%); HTTP 429 responses wait on the shared pacer without using retry attempts; connection resets and read timeouts are retried once; a burst of overload errors reduces concurrency once, and local time-budget errors no longer count as NSX overload. No migration.

- Firewall reference tables and exports show saved rule configuration in configured NSX order (category, policy sequence, rule sequence) with Category, Sources, Destinations, Services, Context profiles, Applied to, Action, State, Matched in and Reason columns; rules selected through a policy's Applied To are included; tag tables show one row per rule; exports add Rule category, Policy sequence and Rule sequence. No migration.

- Collect complete paginated segment, port and IP lists for network-based groups and link VMs through exact VIF ownership and Policy-port attachments. Keep direct VM membership separate from attached VMs, retain network provenance in VM/group drawers and saved firewall references, deduplicate related-group totals, and expose incomplete network coverage. Reuse mandatory member pages, existing port configuration and one inventory per relevant segment; bridge fabric VM IDs only when needed. Requires a fresh collection on the updated worker; no new migration.

- Save direct VM-to-group associations during collection instead of treating existence-probe samples as full saved membership. Share the exact saved edges across VM counts, group member lists and firewall references, including groups excluded from cleanup. Track completeness per VM; reuse positive associations to skip redundant group probes while retaining existing negative checks. Reuse the VM inventory, remove obsolete per-VM tag-candidate expansion, log association coverage/cost, and open complete saved VM references without a live NSX lookup. Existing snapshots require a fresh collection to obtain missing historical evidence; this collection fix adds no migration. Request savings depend on VM/group distribution.

- Load live group VM members progressively in 100-member NSX batches and 25-row UI pages. Keep stable session positions, reuse loaded pages, display loaded/reported totals, and require a verified complete traversal before retiring old memberships. Scope server-side cursors to the environment, group, snapshot and refresh session; reject expired/superseded/changed continuations and preserve loaded rows on retries. Direct VM association lookups and collection are unchanged. Apply additive cache migration 0066.

- Show cached positive VM memberships immediately while stale/incomplete observations refresh in the background. Retain stale labels, timestamps, partial coverage and failure messages. Reuse the first page returned by explicit group refresh and skip member counts/page loading when returning firewall references. Collection behavior and snapshot evidence are unchanged.

- Use collection wording for queued confirmations, running status, notifications, progress, stop messages and environment history. Display Collecting and Waiting to start consistently, including retained queued jobs, without changing database states or queue behavior.

- Simplify VM References to confirmed Groups and Firewall rules. Move assigned tags into Summary and remove the VM Members, Tag references and Tag-based rules tabs. Lazily refresh missing/stale current membership when an operator opens References, reuse fresh cache, retain explicit Refresh and separate historical snapshot evidence, and distinguish unknown membership from a complete empty result. Main collection adds no requests; no new migration beyond 0065.

- Replace budget-limited browsing scans during collection with explicit, cached VM-to-group association checks. Share current relationships across VM/group drawers with per-owner completeness, timestamps, source-preserving navigation, pagination and separate immutable snapshot evidence. Label partial counts and tag possibilities clearly; use confirmed memberships for VM firewall references. Add a separate collection-aware cache-warming command. Apply additive migration 0065; detailed browsing adds no NSX requests to the main collection.

- Reduce collection overhead from saved member lists: share initial pages with mandatory membership checks, reuse continuations, prune only simple known member types, and bound optional detail reads independently. Label explicit IP definitions as configured entries. Separate probe/page latency baselines and log member detail budgets, endpoint timings and concurrency changes. Default detail limits are 300 seconds/2,000 requests per collection and 5 seconds/8 requests per group; mandatory checks and the overall deadline remain unchanged. No migration required.

- Save paginated resolved group member identities and use the same evidence for VM → Groups and Group → Members. Separate resolved membership from tag-condition references, show partial/unavailable/not-collected coverage, retain IP/port/segment categories, and use shared lazy member tables. Keep group detail responses small and support current VM drawers when following member links. Older snapshots need a new collection for member evidence; no schema migration is required.

- Use the same rich firewall-reference table and automatic width for group/service drawers reached from VM/tag references or direct inventory selection. Keep parent/non-rule references under Other objects, preserve Back/page state, and fix loading when a saved renderer reopens a remembered References tab. Add bounded same-snapshot object reference pages without migration or reindexing.

- Expand VM/tag firewall-reference drawers automatically and restore their reading width on other views or Back. Add shared Type, Category, Policy, Rule, ID, Seq, Action, State, matched field/group and reason columns using bounded same-snapshot DFW context. Preserve unknown/nested evidence, labelled colors, inspection and pagination. Existing snapshots benefit without migration or reindexing.

- Replace nested VM reference disclosures with shared category tables across VM, tag and scope drawers, and apply the same table surface to retained group/service references. Show configured rule actions and recorded states with labelled theme-aware colors; inspect services and group provenance in tables with Back/page/focus preservation. Keep lazy 25-row loading and fetch compact rule metadata in one bounded page query. No migration required.

- Add automatic static-subnet naming with Exactly one explicit subnet and Explicit single subnet. Canonicalize IPv4/IPv6 CIDRs to network_prefix, keep /32 and /128 under host policies, and exclude ranges, multiple entries and complex definitions. Preserve policy conflicts, collision checks and reviewed values. No migration or manual component proposals required. See `docs/guides/automatic-subnet-naming-policy.html`.

- Keep the original name when opening a duplicate naming-policy draft, without adding a copy suffix. Show Duplicate policy in a separate Actions column instead of beneath the policy name.

- Add automatic static-host naming: Exactly one explicit host IP condition and Explicit single host IP component, canonical IPv4/IPv6 formatting and editor defaults. Read the saved definition directly, accept host /32 and /128 entries, exclude broader subnets/ranges/multiple or nested/dynamic definitions, and retain conflict/collision/coverage checks. No per-group component proposals or new migrations required. See `docs/guides/automatic-host-naming-policy.html`.

- Align naming draft examples with current reviewed static component values, excluding draft/rejected/stale or other-environment proposals. Explain missing custom scope values. Make queue counts follow filters and preserve filters across queues; include every attention outcome in issue counts and separate draft-policy counts from environment totals in impact previews. No migrations required.

- Unify retained and new inventory/firewall table styling with Relay: name-first rows, selection first, review history under usage, and optional service Membership. Add a saved collapsible section menu, full module names, shorter work queues and responsive laptop context/columns. Preserve custom table layouts and existing evidence/review behavior. No migrations required; see the 4 November follow-up in `docs/design/production-ux-implementation-2026-11-03.md`.

- Extend the Kubernetes migration Job deadline from 900 to 3600 seconds (one hour) for concurrent index builds over retained snapshots. Update deployment wait commands and guidance; periodic migration logging remains enabled. No Docker image rebuild is required.

- Log PostgreSQL projection-index progress every 15 seconds during migration 0063: phase, elapsed time, tuple/block counters, database waits and blocker IDs, plus approximate source size and completion/failure timing. Use a bounded read-only observer connection; observer errors do not fail migration work.

- Stop duplicate projection-index migrations promptly with a clear error instead of waiting silently for another migrator's advisory lock. Log index checks, reuse, concurrent removal and build start/completion. Add database-wait diagnosis steps for Kubernetes deployments.

- Make PostgreSQL projection-index migration 0063 safe to retry after an interrupted deployment: reuse matching valid indexes, rebuild matching invalid indexes concurrently, and preserve snapshot records. Reject conflicting relation definitions without changing them. See recovery instructions in `docs/workspace-performance.md`.

- Finish the UX follow-up: show filtered policy counts in recurring naming issues; add bounded, session-scoped recent-environment shortcuts; fix prose-link distinction, sort/disclosure target sizes, policy form label IDs, map roles and map-node focus restoration. Verify production-sized synthetic inventories and light/dark accessibility states; see `docs/design/production-ux-acceptance-2026-11-03.md`.

- Implement the production UX audit across the Relay workspace: compact searchable environment context with one navigation, bounded snapshot history, direct light/dark switching, collection-specific details, filtered naming issue actions, quieter compliant rows, usage comparisons/ranked findings, readable inventory tables, server-rendered section navigation and mobile map controls. Preserve pinned evidence, role permissions and approval/execution guards. No new migrations; see `docs/design/production-ux-implementation-2026-11-03.md`.

- Cache assembled application maps by snapshot, application scope and display filters, with bounded variants and collection-time preparation. Load connection rule details on expansion, reuse successful results locally and detect changed evidence/map versions. Apply migration 0064.

- Reuse versioned snapshot projections for segmentation and VM rule investigations; cache VM membership and naming assessments with source/policy/proposal/date invalidation. Prepare projections during collection, skip unrelated tab calculations, bound group search and load membership details on demand. Send status fragments for automatic task updates and add database/analysis/render timings. Apply migrations 0062–0063; see `docs/workspace-performance.md`.

- Contain retained report CSS so it cannot restyle the Relay navigation; load component styles before the shared theme. Replace legacy component palettes with Bridge/Relay tokens across segmentation, naming, evidence, progress, settings and administration. Correct dark-mode action labels and mobile table/path/metric overflow.

- Apply Relay option 04 navigation and the selected Bridge 06 light palette: white/silver content, steel-blue controls and a dark module rail. Retain Relay dark mode, add saved top-bar appearance switching, improve mobile keyboard navigation and update sign-in/report branding. No database migration required.

- Refine shared spacing, theme contrast, mobile environment context and table empty states.
- Simplify naming compliance with contextual correction drawers, policy-grouped bulk review and clear selection counts.
- Clarify policy drafts, component editing and activation; prevent save controls from covering editor content.
- Improve application map setup, focused evidence and reading-position preservation.
- Show readable deletion-plan status, execution guidance and the next eligible cleanup reviewer.


## Development — 2026-10-30

- Standardize inventory and rule evidence tabs (Summary, applicable Members, References, History and Technical details), add a shared keyboard-accessible tab controller, and simplify activity/collection diagnostics and cleanup actions. Clarify when snapshot evidence contains no review history.

- Add shared record drawers for finding reviews, cleanup plans and collection diagnostics, plus compact evidence panels for naming, segmentation and deletion results. Preserve forms, reading position and full-page navigation; add naming component editing panels, single-panel scope pickers and evidence category navigation.

- Separate naming policy overview and editing, add setup steps and a persistent component preview with inline issues. Add segmentation evidence summaries and a keyboard-accessible rule drawer; group secondary actions and optional details.

- Add administrator naming-policy removal with explicit confirmation, revision safeguards, retained version/audit history and a separate removed-policy list. Removed policies no longer participate in assessment. Apply migration 0059.

- Add VM-to-VM investigations with searchable workload pickers, explained candidate/unresolved firewall rules, IP/CIDR and protocol/port matching, bounded read-only membership checks, saved investigations and CSV export. Replace circular segmentation graphics with readable directional relationship cards.
- Add local firewall rule proposals with explicit endpoints, intended policy/placement, owner, justification, preview, editing, discard, JSON export and revision safeguards. No NSX writes or deployment action. Apply migration 0058.

- Add a read-only workload segmentation workspace with snapshot-pinned matrix/map, group and workload lookup, rule evidence, boundary review candidates, assignments and expiring exceptions, saved views, CSV export and bounded snapshot comparisons. Apply migration 0057. Configuration relationships do not establish effective access.

- Replace the finding Owner filter with a searchable reviewer selector and consistent Anyone, Assigned to me and Unassigned choices. Keep controls inside the filter panel on narrow screens.
- Add shared table counts and page-size controls across review, inventory, history and task lists; preserve filters and remember server-list page sizes for the browser session. Clarify that bulk selection applies to the current page. No migration required.

## Development — 2026-10-29

- Add searchable naming scope/tag selectors with evidence counts and environment comparisons, a value-mapping builder, static-proposal suggestions and an automatic server-evaluated naming example. Manual entry remains available; no migration required.

- Correct naming compliance to assess NSX groups: dynamic/static/mixed templates, definition evidence, reviewed static components, nested/member suggestions, and audited naming exceptions. Migration 0056 isolates legacy VM proposals and requires group policy reactivation.

- Add read-only VM naming policies with ordered components, environment scope mappings, category rules, draft impact previews, activation/version history, compliance and collision checks, bulk proposal ownership, CSV onboarding, stale-proposal safeguards and audit events. Apply migration 0055.

- Fix new deletion previews looping back to expired requests: retire expired, unconfirmed verification entries under lock and require fresh checks. Expired entries no longer claim they are ready to confirm.

- Apply the Network Shield SVG identity to sign-in, navigation, favicon, error/status pages, report guide, standalone reports and README; provide light/dark documentation assets.

- Synchronize approval controls with server readiness after live verification, retaining draft reasons and blocking stale revisions.
- Keep task status updates automatic with reconnect backoff, retry-only controls, stable list updates, and preserved reading/editing state.
- Render review Actions in a viewport-positioned popover and remove the sticky decision card scrollbar.

## Development — 2026-10-28

- Add Evidence for approval for groups, services, firewall rules and policies: searchable saved details, approval comparisons, and read-only current-state checks with progress, member lists, explicit failures and renewed-review safeguards. Apply migration 0054 and deploy matching web/worker images.

- Fix evidence-button column sizing in group and service inventory tables with bulk selection, including mobile checkbox spacing.
- Preserve verified finding observations across skipped coverage warnings during history replay, subject to the effective maximum gap. Separate historical findings from current eligibility totals. Save unchanged review criteria after deployment to recover periods from retained evidence.
- Deduplicate large snapshot search and relationship payloads, add bounded compaction commands and reliable per-environment retention scheduling, and expose storage growth and configurable budget alerts.
- Add optional browsing-index archival with background restoration, bounded cache cleanup, optional legacy HTML removal, and Docker log rotation. Apply migrations 0051–0053 before starting the updated application components; historical compaction and browsing archival are opt-in.

## Development — 2026-10-26

- Add an independent confirmed-deletion lane. Commit verified deletion evidence with finding closure and prevent overlapping snapshots/history replay from restoring deleted identities. Preserve review for newly recreated identities.

- Try flat NOT and ! runtime exclusions within the existing search budget. Record failed pagination totals and duplicate/unique counts by resource type in live deletion diagnostics.

- Ignore excluded runtime-record payload conflicts only during configuration dependency searches while retaining identity/count/cursor verification. Clarify inventory verification errors and contain deletion diagnostics within the results layout.

- Add unfiltered broad configuration-search fallbacks with runtime filtering after verified pagination. Preserve inventory checks and limited fallback restrictions.
- Save and show live dependency-search diagnostics on deletion previews, including blocked results.

## Development — 2026-10-23

- Support flat VM Name/Tag AND conditions for direct deletion verification. Close and cross-link related findings only after verified object absence, preserve approvals, and restart review for recreated object identities.

- Run read-only deletion previews in an independent supervised lane in the existing worker container. Keep confirmed deletion serialized with collection; add queue labels and preview heartbeat monitoring.

- Deletion previews now explain why direct group verification is unavailable,
  including collection-specific evidence failures and observation gap limits,
  instead of showing only the generic VM inventory warning.

- Add an execution-only direct membership path for already-approved simple VM groups when only global VM pagination is incomplete. Retain fresh qualified history and require explicit zero VM/IP/port checks, unchanged evidence and full live dependency verification.

- Scope inventory-verification pauses to supported evidence dependencies; retain decisions during affected inventory uncertainty and keep unclassified failures blocking.
- Apply the same coverage scopes to collection publication, historical recalculation and approval readiness. Preserve observation thresholds and normal unknown-evidence handling.
- Add selected-row Actions for deletion previews and release; show coverage blockers and per-object verification results. Explicit administrator confirmation remains separate from finding approvals.
- Add migration `0047_deletion_verification`; per-object previews expire after ten minutes and legacy previews must be recreated.

- Add administrator-only saved deletion configuration dialogs with copy/download JSON, group details and manual recreation guidance. History is read-only; no recovery API is implemented.

- Add category-specific single/four-eyes approval settings, a read-only settings preview and targeted approval resets.
- Clarify limited dependency-search verification for groups and custom services independently of approval count.
- Add administrator-only single/bulk NSX deletion previews, explicit ticketed confirmation, live revalidation and per-object durable outcomes. Deletion shares the collection lane; no automatic DELETE retry or rollback.
- Add migrations `0045_category_approval_modes` and `0046_approved_nsx_deletion`; deploy migrations and matching web/worker images together.
- Update Help & coverage, review instructions and operations guidance. Existing screenshots are labelled as predating the new controls.

## 0.5.3 — 2026-10-13

- Add compact finding Actions dialogs and contextual bulk return to unassigned, preserving permissions, revision checks, review history and valid approvals.
- Add a compact comparison toolbar and two-snapshot selection shortcut; simplify audit filters, diagnostic collection and approval-setting explanations.
- Run collection, finding recalculation and comparison in independent lanes; correct the comparison lease collision with finding task claiming.
- Retry empty broad configuration searches against alternative syntax and explicit resource types while retaining coverage checks and limited-scope warnings.
- Tolerate seven known VM runtime-field changes on the dedicated VM endpoint; retain identity, tag and completeness checks. Persistent inventory verification warnings pause finding evaluation and approval.
- Refresh documentation and Help & coverage for current review controls, worker queues, deployment identity and collection verification. Historical release entries below describe their original behavior.


- Use “collection worker” throughout user-facing queue status; enforce one global collection and one independently running finding-history recalculation and one snapshot comparison with PostgreSQL worker-lane leases.

- Fix finding-history replay to restore current presence and evidence; separate condition continuity from review fingerprints and upgrade cached historical evidence during replay.
- Use a 24-hour minimum automatic finding-observation gap, preserve explicit overrides, and explain withheld findings in the review queue.
- Update in-app Help & coverage with finding criteria, historical recalculation, workspace controls, authentication settings and collection pacing guidance, including for existing indexed snapshots.

- Refresh the evidence drawer with Overview, Relationships and Technical details tabs, a wider desktop view, and on-demand VM relationship sections.
- Simplify finding filters, expose inventory/firewall sorting, improve comparison and finding-evidence layouts, and group administration settings.
- Highlight actionable collection failures and stale environments; clarify coverage and stop-request presentation without changing evidence classifications.
- Exclude shared pacing and concurrency waits from individual request retry budgets, apply HTTP 429 cooldowns once, and abort when the overall collection deadline expires.

- Allow stable collection traffic to grow from 10 to 40 requests/second, prioritize likely membership endpoints without reusing stale results, and log measured request and group progress.

- Pace collection requests, share throttling cooldowns, honor Retry-After with bounded randomized retries, and serialize collections for duplicate manager origins.

- Enable retention by default for new installations: 180-day full snapshots and collection history, 7-day testing snapshots. Preserve existing saved policies.

- Load VM relationship sections in bounded pages, fetch rule details on expansion, cache recent responses and deduplicate rules while preserving group provenance.

- Remove the optional refresh Job manifest to prevent suspended maintenance from blocking Argo CD; document explicit temporary maintenance Jobs instead.

- Local user administration now offers the same Viewer, Operator and Administrator roles as Keycloak, with a shared permission mapping.

- Optional Keycloak sign-in with PKCE, verified identity tokens, explicit access roles and local login fallback.

- Prepare compact coverage summaries and paginated issue rows during collection (migration 0024), removing report JSON reads and inventory scans from coverage browsing. Remove unnecessary snapshot joins/summary extraction from polling and collection lists.

- Load environment analysis tabs on demand: shared paginated comparisons, read-only finding pages, deferred finding evidence and SQL-paginated coverage issues. Add migrations 0022/0023 for comparison storage and history indexes.

- Suspend the optional Kubernetes snapshot-refresh Job by default; require an explicit manual start and document collection maintenance windows.

- Add an optional `snapshot-refresh` Compose container and standalone Kubernetes maintenance Job, excluded from normal startup and Argo CD sync.
- Add staff-only collection stop controls with persistent requests, worker process termination, rollback of unfinished snapshots and audit events.
- Add small/medium/large resource sizing and maintenance instructions.

Upgrade from 0.5.2 or development: apply all pending migrations from the selected image (currently through `0040`), then deploy matching web, worker and scheduler images. Stop old worker replicas before switching lane implementations. Older workers do not process all current tasks and stop requests. See [snapshot maintenance](docs/snapshot-maintenance.md).

## 0.5.2 — 2026-10-01

- Add Inventory → VMs with paginated VM identities, power states, tags and on-demand group, rule and service relationships.
- Reuse the existing VM inventory request, including untagged VMs; label incomplete and legacy coverage. Relationships do not assert resolved membership or traffic.
- Batch environment listings and reduce payloads on workspace, collection, notification, coverage and finding pages.
- Reduce snapshot comparison selector and configuration payloads.

Upgrade: keep the existing database and Django secret, run the standard migration job, update all application services, then run `python manage.py index_snapshots --refresh`. This refreshes prepared report layouts without changing original snapshots. Run a new collection to include previously unsaved VM details and untagged VMs. No new schema migration is required beyond 0.5.1.

## 0.5.1 — 2026-10-01

- Reduce Inventory and Firewall first-load metadata queries.
- Reuse historical activity assessments with database pagination and invalidation when collection history changes.
- Load only relevant tag evidence; debounce filter suggestions and reuse signed matching-row counts.
- Add compact history projections and migrations 0019/0020.
- Run Kubernetes migrations as an ordered Argo CD Sync hook to avoid immutable Job update errors.

Upgrade: apply migrations and restart application services, then run `python manage.py index_snapshots --refresh` once to update existing prepared reports. Original snapshots are preserved.

## 0.5.0 — 2026-09-30

- Load inventory and firewall summaries without reading or rendering the full snapshot on each first visit.
- Prepare queryable snapshot records in PostgreSQL; load sections and evidence on demand with server-side pagination, search and sorting.
- Export all matching records to CSV, including evidence, independently of the visible page.
- Add migration `0018_snapshot_presentation` and the restartable `index_snapshots` command for existing snapshots. Original JSONB reports remain intact.
- Keep Inventory and Firewall navigation within the selected snapshot.
- Document separate Kubernetes Django and PostgreSQL secrets, including mapping an existing secret’s `password` key.

Upgrade: back up PostgreSQL, preserve `DJANGO_SECRET_KEY`, run migrations, restart application services, then run `python manage.py index_snapshots`. New collections prepare their indexes automatically.

## 0.4.0 — 2026-09-30

- Add structured container logging, collection heartbeats, sanitized failure diagnostics and persistent administration audit events.
- Preserve masked draft passwords during Manager certificate retrieval, including failed attempts.

- Add an ordered Kubernetes deployment guide and native manifests, correct converter image references, and simplify Docker and Kubernetes installation instructions.

- Provision the initial admin account once during database initialization, preserving existing accounts and changed passwords.

- Remove experimental traffic receiver, configuration wizard and exporter discovery from the application. Traffic analysis is deferred.
- Keep NSX Manager certificate retrieval independent of the removed feature.
- Preserve historical migrations and archived setup records without exposing them in the application.


## 0.3.1

- Create a private home directory owned by the non-root application user so Gunicorn can initialize its control socket without a permission error.


## 0.3.0

- Expand Docker Compose service definitions and add a standalone, credential-free Kubernetes conversion template with a deployment checklist.


- Add bounded, expiring IPFIX source diagnostics, separate UDP intake and queue/socket-drop counters.
- Add read-only export-readiness evidence and refresh to the setup review.
- Add an isolated, digest-pinned GoFlow2 synthetic compatibility harness; real NSX decoding remains unverified.


- Add explicit existing/new IPFIX profile selection, named profiles, priority review and optional group activation for existing profiles.

- Add an explicitly approved IPFIX setup wizard with revision checks, preserved collector destinations, persistent outcomes and delivery verification.

- Replace setup certificate uploads with reviewed retrieval, add persistent environment certificate trust, and align certificate forms with application styling.

- Retrieve vCenter CA bundles during discovery setup with explicit fingerprint review and scoped trust.

- Discover ESXi management IPv4 exporters through a verified, read-only vCenter connection; preview and select mappings without storing credentials.

- Start the IPFIX proof of concept with optional Docker UDP reception.
- Add staff-only exporter/environment mapping, heartbeat and bounded template previews.
- Add migration 0012 for metadata; no raw traffic or decoded flows are retained.

## 0.2.2-dev

- Overlap search and DFW collection while retaining index completeness checks.
- Serialize optional bulk probes and isolate their read timeouts from global backpressure.

- Mark Layer-2 rule statistics as unsupported and skip their requests.
- Retry timed-out rule statistics once in a delayed sequential recovery pass.

- Reuse HTTPS connections with uploaded-CA validation and redirect protection.
- Persist increasing policy-statistics cooldowns, probe for recovery, and always retrieve fresh rule counters.
- Start rule fallbacks as policies finish, within the shared adaptive request limit.
- Bound optional bulk request timeouts independently of rule collection.
- Save endpoint failures and latency diagnostics and expose them in snapshot details.

## 0.2.1

- Restart paginated NSX search up to twice when returned totals are inconsistent.
- Discard incomplete attempts and preserve the previous snapshot if retries fail.
- Explain inventory changes and search indexing delays in collection error guidance.

## 0.2.0

- Add snapshot comparison for rules, groups, services and membership evidence.
- Add persistent finding ownership, acknowledgement, notes and review dates.
- Reopen findings when relevant evidence changes; retain notes across snapshot retention.
- Add collection coverage, incomplete checks, stale evidence and observation gap views.
- Save fuller NSX configuration without additional API requests.
- Add migration 0011 for finding review tables; existing snapshots remain unchanged.

## 0.1.0

- Make the web GUI the only product interface; remove standalone CLI, file reports and manager-file import.
- Move collection into the application package; require saved GUI credentials for collection.

- Adopt Apache License 2.0 with project attribution and container license metadata.

Initial standalone repository for NSX Security Analyzer.

- Read-only NSX Policy collection and database-backed report viewing.
- Multi-environment web workspace with PostgreSQL snapshots and scheduled collection.
- Inventory, firewall activity history, reference evidence and coverage review.
- Retention policies, user preferences, progress indicators and readable errors.
- Synthetic demo environments and searchable environment/snapshot navigation.
- Product documentation, contribution guidance and continuous integration.
