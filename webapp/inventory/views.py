from .preferences import table_page_size
from . import page_queries
import json
import logging
from time import perf_counter
from uuid import UUID
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction, DatabaseError
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.cache import never_cache

from .forms import EnvironmentForm, PreferencesForm
from .preferences import preferences
from .models import AuditJob, Environment, Snapshot
from .audit_events import record
from .services import enqueue, prepare_snapshot, engine


def staff_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            return HttpResponseForbidden("Staff access is required to change configuration or collect reports.")
        return view(request, *args, **kwargs)
    return wrapped


@staff_required
def administration(request):
    return render(request, "inventory/administration.html")


@staff_required
@require_GET
def environment_schedules(request):
    return render(request, "inventory/environment_schedules.html", {"environments": page_queries.environments()})


def snapshot_list():
    return page_queries.snapshots()


QUALIFICATION_ORDER = [('eligible', 'Eligible for review', 'ok'), ('observing', 'Observing', 'info'),
                       ('insufficient', 'Insufficient evidence', 'warn'), ('suppressed', 'Suppressed', 'neutral'),
                       ('cleared', 'Condition cleared', 'neutral'), ('disabled', 'Qualification disabled', 'neutral')]


def qualification_summary(counts):
    """Ordered qualification counts with bar widths; saved values only."""
    totals = {row['qualification']: row['total'] for row in counts}
    total = sum(totals.values())
    known = {key for key, _, _ in QUALIFICATION_ORDER}
    entries = [{'key': key, 'label': label, 'tone': tone, 'total': totals.get(key, 0)} for key, label, tone in QUALIFICATION_ORDER]
    other = sum(value for key, value in totals.items() if key not in known)
    if other:
        entries.append({'key': 'other', 'label': 'Other', 'tone': 'neutral', 'total': other})
    for entry in entries:
        entry['percent'] = round(entry['total'] * 100 / total, 2) if total else 0
    return {'total': total, 'entries': [entry for entry in entries if entry['total']]}


@login_required
def dashboard(request):
    from .usability import freshness, policy
    options = policy()
    scoped = request.GET.get('environment', '')
    scope = {'environment_id': scoped} if scoped.isdecimal() and len(scoped) < 19 else {'environment_id': -1} if scoped else {}
    envs = page_queries.environments()
    if scoped: envs = envs.filter(pk=scope['environment_id'])
    cards = page_queries.cards(envs, options)
    from django.utils import timezone
    from datetime import timedelta
    failed_count = AuditJob.objects.filter(**scope).filter(status='failed', finished_at__gte=timezone.now()-timedelta(hours=24)).count()
    jobs = page_queries.jobs().filter(**scope)[:8]
    from .models import Finding
    from django.db.models import Count
    finding_counts = list(Finding.objects.filter(**scope).filter(present=True).values('qualification').annotate(total=Count('pk')))
    finding_summary = qualification_summary(finding_counts)
    return render(request, "inventory/dashboard.html", {
        "stale_count":sum(card['freshness']['stale'] for card in cards), "failed_count":failed_count,
        "running_count":AuditJob.objects.filter(**scope).filter(status='running').count(), "queued_count":AuditJob.objects.filter(**scope).filter(status='queued').count(),
        "new_issue_count":sum((card['latest'].display_summary.get('new_coverage_issues') or 0) for card in cards if card['latest']),
        "finding_counts": finding_counts, "finding_summary": finding_summary, "cards": cards, "jobs": jobs, "environment_count": len(cards),
        "snapshot_count": Snapshot.objects.filter(**scope).count(),
        "active_count": AuditJob.objects.filter(**scope).filter(status__in=["queued", "running"]).count(),
    })


@login_required
def environment_detail(request, pk):
    environment = get_object_or_404(page_queries.environments(), pk=pk)
    snapshots = Paginator(snapshot_list().filter(environment=environment), table_page_size(request)).get_page(request.GET.get("page"))
    from .usability import freshness
    return render(request, "inventory/environment.html", {
        "freshness": freshness(environment),
        "environment": environment, "snapshots": snapshots,
        "latest": snapshot_list().filter(environment=environment).first(),
        "active": environment.jobs.filter(status__in=["queued", "running"]).defer("config", "diagnostics").first(),
        "jobs": page_queries.jobs(environment.jobs.all())[:10],
    })


