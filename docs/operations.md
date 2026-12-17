# Operations

See [snapshot maintenance and stopping collections](snapshot-maintenance.md) for optional refresh jobs and collection cancellation.

For CPU, memory and capacity planning, see [small, medium and large resource sizing](resource-sizing.md).

Run Compose commands from the folder containing your deployment's `compose.yaml`
and `.env`: the downloaded installation folder for Docker Hub, or `webapp/` for
a source build. Keep any override `-f` arguments on every command. Kubernetes
commands and ordered upgrades are in the [Kubernetes guide](../deploy/kubernetes/README.md).

## Initial administrator

Database migration `0017_initial_administrator` provisions `admin` with password
`NSXSecurityA!` when no superuser or account named admin (case insensitive) exists.
Change the initial password in Administration → Users & access after signing in.
The password is stored as a hash, never in audit events or startup logs.

This runs once per database, using migration history. Restarts and upgrades do
not reset passwords; deleting the initial administrator does not recreate it.
Existing accounts, including disabled administrators, remain unchanged. Restoring
a database also restores its accounts and migration history. Keep one migration
job per deployment and wait for it before starting application pods. This works
with bundled and external PostgreSQL; it does not provision a PostgreSQL login.

No manual account-creation command is needed with release **0.5.2**.

## Editing settings

Environment, review-policy, retention, authentication and personal-settings forms
show whether you have unsaved changes. With JavaScript enabled, leaving a changed
form prompts the browser to confirm navigation. This is a warning, not autosave:
save explicitly before leaving. Values remain in page memory and are not stored
by this feature in browser storage. Finding review drafts receive the same protection.

After server validation fails, an error summary links to the affected fields and
opens their collapsed sections. Authentication settings are grouped by connection,
user lookup (LDAPS), role mapping and certificate trust. Desktop save controls stay
visible while scrolling; on narrow screens they remain in the normal page flow.
Connection tests and certificate previews do not count as saving changes.

## Routine checks

```sh
docker compose ps
docker compose logs --tail=100 web worker scheduler
docker compose exec web python manage.py check
```

`/health/` is used by the container health check. Collection failures appear in the
workspace with expandable details. Check DNS/VPN connectivity, HTTPS reachability,
certificate trust and account permissions from the worker's network context.
A healthy web container does not establish that every NSX Manager is reachable.

## Upgrade a source build