@staff_required
@sensitive_post_parameters("password")
@never_cache
def environment_edit(request, pk=None):
    environment = get_object_or_404(page_queries.environments(), pk=pk) if pk else None
    saved_credentials = {'manager':environment.manager, 'username':environment.username, 'password':environment.password_ciphertext} if environment else None
    import time
    from .certificates import retrieve_manager
    from .certificates import origin, DiscoveryError
    preview_key = 'environment_certificate_' + str(pk or 'new')
    ca_preview = request.session.get(preview_key)
    if ca_preview and time.time() - ca_preview['created'] > 600:
        request.session.pop(preview_key, None)
        ca_preview = None
    retrieving = request.method == 'POST' and request.POST.get('action') == 'retrieve_certificate'
    form = EnvironmentForm(request.POST or None, request.FILES or None, instance=environment)
    if retrieving:
        request.session.pop(preview_key, None)
        ca_preview = None
        server = request.POST.get('manager', '').strip()
        try:
            if not server or len(server) > 255:
                raise DiscoveryError('Enter the NSX Manager HTTPS hostname first.')
            ca_preview = dict(retrieve_manager(server), server=server, origin=list(origin(server)), created=time.time())
            request.session[preview_key] = ca_preview
            record('certificate.retrieved_for_review', 'Environment', pk or 'new')
        except DiscoveryError as exc:
            record('certificate.retrieval_failed', 'Environment', pk or 'new', outcome='failed')
            messages.error(request, str(exc))
        # Keep the submitted draft in the masked input during certificate review.
        # Never populate it from stored credentials or persist it in the session.
        initial = {key: value for key, value in request.POST.items() if key in form.fields}
        for key in ('enabled', 'insecure', 'remove_ca'):
            initial[key] = request.POST.get(key) == 'on'
        form = EnvironmentForm(instance=environment, initial=initial)
        form.fields["password"].widget.render_value = True
        return render(request, 'inventory/environment_form.html', {'form': form, 'environment': environment, 'ca_preview': ca_preview})
    if request.method == 'POST' and request.POST.get('trust_retrieved') == 'on':
        form.is_valid()
        try:
            if not ca_preview or list(origin(request.POST.get('manager', ''))) != ca_preview['origin']:
                raise DiscoveryError('Certificate preview expired or belongs to another Manager. Retrieve it again.')
            if form.cleaned_data.get('insecure') or form.cleaned_data.get('remove_ca') or form.cleaned_data.get('ca_upload'):
                raise DiscoveryError('To trust the retrieved certificate, keep TLS verification enabled and do not select certificate removal or upload a replacement.')
        except DiscoveryError as exc:
            form.add_error(None, str(exc))
    if request.method == 'POST' and request.POST.get('action') == 'test_credentials':
        from django.http import JsonResponse
        from .connection_test import test_credentials
        if form.is_valid():
            ok, result = test_credentials(form, saved_credentials,
                ca_preview['pem'] if request.POST.get('trust_retrieved') == 'on' else None)
        else:
            ok, result = False, 'Check the environment fields before testing.'
        record('environment.credentials_tested', 'Environment', pk or 'new', outcome='success' if ok else 'failed')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'ok':ok, 'message':result, 'errors':form.errors.get_json_data()})
        return render(request, 'inventory/environment_form.html', {'form':form, 'environment':environment,
            'ca_preview':ca_preview, 'credential_test_result':result + ' Re-enter any new password before saving.'})
    if request.method == "POST" and form.is_valid():
        # Prevent origin changes from mixing manager inventories under one history.
        with transaction.atomic():
            current = Environment.objects.select_for_update().get(pk=pk) if pk else None
            if current and current.jobs.filter(status__in=["queued", "running"]).exists():
                form.add_error(None, "Wait for the active collection to finish before editing this environment.")
            elif current and current.manager != form.cleaned_data["manager"] and current.snapshots.exists():
                form.add_error("manager", "Create a new environment for a different manager to preserve history.")
            else:
                environment = form.save(commit=False)
                if request.POST.get('trust_retrieved') == 'on':
                    environment.ca_certificate = ca_preview['pem']
                    environment.ca_filename = 'Retrieved Manager certificate'
                    environment.ca_bundle = ''
                environment.save()
                request.session.pop(preview_key, None)
                messages.success(request, "Environment saved.")
                return redirect("environment", pk=environment.pk)
    if request.method == 'POST':
        record('environment.change_rejected', 'Environment', pk or 'new', outcome='failed')
    return render(request, "inventory/environment_form.html", {"form": form, "environment": environment, "ca_preview": ca_preview})


@staff_required
@require_http_methods(["GET", "POST"])
def environment_delete(request, pk):
    with transaction.atomic():
        environment = get_object_or_404(Environment.objects.select_for_update(), pk=pk)
        active = environment.jobs.filter(status__in=["queued", "running"]).exists()
        error = ""
        if request.method == "POST":
            if active:
                error = "Wait for queued or running collections to finish before deleting this environment."
            elif request.POST.get("confirmation", "") != environment.slug:
                error = "Enter the environment ID exactly to confirm deletion."
            else:
                name = environment.name
                environment.snapshots.all().delete()
                environment.jobs.all().delete()
                environment.delete()
                if str(request.session.get("selected_environment")) == str(pk):
                    request.session.pop("selected_environment", None)
                messages.success(request, f"Deleted {name} and its saved collection history.")
                return redirect("environment-directory")
        if request.method == 'POST' and error:
            record('environment.delete_rejected', 'Environment', pk, outcome='failed')
        return render(request, "inventory/environment_delete.html", {
            "environment": environment, "active": active, "error": error,
            "snapshot_count": environment.snapshots.count(), "job_count": environment.jobs.count(),
        }, status=400 if error else 200)


@staff_required
@require_POST
def collect(request, pk):
    environment = get_object_or_404(page_queries.environments(), pk=pk)
    try:
        enqueue(environment, request.user)
        messages.success(request, "Collection queued. Your collection is waiting to start. A new snapshot will be available when it completes.")
    except ValidationError as exc:
        from .audit_events import record
        record('collection.request_rejected', 'Environment', pk, outcome='failed')
        messages.error(request, " ".join(exc.messages))
    return redirect("environment", pk=pk)


@staff_required
@require_POST
def stop_collection(request, pk):
    from .services import request_collection_stop
    job = get_object_or_404(AuditJob.objects.only('id', 'environment_id'), pk=pk)
    try:
        requested = request_collection_stop(job.pk, request.user)
    except DatabaseError:
        logging.getLogger(__name__).error("collection stop request could not be saved job=%s", job.pk)
        messages.error(request, "The stop request could not be saved because the database is unavailable or busy. The collection may still be running. Ask an administrator to stop the worker and restore database availability.")
        return redirect('collection-history', pk=job.environment_id)
    if requested:
        messages.success(request, "Stop requested. The collection will stop; earlier snapshots remain available.")
    else:
        messages.info(request, "This collection has already finished.")
    return redirect('collection-history', pk=job.environment_id)


@staff_required
def testing_data(request):
    if request.method == "POST":
        from .demo import create_demo_environment
        environment = create_demo_environment()
        messages.success(request, "Demo environment created with synthetic testing data. Automatic collection is disabled.")
        return redirect("environment", pk=environment.pk)
    return render(request, "inventory/testing_data.html")


@login_required
def snapshot_detail(request, pk):
    started = perf_counter()
    snapshot = get_object_or_404(
        Snapshot.objects.select_related("environment").only(
            "id", "environment_id", "environment__id", "environment__name",
            "generated_at", "created_at", "testing", "needs_review", "imported"), pk=pk)
    from .models import Finding
    from .review_navigation import return_url
    review_return = return_url(request, snapshot.environment_id)
    finding_link = None
    finding_id = request.GET.get('finding', '')
    if finding_id.isdecimal():
        finding_link = Finding.objects.filter(pk=finding_id, environment_id=snapshot.environment_id, snapshot_id=snapshot.pk).first()
    if request.headers.get('X-Environment-Check') != '1':
        request.session['selected_environment'] = snapshot.environment_id
    history = list(Snapshot.objects.filter(environment_id=snapshot.environment_id)
                   .only("id", "generated_at", "testing")[:50])
    if not any(item.pk == snapshot.pk for item in history):
        history.append(snapshot)
    if snapshot.browsing_status != 'ready':
        return render(request, 'inventory/snapshot_archived.html', {'snapshot': snapshot, 'environment': snapshot.environment})
    metadata_seconds = perf_counter() - started
    # JSONField maps to PostgreSQL JSONB; render from the immutable database snapshot.
    from .report_cache import presentation
    from .models import SnapshotPresentation
    indexed = SnapshotPresentation.objects.filter(snapshot=snapshot).values_list("shell", flat=True).first()
    if indexed is not None:
        report, report_diagnostics = indexed, indexed.get("diagnostics", {})
    else:
        report, report_diagnostics = presentation(snapshot, engine().render_html_report)
    presentation_seconds = perf_counter() - started - metadata_seconds
    from .overview_summary import inventory_overview
    from .firewall_overview import firewall_overview
    overview = inventory_overview(snapshot)
    response = render(request, "inventory/snapshot.html", {"overview": overview, "firewall": firewall_overview(snapshot),
        "review_return": review_return, "finding_link": finding_link, "snapshot": snapshot, "environment": snapshot.environment, "history": history, "report": report, "report_diagnostics": report_diagnostics, "is_latest": bool(history and history[0].pk == snapshot.pk), "legacy_report": indexed is None})
    logging.getLogger("inventory.web").info(
        "Snapshot page snapshot=%s mode=%s metadata_seconds=%.3f presentation_seconds=%.3f render_seconds=%.3f response_bytes=%d",
        snapshot.pk, "indexed" if indexed is not None else "legacy", metadata_seconds,
        presentation_seconds, perf_counter() - started - metadata_seconds - presentation_seconds, len(response.content))
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
    return response