For prebuilt images, use the [Docker Hub upgrade steps](docker-hub.md#upgrade-an-existing-compose-installation).

Back up the database and application secret first. Review changes and migrations.
For a maintenance-window upgrade, stop application processes before migration:

```sh
docker compose stop web worker scheduler
git pull --ff-only
docker compose build
docker compose run --rm migrate
docker compose up -d
```

Wait for active collections to finish before stopping workers where practical.
Review service health and collection history afterward. Do not roll back code across
schema changes without reviewing migration compatibility; restore a matching backup
if necessary. Avoid `docker compose down -v` unless deliberately deleting all data.

## Kubernetes and Argo CD upgrades

Use the [Argo CD upgrade procedure](../deploy/kubernetes/README.md#argo-cd-deployment-and-upgrades)
for GitOps deployments, or the [manual kubectl procedure](../deploy/kubernetes/README.md#manual-kubectl-upgrades)
when applying manifests yourself.

An immutable-field error on `migrate` means an existing Job is being updated in
place. The migration manifest uses a `Sync` hook with `BeforeHookCreation` so Argo
CD recreates that Job. Configuration/database resources run in wave `-2`, migration
in wave `-1`, and application Deployments in the default wave `0`. Full syncs run
hooks; selective resource syncs do not. Existing application pods are not stopped
by this ordering, so incompatible schema changes still need a maintenance window.

Retain migration logs before the next sync replaces the Job. If an old ordinary
Job blocks adoption, use the recovery instructions in the Argo CD guide. Do not
delete the PostgreSQL PVC or database to resolve a Job immutability error.

## Backups

For bundled PostgreSQL with default database/user names:

```sh
docker compose exec -T db pg_dump -U nsx -d nsx -Fc > nsx-workspace.dump
chmod 600 nsx-workspace.dump
```

Use your configured names when different. For a customer-managed database, use its
approved backup procedure. Preserve the deployment's `.env` securely and separately:
`DJANGO_SECRET_KEY` is required to decrypt saved manager credentials. A database dump
alone does not contain this secret.

Test recovery into an isolated database. Stop web, worker and scheduler before a
planned restore, restore with `pg_restore`, run migrations for the matching revision,
and verify configuration before restarting scheduling. If the application secret is
lost, saved manager passwords must be entered again.

## Retention

Retention is configured in Administration and is enabled by default. Review the
policy and its preview to see which records are eligible for cleanup. Pruning old observations affects the
available history window; deleted evidence cannot be reconstructed by later audits.
Retention is not a replacement for backups.

## Inventory changes during collection

Paginated inventory is checked for unique identities, conflicting object versions
and the reported total. A verification mismatch restarts that endpoint from page
one after 2 and then 4 seconds. Attempts are not merged. After three unsuccessful
attempts, the final deduplicated inventory may be saved with coverage warnings;
it is available to browse, but finding evaluation and approval are paused for the
environment. Existing finding presence and observation progress are not advanced.
Historical recalculation skips these unverified snapshots without erasing earlier
verified observations. The next successful observation is compared with the last
successful observation using the applicable maximum gap; skipped snapshots do not
increase the observation count or refresh that timestamp. VDI monitoring uses its
own configured maximum gap. Confirmed opposite evidence and meaningful object
changes still restart the period. A later verified full
collection is required to resume normal evaluation; rebuilding an index does not
verify missing NSX evidence.

After upgrading from a version that reset periods on every historical coverage
warning, save **Administration → Finding review criteria** with the existing
values to queue a replay of retained history. Unchanged criteria replay all finding
types. Save each environment override separately if used. Recovery depends on
retained evidence; it does not reconstruct deleted snapshots or restore invalidated
approvals. Historical snapshot assessments remain unchanged; Finding reviews show
the recalculated current eligibility.

For example, `1237/1238 unique objects; 1 duplicate rows` on
`/infra/realized-state/virtual-machines` means the response contains 1,237 distinct
VM identities against a reported total of 1,238. A duplicate does not fill the gap.
The message does not establish whether the cause is inventory churn, page overlap
or an inconsistent NSX count. VM runtime-only differences are tolerated for seven
known fields, but missing identities, tag changes and count checks remain strict.
See [verification details](collection-performance.md#inventory-changes-during-collection).

This differs from the cross-check that every directly collected group/service path
appears in configuration search. Persistent missing search paths after three
coverage attempts fail the collection; no new snapshot is published. Empty broad
search results with nonempty direct inventory trigger alternative query syntax,
including a limited explicit-type fallback. Limited scope remains visible.

Run another collection after changes settle. If the warning repeats, open
Collections → Diagnostics and capture the endpoint, reported/unique/duplicate
counts, attempt count, NSX version, job ID and actual worker build. Inspect the
worker logs and NSX API visibility/search health; do not treat a small discrepancy
as verified coverage. No counters or configuration are modified.

## Logging, audit trail and collection diagnostics

These features are included in release **0.5.2**. Pull and recreate application
containers when upgrading; restarting an older image does not update its code.

Application and Gunicorn logs use JSON on stdout/stderr with UTC timestamps,
severity, process/pod identity and application build. Web requests include a
server-generated request ID (also returned as `X-Request-ID`); collector logs
include job and environment IDs. Request routes omit query strings and raw URLs.
Successful health/poll requests are suppressed in application logs, while failures
are retained. Gunicorn logs method/status/duration without request payloads.

```sh
kubectl logs -n <namespace> <worker-pod> --since=1h --timestamps -f
kubectl logs -n <namespace> <worker-pod> --previous --timestamps
# From the local deployment directory:
docker compose logs --since=1h -f worker scheduler web
```

Set `NSX_LOG_FORMAT=text` for a readable single-line format; default is `json`.
Forward container output to your platform's centralized logging service with
restricted access, appropriate retention and alerts on ERROR events. Application
changes cannot recover logs from evicted pods or guarantee delivery when the
container runtime/logging service fails. No log files or sidecars are required
inside this application image. Configure your platform's log collection separately.

### Troubleshoot a collection

![Diagnostic collection dialog with environment selection](images/diagnostic-collection.png)

*Synthetic administrator view: Audit & diagnostics → Start diagnostic collection.
Selecting an environment and submitting starts a real diagnostic collection in your installation; the screenshot is illustrative only.*


Staff can open **Diagnostics** in collection history. The page shows the job ID,
saved stage durations, diagnostic expiry and sanitized exception chain. Live stage
starts, ends and 30-second heartbeats appear in terminal logs. Heartbeats indicate
a live process, not confirmed database progress. Nested stage messages are normal.

Database stages distinguish job-lock acquisition, snapshot write, finding
synchronization, completion update and transaction commit. Finding counters report
progress every 500 candidates. Only `collection committed` confirms successful
commit. A saved timeline is supplemental and is written after completion or a
handled failure; a killed process or database outage may leave none. Terminal logs
are the primary diagnostic source in that case.

Errors have stable codes and sanitized chained exceptions with file/function/line
locations, without local variables or source lines. PostgreSQL failures include
SQLSTATE where available but suppress driver messages that could contain SQL or
report contents. Timeout/exit/stale-job events do not claim an underlying cause;
correlate exit signals with Kubernetes termination reasons before concluding OOM.

Superusers can select **Start diagnostic collection** in **Administration → Audit &
diagnostics**, choose the environment in the dialog and submit it. It enables NSX DEBUG requests only for that job, for up to 15 minutes
from submission. It does not restart a running collection or enable Django DEBUG.
Warnings and errors remain enabled after expiry. Detailed logs can contain Policy
object paths; restrict access. Credentials, authorization values, connection secrets,
request bodies and snapshots are not intentionally logged. Redaction is defense in
depth; avoid putting sensitive free text in names or paths.

### Durable audit events

**Administration → Audit & diagnostics** provides superuser-only search, outcome
filters, pagination and JSON export (maximum 5,000 newest matching events).
Recorded actions include logins/logout/failed logins, access denials, environment
changes/deletion, credential or trust changes (boolean only), user/group/permission
changes, manual and scheduled job creation, review changes, collection outcomes and
retention cleanup. Actor/object identities are scalar IDs so records survive deletion.
Historical activity is not reconstructed. Direct SQL and bulk ORM writes outside
instrumented application paths are not covered; use database auditing if required.

HTTP `processed` events mean a mutation request was handled, not that its requested
change succeeded. Domain change records reflect committed transactions. Failed
requests/authentication are recorded separately; an unavailable database falls back
to console audit diagnostics and cannot provide a durable database record until a
logging backend captures it. Audit logs have no edit/delete UI, but a database
administrator can still modify them: use independent protected storage for stronger
tamper resistance. No tamper-proof or exactly-once delivery guarantee is made.

Audit events default to indefinite retention independently of snapshot cleanup.
Set `NSX_AUDIT_LOG_RETENTION_DAYS` to a positive number to remove older events in
batches of 1,000 through the scheduler. Cleanup itself is audited. Backups follow
your database backup policy; external log retention is configured separately.

## Default snapshot and collection retention

New installations enable automatic cleanup with these starting settings:

| Data | Retention |
|---|---|
| Full snapshots and their derived report indexes | 180 days |
| Testing snapshots | 7 days |
| Finished collection history (successful, failed or stopped) | 180 days |

180 days preserves the 90-day analysis window with additional comparison history.
Testing data has a shorter lifetime because it is not a full audit. These are starting
values, not a guarantee of database capacity: collection frequency, snapshot size and
environment count still determine storage requirements.

The scheduler tracks cleanup per environment. Cleared environments are checked hourly;
busy environments and remaining backlogs retry after one minute. Keep the scheduler running.
The latest full snapshot and latest testing snapshot in each environment are always
preserved, even after their retention period. Retained snapshots protect their source
collection records. Environments with queued or running collections are skipped.
Deletion commits separately per environment, with at most two snapshots and 100 finished
collection records per transaction. Cleanup is attempted before queuing the next automatic
collection. The retention page shows expired counts even when an environment is busy,
along with its last successful check. A backlog can take multiple cleanup cycles.

Migration `0028` enables existing disabled policies once on upgrade. Existing retention
periods, including “Keep forever”, are preserved. New policies use **180 / 7 / 180
days**. You can adjust the periods or disable cleanup afterward in **Administration
→ Retention**; normal restarts do not override that choice. Review the preview before
upgrading if you have historical data to retain. Expired data becomes eligible for
permanent deletion on the next scheduler cleanup; the migration itself deletes no data.

Audit-event retention is separate and remains controlled by
`NSX_AUDIT_LOG_RETENTION_DAYS` (default `0`, indefinite). Finding review evidence and
notes survive snapshot retention. Use database backups for longer-term recovery.

### Stopping a collection during database trouble

The Stop action persists a request in PostgreSQL; the supervising worker checks it
between subprocess waits and kills the collector before acknowledging cancellation.
Cancellation queries use a 5-second statement timeout and a 2-second lock timeout.
If database supervision raises an error, the worker kills the collector and logs
`database supervision failed`. The saved job status may remain Running until the
database recovers and stale-job reconciliation runs.

A full or unreachable database can prevent the stop request from being saved. The
UI reports that failure rather than claiming cancellation succeeded. SQL timeouts
bound server-side execution/lock waits, not every possible network outage. If the
worker cannot reach PostgreSQL, stop the affected worker through your container
platform and restore database availability. Coordinate replica changes with Argo CD
so it does not immediately restart the workload. Earlier committed snapshots remain
available; unfinished transactional work is rolled back.

Intentional built-in/system-object exclusions alone do not mark a full collection
incomplete. Unknown membership, missing rule evidence and collection errors still
need review. Check the collection coverage details before interpreting an incomplete
badge as an expected exclusion.

Extended identity expressions alone are a supported-scope limitation: when all normal
membership probes succeed without finding members, the group is labeled **Not supported**,
not empty or a collection failure. Other unknown evidence and request failures still
require review. This classification applies to newly collected snapshots; existing
snapshots preserve their original assessment. See the
[NSX Group schema](https://developer.broadcom.com/xapis/nsx-t-data-center-rest-api/latest/schemas_Group.html).

Antrea/container membership (including Namespace/Pod criteria) uses the same
scope-limitation classification. Successful probes with no
members result in **Not supported**, not an empty-group finding. API failures or
incomplete pagination remain **Unknown** and require review, even for these groups.
Positive resolved membership evidence remains **Has members**.

Nested group paths are inspected against the group inventory retrieved in the same
collection, without additional child membership API requests. If all referenced
group definitions use supported member types and the parent's membership probes
succeed with no members, the result is **Empty**. The collector does not union child
results or infer parent membership from child literals, preserving parent criteria.
Missing references, cycles and traversal depth limits remain **Unknown**. Nested
unsupported member types remain **Not supported**. Non-group paths not available in
the group inventory remain unknown rather than being assumed empty.


## Development builds and worker queues

Development builds before release 0.5.3 displayed version 0.5.2 with a newer commit build.
Release 0.5.3 incorporates those changes; always check both version and build.
Use `vkernel/nsx-security-analyzer:development-<commit>` for a pinned development
build, or the mutable `development` tag for testing. Pin the same published build
for migration, web, worker and scheduler; changing only the web image does not
update background processing. Release installation defaults are pinned to 0.5.3.

The default `audit_worker --lane all` supervises six independent lanes: collection,
finding-review indexing/recalculation, comparison, deletion preview, deletion
execution and reference exports. One task per lane can run side by side; extra
tasks of each type wait. Extra collection lanes run when `NSX_COLLECTION_SLOTS` is
above 1 (below). See [reference exports](reference-exports.md) for the
export lane and its retention limits. PostgreSQL leases enforce these limits
across replicas; same-environment publication can briefly wait on a database lock.
See System health for each lane's heartbeat and worker logs for actual progress.

### Parallel collections and automatic retry

These are deployment settings, not GUI settings. Set them as environment variables
with the same value on the migration job, web, worker and scheduler, then restart
those services. In Docker Compose they are in `deploy/compose.yaml` (or your `.env`);
in Kubernetes in `deploy/kubernetes/manifests/config.yaml`.

| Variable | Default | Effect |
| --- | --- | --- |
| `NSX_COLLECTION_SLOTS` | `1` | How many collections run at the same time, each for a different environment (1–4). |
| `NSX_COLLECTION_RETRY_SECONDS` | `900` | Wait before the one automatic retry of a collection that failed for a temporary reason (minimum 60). |

**Collection slots.** With the default of 1, collections of all environments run
one after another. With 2 or more, the worker starts one collection lane per slot
(`collection`, `collection_2`, `collection_3`, `collection_4`), each with its own
PostgreSQL lease and collector process. For example, three environments scheduled
at the same time finish in roughly the time of the slowest one instead of the sum.

- One environment never runs two collections, whatever the slot count.
- NSX request limits (concurrency, pacing, retries) stay per environment and
  Manager, so extra slots do not put more load on one Manager.
- Slots share the worker's CPU and memory and the database. Add one collection
  worker's memory per extra slot (see [resource sizing](resource-sizing.md)) and
  check PostgreSQL connections before raising the value.
- **Administration → Operations → System health** lists each slot ("Collection slot 2").
- When a slot's worker restarts after a crash, it fails the collection it left
  running (`WORKER_ORPHANED`) instead of blocking that environment until the stale
  timeout. After lowering the value, the first slot cleans up collections left in
  slots that no longer run.

**Automatic retry.** A collection that fails for a temporary reason (HTTP 429 or 5xx
from NSX, network timeouts or connection errors, database lock timeouts or
deadlocks, or a stopped or crashed worker) is queued once more after
`NSX_COLLECTION_RETRY_SECONDS`. Authentication and TLS errors, the collection time
limit, testing samples, manual stops and paused environments never retry, and a
retry is never retried. While a retry waits, **Run collection** starts it immediately
and **Stop collection** cancels it. The failed collection and its retry link to
each other. See [collection performance](collection-performance.md#interrupted-and-failed-collections)
for details and **Collection history → Performance trend** for durations and
failures per environment.

An older three-lane development build reused the comparison lease ID for finding
task claiming. The correction is included from build `0764747`. Stop old worker
replicas before starting corrected workers so their PostgreSQL session locks are
released. A correct image tag in YAML alone does not prove the running worker has
that image; inspect its pod image/imageID. In Kubernetes, update the manifests
actually used by the deployment or Argo CD, not just the converter compose.yaml.
For mutable tags, ensure new pods pull the intended image; a pinned commit tag
makes the rollout easier to verify. Coordinate worker restarts between active jobs.

The compact controls introduced in build `c90842f` need no snapshot refresh and
add no NSX calls. They include finding Actions dialogs, contextual bulk release,
a compact comparison toolbar, two-snapshot selection, a diagnostic collection
dialog and collapsible approval explanations. JavaScript is required for selection
shortcuts; direct finding forms and comparison selectors remain available.

### Repeated VM pagination warnings

VM inventory requests now explicitly request ascending `external_id` order on
`/infra/realized-state/virtual-machines` to reduce page overlap caused by unstable
ordering. The endpoint documents sorting parameters in the
[Broadcom API guide](https://developer.broadcom.com/xapis/nsx-t-data-center-rest-api/latest/method_ListAllVirtualMachines.html).
If NSX rejects the automatic sort with HTTP 400 on the first page, collection
retries that page without sorting and logs the fallback. Errors on subsequent
pages are not treated as sort rejection.

Sorting does not provide an atomic inventory snapshot. Unique-count checks,
conflict detection and three independent attempts remain required. A persistent
mismatch still pauses evaluation and approval; duplicates are never counted as
missing distinct VMs. If failures continue, retain the worker's three inventory
verification entries and the sort-rejection warning, if present, for diagnosis.

Action dialogs, including diagnostic collection and table column filters, use a consistent compact header, close button and fixed action footer. On short screens only the content area scrolls, keeping Cancel and the primary action accessible.

### Activity and automatic task updates

Open **Activity** in the top bar to follow collections, finding review indexing and snapshot comparisons together. Filter by environment, task type or active/failed status. Each type has its own worker queue. The view is bounded to 30 active and 30 recent tasks per type (60 when filtering by status); finding indexing shows the latest task per environment. Comparison age is time since its original request, not measured processing duration.

Activity, comparison preparation and finding recalculation status refresh while their page is visible, using your refresh interval. Expanded details and focused fields retain their state while statuses update. Open confirmation dialogs keep their controls stable while background checks continue. Connection failures retry automatically with bounded backoff. Collection state changes update in place instead of reloading the page, preserving snapshot selections. Follow **View collection result** when finished. Finding and Activity lists offer **Show new results** when membership changes, preserving the current list and selection until accepted.

## Upgrading approval settings and confirmed deletion

Back up PostgreSQL and retain the existing encryption secret. Apply migrations
`0045_category_approval_modes` and `0046_approved_nsx_deletion` before starting the
matching web, worker and scheduler images. For development deployments, pin the same
`development-<commit>` image on all components, including the migration Job.
Category overrides initially inherit the workspace default; inspect **Administration →
Review approvals → Preview changes** before changing effective approval requirements.

Deletion previews use an independent lane in the existing worker container. Confirmed DELETE execution also uses an independent lane; collection does not occupy either deletion queue. Refresh the deletion request page
for progress. Do not restart a worker during a confirmed deletion unless necessary;
interrupted or uncertain outcomes require checking NSX before a new request.

Collection uses read-only requests. It also reads the DFW exclusion list
(`/infra/settings/firewall/security/exclude-list`) once per collection; groups on it are
treated as referenced and kept out of cleanup reviews. If the service account cannot
read it, unreferenced groups get unknown usage and group deletion is blocked until
the list can be verified. The application never changes the exclusion list.

For Antrea and Kubernetes groups, collection also reads the group's pod members
(`<group>/members/pods`, one request per container group). Only pods that are found
count as members; an empty pod list, a denied read or an NSX Manager without this
endpoint leaves membership "not checked", never empty.

Optional deletion uses the saved environment
credentials with their existing NSX permissions; a read-only NSX account cannot
perform it. Only application administrators can request and confirm deletion.
Deleting a finding or a snapshot is not a request to delete the NSX object.
Deletion records retain configuration and approval evidence beyond snapshot retention,
and protect their environment from deletion. Include them in database backup/access
controls. See the [deletion walkthrough](finding-review-workflow.md#using-the-deletion-preview)
for supported objects, safeguards and per-object outcomes.

### Inspecting deleted object configuration

Use **View deleted configuration** in a deletion result to inspect, copy or download
its saved JSON for manual work in NSX. This administrator-only viewer never contacts
NSX. Keep downloads under the same access controls as inventory exports; they can
include internal addresses, tags and policy details. A historical record is not proof
of current absence: check NSX before recreating anything after an uncertain outcome.
See [manual recreation guidance](finding-review-workflow.md#saved-deletion-configuration).

### Scoped verification upgrade

Migration `0047_deletion_verification` records per-object deletion verification time
and check results. Recreate older previews after rollout. Collection already retries
inconsistent pagination up to three times per endpoint; this upgrade scopes finding
pauses to known affected evidence and leaves unknown failures blocking. It does not
increase workers, accept missing inventory percentages, or add automatic recovery.

When upgrading to independent deletion previews, stop the old worker before starting
the updated worker; do not overlap old and new workers because old versions claim
both deletion queues under the collection lease. Deploy matching web/worker images.
The default `audit_worker` supervises the new `deletion_preview` lane automatically.
Custom explicit-lane deployments must also run `--lane deletion_preview`. Monitor
its heartbeat alongside collection, recalculation and comparison. No new schema
migration is required. Preview adds read-only NSX traffic while collection runs;
existing confirmation, expiry and live execution checks remain mandatory.


When upgrading to independent deletion execution, stop the old worker before starting
the new one: older builds claim execution under the collection lease. The default
worker starts `deletion_execution` automatically; explicit-lane deployments must add
it and include it in heartbeat checks. There is no additional deployment or schema
migration. Allow memory for the extra lane and concurrent read-only NSX verification.
Final guarded deletion coordinates with publication through the environment lock;
that lock includes bounded final NSX requests, not the whole collection or preflight.
Verified deletion records and finding closure commit together. Publication and history
replay suppress evidence for those deleted identities, including new finding kinds
from an overlapping snapshot. A new identity at the same path can be reviewed.
Preserve deletion records as durable evidence; incomplete identity cannot prove recreation.
Historical snapshots remain unchanged and display a reminder that deletion history
and finding reviews carry current decommissioning outcomes.

### Bounded container logs

The local and Docker Hub Compose installations now set `json-file` logging with
`max-size: "10m"` and `max-file: "3"` for every service, including PostgreSQL and
maintenance containers. Recreate containers to apply these settings; existing containers
do not adopt new log options automatically. External log forwarding and application
audit retention remain separate. See [Docker logging configuration](https://docs.docker.com/engine/logging/configure/).
Kubernetes deployments must configure rotation through the cluster/container runtime;
Docker Compose logging settings are not a Kubernetes volume-retention policy.

Storage lifecycle settings, archival/rebuild behavior, compaction commands and budget
alerts are described in [resource sizing](resource-sizing.md#detailed-browsing-retention-cache-expiry-and-capacity-alerts).

## Approval rules

Migration `0072_approval_rules` adds attribute-based approval rules. None exist after
upgrade, so effective approval modes do not change until an administrator adds one
under **Administration → Review approvals**. Use **Preview changes** in the rule editor
before saving: saving or deleting a rule restarts open reviews whose approval count
changes. Rules use saved evidence only and add no NSX requests. When the NSX Manager
or a VDI policy changes so that a stricter rule now matches, the next collection
restarts the affected reviews and NSX deletion stays blocked until then.

## No new hits (rule counters that stopped increasing)

NSX rule counters are cumulative until NSX resets them, so a positive count does
not show recent use. Each full collection compares every rule's counters per
enforcement point with the previous full collection (`hit_trend`: unchanged,
increased, decreased or unknown). Comparison needs the same rule identity and
configuration fingerprint, a newer statistics check and identical enforcement
points; testing samples, first collections and failed reads are unknown.
Enabled rules with traffic and unchanged counters become **No new hits** review
findings. They qualify after the "Firewall rules with no new hits" waiting period
and minimum observations; a gap, rule change, reset or failed read restarts or
suspends observation, and any increase clears the finding. Deletion requires live
counters equal to the approved counters. Firewall activity over time shows the
same condition from saved snapshots for 7, 30 or 90 days. Unchanged counters mean
no traffic was counted between checks; they do not prove a rule is unneeded.

## Evidence for approval

Finding review details show saved group membership status and definition, custom
service entries, firewall rule settings/statistics, policy rules and incoming
references. Lists are searchable and paginated. Missing saved member lists and
counters are labelled unavailable; tag relationships are never presented as
resolved membership. Saved evidence includes its collection time and remains
separate from the current-state check.

Operators can choose **Verify current state** for a read-only check using the
existing environment account. It runs in the deletion-preview worker lane after
pending deletion previews, independently of collection. It reads current object
configuration, group VM/IP/port/switch members where supported, policy rules,
rule counters where applicable and broad configuration reference search. No
configuration write or DELETE is sent. Reference search remains eventually
consistent. Unsupported or denied endpoints remain incomplete; a read-only
success does not demonstrate write permissions.

Progress updates every three seconds without replacing the approval form or
expanded evidence lists. Checks have a ten-minute execution deadline (or the
shorter configured audit timeout); interrupted checks end with an explicit error.
The latest check replaces the prior browsing result, retaining at most 2,000
entries per list; pagination and searches apply to those retained entries. Counts
refer to the complete response when pagination verification succeeds. Approvals
record compact member identity fingerprints when a successful check is available,
so subsequent checks can detect membership changes without duplicating full lists.

A pending, incomplete or changed check blocks approval for the same saved snapshot.
Detected changes invalidate existing approvals; a new collection and renewed review
are required. A concurrently changed finding makes the check stale. Run a new
check or collect fresh evidence; successful checks never extend observation periods
or replace final deletion verification. After completion, the page automatically
synchronizes server-evaluated decision controls. Draft reasons remain intact; a changed review revision requires reviewing the updated finding before approval. The page compares saved evidence with
the latest owner approval, including an invalidated approval where retained.

Apply migration **0054** before deploying matching web and worker images.


### New snapshots: Preparing browsing data

A collection publishes its snapshot and findings first, then builds the browsing index.
Until that finishes the snapshot page shows **Preparing browsing data** (status
`indexing`). If indexing fails or the collector is stopped or times out while
indexing, the snapshot is queued for the background rebuild, which the comparison lane
runs with `index_snapshots`. A snapshot left in `failed` can be rebuilt by an
administrator from its page; no new collection is needed.

### Deletion speed, time limits and "Not attempted"

Each preview or execution run performs one full live dependency scan (all
domains, groups, services and a complete NSX search) and reuses it for later
objects of the same run for up to 120 seconds, then scans again. Object identity,
configuration, condition checks and the final read immediately before DELETE stay
per object. A preview's verification time is the time of the scan it used, so the
ten-minute confirmation window starts when the dependency evidence was read.
Reference cleanup always forces a fresh scan before the group is deleted.

Objects that reference each other in one request no longer block each other in
the preview. Execution deletes the referencing objects first (rules, then the
groups and services they used, parents before nested groups). Objects verified
absent earlier in the run are not counted as references. If a referencing object is
not deleted, the live check blocks the object it referenced.

Read-only verification requests use shared NSX pacing (Retry-After and 429
cooldown) with up to two retries. DELETE and rule PUT requests are never retried.
A later collection that republishes a finding without changing its identity,
configuration, evidence or approvals no longer blocks a queued deletion.

Before each object, the worker checks that it can finish before the one-hour
execution authorization and the worker time limit end. Objects that cannot are
marked **Not attempted** (no change was made in NSX) instead of failing, and the
request offers **Preview remaining work**. A worker restart also marks untouched
objects **Not attempted**. An armed automatic execution refreshes an expired plan
at most twice, then stops and asks for a smaller set or manual confirmation.

### Replacing an expired deletion preview

A preview expires ten minutes after verification unless confirmed in time. Starting a new preview retires overlapping expired verification entries under a database lock, records the expiry in audit history, and queues fresh verification. It does not reuse the expired authorization or send NSX writes. Fresh previews, cleanup reviews, and queued/running executions still prevent duplicate requests.

On older builds that redirect back to an expired preview, open **More actions & history → Cancel deletion request**, confirm cancellation, then create a fresh preview. Use this workaround only for the unconfirmed request showing **execution never started**; review outcomes before taking action on a request that has begun execution.


### Naming policies

Apply migrations **0055–0056** for group naming policies, version history, scope mappings and proposal ownership. See [Group naming policies](naming-policies.md) for activation, onboarding, evidence limitations and read-only guarantees. No automatic NSX/vCenter tag or name changes are introduced.

Migration 0056 preserves earlier VM proposals as legacy records excluded from group assessment. Existing VM policies require review, saving as a group draft, preview and activation. Apply migrations before starting matching web and worker versions.