@login_required
@require_GET
def report_content(request, pk):
    # Keep bookmarked legacy report links within the integrated workspace.
    get_object_or_404(Snapshot.objects.only("pk"), pk=pk)
    return redirect("snapshot", pk=pk)


@login_required
@require_GET
def api_jobs(request):
    jobs = AuditJob.objects.select_related('environment').only(
        'id', 'environment_id', 'environment__id', 'environment__name', 'status',
        'progress_completed', 'progress_stage', 'created_at', 'error')
    requested = request.GET.getlist("id")
    if requested:
        try:
            if len(requested) > 100:
                raise ValueError()
            jobs = jobs.filter(pk__in=[UUID(value) for value in requested])
        except ValueError:
            return JsonResponse({"error": "Provide at most 100 valid job IDs."}, status=400)
    else:
        jobs = jobs[:50]
    response = JsonResponse({"jobs": [{"id": str(job.pk), "environment": job.environment.name,
        "status": job.status, "label": job.get_status_display(), "progress": job.progress,
        "result_url": f"/collections/{job.pk}/result/",
        "created_at": job.created_at.isoformat(), "error": job.error} for job in jobs]})
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def health(request):
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception as exc:
        from .diagnostics import log_failure
        log_failure("health", exc)
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


@login_required
@require_GET
def rule_history(request, pk):
    from django.utils import timezone
    from .history import STATUS_LABELS
    environment = get_object_or_404(page_queries.environments(), pk=pk)
    try:
        days = int(request.GET.get("days", preferences(request).history_days))
    except ValueError:
        days = preferences(request).history_days
    if days not in (7, 30, 90):
        days = preferences(request).history_days
    end = timezone.now()
    anchor = None
    if request.GET.get("snapshot"):
        try:
            anchor = get_object_or_404(environment.snapshots.only("generated_at"), pk=UUID(request.GET["snapshot"]))
        except ValueError:
            from django.http import Http404
            raise Http404()
        end = anchor.generated_at
    from .history_cache import assessment, timestamps, HistoryChanged
    from django.db.models import Q
    try:
        saved = assessment(environment, days, end, anchor)
    except HistoryChanged as exc:
        return HttpResponse(str(exc), status=503)
    result = timestamps(saved.metadata, ('start', 'end', 'latest'))
    selected = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    rows = saved.rows.all()
    if selected in STATUS_LABELS:
        rows = rows.filter(status=selected)
    if query:
        rows = rows.filter(Q(name__icontains=query) | Q(path__icontains=query) | Q(rule_id_text__icontains=query))
    page = Paginator(rows.order_by('sort_name','path').only('data','status'), table_page_size(request)).get_page(request.GET.get('page'))
    page.object_list = [dict(timestamps(row.data, ('first','last','last_positive','last_increase')), label=STATUS_LABELS[row.status])
                        for row in page.object_list]
    params = request.GET.copy()
    params.pop("page", None)
    response = render(request, "inventory/rule_history.html", {"environment": environment, "days": days,
        "periods": (7, 30, 90), "anchor": anchor, "history": result, "query": query,
        "selected": selected, "statuses": STATUS_LABELS.items(), "params": params.urlencode(),
        "rows": page})
    response["Cache-Control"] = "private, no-store"
    return response


SETTINGS_SECTIONS = {
    'appearance': ('Appearance', ['theme','density','text_size','high_contrast','reduced_motion']),
    'dates': ('Dates & time', ['timezone','date_format']),
    'tables': ('Tables & navigation', ['page_size','report_page_size','history_days','remember_tables','landing_page','preferred_environment','remember_menus']),
    'updates': ('Live updates', ['refresh_seconds']),
    'notifications': ('Notifications', ['notification_override', 'notification_failed', 'notification_completed', 'notification_coverage', 'notification_testing', 'notification_reviews', 'notification_days']),
}


@login_required
def website_settings(request):
    from .models import UserPreferences
    section = request.GET.get('section', 'appearance')
    if section not in SETTINGS_SECTIONS:
        section = 'appearance'
    title, fields = SETTINGS_SECTIONS[section]
    instance = preferences(request)
    # Support existing clients posting the complete preferences form.
    full_post = request.method == 'POST' and 'section' not in request.GET and 'page_size' in request.POST and 'timezone' in request.POST
    form = PreferencesForm(request.POST or None, instance=instance)
    if full_post:
        form.fields = {key: field for key, field in form.fields.items() if not key.startswith('notification_')}
    if not full_post:
        form.fields = {key: form.fields[key] for key in fields}
    if request.method == 'POST':
        if request.POST.get('action') == 'reset':
            defaults = UserPreferences()
            values = {key: getattr(defaults, key) for key in fields}
        elif form.is_valid():
            values = form.cleaned_data
        else:
            values = None
        if values is not None:
            UserPreferences.objects.update_or_create(user=request.user, defaults=values)
            messages.success(request, 'Your website settings have been saved.')
            from django.urls import reverse
            return redirect(reverse('website-settings') + ('?section='+section if not full_post else ''))
    return render(request, 'inventory/website_settings.html', {'form':form,'settings_section':section,
        'settings_title':title,'settings_sections':[(key,value[0]) for key,value in SETTINGS_SECTIONS.items()]})


@login_required
@require_GET
def collection_history(request, pk):
    environment = get_object_or_404(page_queries.environments(), pk=pk)
    jobs = Paginator(page_queries.jobs(environment.jobs.all()),
                     table_page_size(request)).get_page(request.GET.get("page"))
    return render(request, "inventory/collection_history.html", {"environment": environment, "jobs": jobs})


@login_required
def retention_settings(request):
    from .models import RetentionPolicy
    from .forms import RetentionForm
    from .retention import preview
    if not request.user.is_superuser:
        return HttpResponseForbidden('Administrator access is required to change data retention.')
    policy = RetentionPolicy.objects.filter(pk=1).first() or RetentionPolicy(pk=1)
    form = RetentionForm(request.POST or None, instance=policy)
    if request.method == 'POST' and form.is_valid():
        policy = form.save(commit=False)
        if request.POST.get('action') == 'save':
            # Serialize with cleanup; form changes do not overwrite the last-run metadata.
            with transaction.atomic():
                RetentionPolicy.objects.get_or_create(pk=1)
                current = RetentionPolicy.objects.select_for_update().get(pk=1)
                for field, value in form.cleaned_data.items():
                    setattr(current, field, value)
                current.save(update_fields=list(form.cleaned_data))
            messages.success(request, 'Storage policy saved. Cleanup uses bounded batches when enabled.')
            return redirect('retention-settings')
    rows = preview(policy) if request.method != 'POST' or form.is_valid() else []
    return render(request, 'inventory/retention_settings.html', {'form': form, 'policy': policy,
        'preview_rows': rows, 'proposed': request.method == 'POST'})


@login_required
def landing(request):
    saved = preferences(request)
    if saved.preferred_environment_id and saved.landing_page in ('environment', 'activity'):
        return redirect('environment' if saved.landing_page == 'environment' else 'rule-history', pk=saved.preferred_environment_id)
    return redirect('dashboard')


@login_required
def workspace_policy(request):
    from .forms import WorkspacePolicyForm
    from .models import WorkspacePolicy
    from .usability import policy
    if not request.user.is_superuser:
        return HttpResponseForbidden('Administrator access is required.')
    form = WorkspacePolicyForm(request.POST or None, instance=policy())
    if request.method == 'POST' and form.is_valid():
        WorkspacePolicy.objects.update_or_create(pk=1, defaults=form.cleaned_data)
        messages.success(request, 'Collection and notification policy saved.')
        return redirect('workspace-policy')
    return render(request, 'inventory/workspace_policy.html', {'form': form})


@login_required
@require_POST
def interface_preferences(request):
    from .models import UserPreferences
    # Small, validated per-table records. Arbitrary user IDs and redirects are never accepted.
    if len(request.body) > 32768:
        return JsonResponse({'error': 'Settings are too large.'}, status=400)
    try:
        data = json.loads(request.body)
        key, value = data['key'], data['value']
        if not isinstance(key, str) or len(key) > 160 or not key.startswith(('table:', 'menu:')):
            raise ValueError()
        if key.startswith('menu:'):
            if type(value) is not bool:
                raise ValueError()
        else:
            if not isinstance(value, dict) or set(value) - {'controls', 'filters', 'columns'}:
                raise ValueError()
            controls = value.get('controls', {})
            if not isinstance(controls, dict) or len(controls) > 10 or any(not isinstance(k, str) or not isinstance(v, (str, bool)) or len(str(v)) > 2000 for k,v in controls.items()):
                raise ValueError()
            filters = value.get('filters', [])
            if not isinstance(filters, list) or len(filters) > 30:
                raise ValueError()
            for index, condition in filters:
                if type(index) is not int or not 0 <= index < 30 or not isinstance(condition, dict) or set(condition) != {'text', 'mode'} or condition['mode'] not in ('contains', 'excludes') or not isinstance(condition['text'], str) or len(condition['text']) > 2000:
                    raise ValueError()
            columns = value.get('columns', [])
            if not isinstance(columns, list) or len(columns) > 30:
                raise ValueError()
            seen = set()
            for column in columns:
                if not isinstance(column, dict) or set(column) != {'index', 'visible'} or type(column['index']) is not int or not 0 <= column['index'] < 30 or type(column['visible']) is not bool or column['index'] in seen:
                    raise ValueError()
                seen.add(column['index'])
    except (ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Invalid interface preferences.'}, status=400)
    with transaction.atomic():
        UserPreferences.objects.get_or_create(user=request.user)
        saved = UserPreferences.objects.select_for_update().get(user=request.user)
        if not (saved.remember_tables if key.startswith('table:') else saved.remember_menus):
            return JsonResponse({'saved': False})
        state = dict(saved.interface_state)
        state.pop(key, None)
        state[key] = value
        # Bound storage, retaining the most recently changed sections.
        saved.interface_state = dict(list(state.items())[-150:])
        saved.save(update_fields=['interface_state'])
    return JsonResponse({'saved': True})


@login_required
@require_GET
def notifications(request):
    return JsonResponse(notification_feed(request))


@login_required
@require_GET
def notifications_page(request):
    """Full notification list; the same items, order and read state as the header menu."""
    from datetime import datetime
    from .usability import policy
    feed = notification_feed(request)
    for item in feed['items']:
        item['at_value'] = datetime.fromisoformat(item['at'])
    options, personal = policy(), preferences(request)
    custom = personal.notification_override
    kinds = [('Failed collections', personal.notification_failed if custom else options.notify_failed),
             ('Completed collections', personal.notification_completed if custom else options.notify_completed),
             ('New coverage issues', personal.notification_coverage if custom else options.notify_coverage),
             ('Review tasks', personal.notification_reviews)]
    if custom:
        kinds.append(('Testing collections', personal.notification_testing))
    return render(request, 'inventory/notifications.html', {**feed, 'custom': custom, 'kinds': kinds,
        'days': personal.notification_days if custom else 30})


def notification_feed(request):
    from django.db.models import Q
    from django.utils import timezone
    from .usability import policy
    from datetime import timedelta
    options = policy()
    personal = preferences(request)
    custom = personal.notification_override
    notify_failed = personal.notification_failed if custom else options.notify_failed
    notify_completed = personal.notification_completed if custom else options.notify_completed
    notify_coverage = personal.notification_coverage if custom else options.notify_coverage
    days = personal.notification_days if custom else 30
    condition = Q(pk__in=[])
    if notify_failed:
        condition |= Q(status='failed')
    if notify_completed:
        condition |= Q(status='succeeded')
    if notify_coverage:
        condition |= Q(status='succeeded', snapshot__summary__new_coverage_issues__gt=0)
    jobs = page_queries.jobs(AuditJob.objects.filter(condition, finished_at__gte=timezone.now()-timedelta(days=days)), include_coverage=True).defer('error')
    if custom and not personal.notification_testing:
        jobs = jobs.filter(testing=False)
    seen = personal.notifications_seen_at
    unread = jobs.filter(finished_at__gt=seen).count() if seen else jobs.count()
    items = []
    from django.urls import reverse
    for job in jobs.order_by('-finished_at')[:50]:
        snapshot = getattr(job, 'snapshot', None)
        issues = (job.new_coverage_issues or 0) if snapshot else 0
        label = 'Collection failed' if job.status == 'failed' else 'Collection completed'
        if job.testing:
            label = 'Testing collection failed' if job.status == 'failed' else 'Testing collection completed'
        if notify_coverage and issues:
            label += f' · {issues} new coverage issue(s)'
        items.append({'id': str(job.pk), 'label': label, 'environment': job.environment.name, 'at': job.finished_at.isoformat(),
                      'unread': not seen or job.finished_at > seen,
                      'url': reverse('snapshot', args=[snapshot.pk]) if snapshot else reverse('collection-history', args=[job.environment_id])})
    if request.user.is_staff and personal.notification_reviews:
        from .models import FindingEvent
        review_events = FindingEvent.objects.filter(created_at__gte=timezone.now()-timedelta(days=days)).filter(
            Q(details__action='assign', finding__owner=request.user, finding__workflow_state='owner_review') |
            Q(details__to='second_review', finding__workflow_state='second_review', finding__owner__isnull=False)).exclude(
                Q(details__to='second_review', finding__owner=request.user))
        from django.db.models import OuterRef, Subquery
        latest_event = FindingEvent.objects.filter(finding_id=OuterRef('finding_id')).order_by('-pk').values('pk')[:1]
        review_events = review_events.filter(pk=Subquery(latest_event))
        unread += review_events.filter(created_at__gt=seen).count() if seen else review_events.count()
        for event in review_events.order_by('-created_at').values('pk','created_at','finding_id','finding__environment_id','finding__environment__name','details__action')[:50]:
            items.append({'id': 'finding-'+str(event['pk']), 'label': 'Finding assigned to you' if event['details__action']=='assign' else 'Finding awaiting independent approval',
                'environment': event['finding__environment__name'], 'at': event['created_at'].isoformat(), 'unread': not seen or event['created_at']>seen,
                'url': reverse('finding-detail', args=[event['finding__environment_id'], event['finding_id']])})
    if personal.notification_reviews:
        from .cleanup_tasks import tasks as cleanup_tasks
        from django.utils.dateparse import parse_datetime
        for task in cleanup_tasks(request.user):
            item = task['item']
            stamp = parse_datetime(item.cleanup_approvals[-1]['at']) if item.cleanup_approvals and item.status == 'cleanup_review' else task['at']
            if stamp < timezone.now() - timedelta(days=days): continue
            is_unread = not seen or stamp > seen
            unread += int(is_unread)
            items.append({'id': 'cleanup-' + str(item.pk), 'label': 'Firewall reference cleanup · ' + task['label'],
                          'environment': item.batch.environment.name, 'at': stamp.isoformat(), 'unread': is_unread,
                          'url': task['url']})
    if personal.notification_reviews:
        from .deletion import permitted
        if permitted(request.user):
            from .models import AuditEvent
            cancelled = AuditEvent.objects.filter(action='nsx.deletion_cleanup_cancelled', details__notify_reviewers=True,
                created_at__gte=timezone.now()-timedelta(days=days)).exclude(actor_id_text=str(request.user.pk)).order_by('-created_at')[:50]
            for decision in cancelled:
                if not decision.target_id.isdecimal(): continue
                is_unread = not seen or decision.created_at > seen
                unread += int(is_unread)
                items.append({'id': 'cleanup-cancelled-' + str(decision.pk), 'label': 'Cleanup plan cancelled — approval no longer required',
                    'environment': '', 'at': decision.created_at.isoformat(), 'unread': is_unread,
                    'url': reverse('deletion-reference-cleanup', args=[decision.target_id])})
    if request.user.is_superuser:
        from .storage import storage_trend
        from datetime import datetime, time
        trend = storage_trend()
        if trend.get('alert'):
            stamp = timezone.make_aware(datetime.combine(trend['day'], time.min))
            is_unread = not seen or stamp > seen
            unread += int(is_unread)
            items.append({'id': 'database-storage-' + str(trend['day']), 'label': trend['alert'],
                          'environment': 'Database storage', 'at': stamp.isoformat(), 'unread': is_unread,
                          'url': reverse('system-health')})
    items.sort(key=lambda item: item['at'], reverse=True)
    return {'items': items[:50], 'unread': unread}


@login_required
@require_POST
def notifications_read(request):
    from .models import UserPreferences
    from django.utils import timezone
    UserPreferences.objects.update_or_create(user=request.user, defaults={'notifications_seen_at': timezone.now()})
    if request.content_type != 'application/json':
        # Plain form post from the notifications page.
        return redirect('notifications-page')
    return JsonResponse({'saved': True})


@login_required
@require_GET
def workspace_section(request, section):
    from django.urls import reverse
    sections = {'inventory':'overview','services':'all-services','tags':'tags-all','scopes':'tags-scopes',
                'firewall':'dfw-overview','policies':'dfw-policies','rules':'dfw-rules','help':'feature-guide'}
    environments = Environment.objects.only("id", "name")
    selected = request.GET.get('environment') or request.session.get('selected_environment') or preferences(request).preferred_environment_id
    try:
        environment = environments.filter(pk=int(selected)).first() if selected else None
    except (ValueError, TypeError):
        environment = None
    environment = environment or environments.first()
    if environment:
        if request.headers.get('X-Environment-Check') != '1':
            request.session['selected_environment'] = environment.pk
        if section == 'collections':
            return redirect('collection-history', pk=environment.pk)
        if section == 'activity':
            return redirect('rule-history', pk=environment.pk)
        if section == 'environment':
            return redirect('environment', pk=environment.pk)
        snapshot = Snapshot.objects.only("id").filter(environment_id=environment.pk).first()
        if snapshot and section in sections:
            allowed = set(sections.values()) | {'overview','all-groups','unused-groups','empty-groups','unknown-membership','unused-services','empty-policies','zero-hit-rules','stale-hit-rules','disabled-rules','unknown-statistics','empty-group-rules','dfw-scope-rules','tags-both','tags-vm_only','tags-group_only','tags-other_only','tags-unknown','coverage','tags-coverage','object-references'}
            panel = request.GET.get('panel')
            return redirect(reverse('snapshot',args=[snapshot.pk])+'?browse=1#'+(panel if panel in allowed else sections[section]))
    return render(request, 'inventory/section_empty.html', {'environment':environment,'section_name':section.title()})


@login_required
@require_GET
def environment_directory(request):
    from .usability import freshness, policy
    query = request.GET.get('q','').strip()
    environments = page_queries.environments()
    if query:
        from django.db.models import Q
        environments = environments.filter(Q(name__icontains=query)|Q(manager__icontains=query))
    options=policy()
    page=Paginator(environments, table_page_size(request)).get_page(request.GET.get('page'))
    cards=page_queries.cards(page.object_list,options)
    return render(request,'inventory/environment_directory.html',{'cards':cards,'page':page,'query':query,'view':request.GET.get('view','table')})


@login_required
@require_GET
def all_collections(request):
    jobs = page_queries.jobs()
    scope = request.GET.get('environment', '')
    if scope: jobs = jobs.filter(environment_id=scope) if scope.isdecimal() and len(scope)<19 else jobs.none()
    state=request.GET.get('status','')
    if state in AuditJob.Status.values:
        jobs=jobs.filter(status=state)
    page=Paginator(jobs,table_page_size(request)).get_page(request.GET.get('page'))
    return render(request,'inventory/all_collections.html',{'jobs':page,'page':page,'selected_status':state,'statuses':AuditJob.Status.choices})


@login_required
@require_POST
def theme_preferences(request):
    """Save only appearance mode, without disturbing a user's other preferences."""
    from .models import UserPreferences
    theme = request.POST.get('theme', '')
    if theme not in {'system', 'light', 'dark'}:
        return JsonResponse({'error': 'Choose System, Light or Dark.'}, status=400)
    UserPreferences.objects.update_or_create(user=request.user, defaults={'theme': theme})
    return JsonResponse({'theme': theme})
