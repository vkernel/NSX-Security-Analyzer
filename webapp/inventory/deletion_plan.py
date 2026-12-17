"""Consolidated plan review and explicit, expiring execution authorization."""
import hashlib
import json
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from .page_response import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_http_methods
from .models import DeletionBatch
from . import deletion, reference_cleanup as cleanup
from .execution_policy import can_execute, describe
from .audit_events import record
from .user_labels import user_label


MAX_AUTOMATIC_REFRESHES = 2


def fingerprint(batch, items):
    rows = [(item.pk, item.path, cleanup.fingerprint(item)) for item in items]
    return hashlib.sha256(json.dumps([batch.manager, rows], sort_keys=True).encode()).hexdigest()


def maybe_schedule(pk):
    """Never writes to NSX. The normal execution worker repeats authorization/checks."""
    with transaction.atomic():
        batch = DeletionBatch.objects.select_for_update().select_related('environment').get(pk=pk)
        intent = batch.execution_intent
        if intent.get('state') != 'armed' or batch.confirmed_at or batch.status != 'preview_ready': return
        items = list(batch.items.select_related('finding').order_by('pk'))
        actor = get_user_model().objects.filter(pk=intent.get('actor_id')).first()
        try:
            deadline = parse_datetime(intent.get('expires_at', ''))
            if not deadline or timezone.now() >= deadline: raise ValidationError('Execution authorization expired. Confirm again.')
            if not deletion.permitted(actor): raise ValidationError('The authorizing administrator is no longer eligible.')
            if not items or fingerprint(batch, items) != intent.get('fingerprint'): raise ValidationError('The authorized plan changed. Review and authorize it again.')
            if any(item.status not in ('verified', 'cleanup_review') for item in items): raise ValidationError('One or more objects did not pass verification. Review the recorded outcomes.')
            for item in items:
                item.batch = batch
                deletion.guard(batch, item.finding, item)
                if item.cleanup_plan: cleanup.validate_approvals(item, require_complete=False)
            if any(item.status == 'cleanup_review' for item in items): return
            if any(not can_execute(actor, item) for item in items): raise ValidationError('The authorizing administrator cannot execute every object under current execution settings.')
            stale = [item for item in items if not item.verified_at or timezone.now()-item.verified_at >= timedelta(minutes=10)]
            if stale:
                # Refresh the whole plan together so items do not expire in turn. Stop
                # instead of looping when verification cannot fit the confirmation window.
                refreshes = int(intent.get('refreshes', 0) or 0)
                if refreshes >= MAX_AUTOMATIC_REFRESHES:
                    raise ValidationError('Verification did not finish within the ten-minute confirmation window after '
                        f'{refreshes} automatic refreshes. Confirm a smaller set of objects, or refresh and confirm manually.')
                batch.execution_intent = intent = {**intent, 'refreshes': refreshes + 1}
                batch.save(update_fields=['execution_intent'])
                for item in items:
                    item.verification = {**item.verification, 'refresh_requested': True}
                    item.status = 'cleanup_recheck' if item.cleanup_plan else 'pending'
                    item.message = 'Refreshing verification before the explicitly authorized execution.'
                    item.save(update_fields=['verification','status','message'])
                batch.status = 'preview_queued'; batch.save(update_fields=['status'])
                return
            if not intent.get('ticket'): raise ValidationError('Execution requires a change ticket.')
            batch.ticket = intent['ticket']; batch.confirmed_by = actor; batch.confirmed_actor_id = str(actor.pk)
            batch.confirmed_at = timezone.now(); batch.status = 'queued'
            batch.execution_intent = {**intent, 'state': 'queued'}
            batch.save(update_fields=['ticket','confirmed_by','confirmed_actor_id','confirmed_at','status','execution_intent'])
            record('nsx.deletion_auto_confirmed','DeletionBatch',batch.pk,actor=actor.pk,
                   details={'ticket':batch.ticket,'environment_id':batch.environment_id,'count':len(items),'fingerprint':intent['fingerprint']})
        except (ValidationError, ValueError, TypeError) as exc:
            message = '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'Invalid authorization; review and authorize again.'
            batch.execution_intent = {**intent, 'state':'stopped', 'message':message}
            batch.save(update_fields=['execution_intent'])
            record('nsx.deletion_auto_stopped','DeletionBatch',batch.pk,details={'message':message,'environment_id':batch.environment_id})


@login_required
@require_http_methods(['GET','POST'])
def review(request, pk):
    if not deletion.permitted(request.user): return HttpResponseForbidden('Administrator deletion permission required.')
    error = ''
    with transaction.atomic():
        batch = get_object_or_404(DeletionBatch.objects.select_for_update(of=('self',)).select_related('environment','requested_by'),pk=pk)
        items = list(batch.items.select_related('finding').order_by('pk'))
        digest = fingerprint(batch,items)
        if request.method == 'POST':
            try:
                action = request.POST.get('action')
                if action == 'revoke':
                    if batch.confirmed_at: raise ValidationError('Execution was queued. Cancel the deletion request instead.')
                    if str(batch.execution_intent.get('actor_id')) != str(request.user.pk) and batch.requested_by_id != request.user.pk:
                        raise ValidationError('Only the authorizing administrator or requester can revoke this authorization.')
                    batch.execution_intent = {**batch.execution_intent,'state':'revoked'}
                    batch.save(update_fields=['execution_intent'])
                    record('nsx.deletion_auto_revoked','DeletionBatch',batch.pk,actor=request.user.pk)
                else:
                    if action not in ('approve','authorize'): raise ValidationError('Choose a supported action.')
                    if batch.status != 'preview_ready' or batch.confirmed_at: raise ValidationError('This plan is not available for review.')
                    if request.POST.get('fingerprint') != digest: raise ValidationError('The plan changed. Reload and review the exact changes.')
                    if not items or any(item.status not in ('verified','cleanup_review') for item in items): raise ValidationError('Resolve blocked or unfinished items before authorizing the whole plan.')
                    pending = []
                    for item in items:
                        item.batch = batch
                        deletion.guard(batch,item.finding,item)
                        if item.cleanup_plan:
                            cleanup.validate_approvals(item, require_complete=item.status=='verified')
                            if item.status=='cleanup_review' and not any(str(d.get('actor_id'))==str(request.user.pk) for d in item.cleanup_approvals): pending.append(item)
                    if action=='approve' and (not pending or request.POST.get('approve')!='yes'):
                        raise ValidationError('Explicitly approve the displayed firewall changes. You cannot approve the same plan twice.')
                    if action=='authorize':
                        ticket=request.POST.get('ticket','').strip()
                        if request.POST.get('execute_after_approval')!='yes' or not ticket or len(ticket)>255:
                            raise ValidationError('A change ticket and explicit authorization for permanent deletion are required.')
                        participant = batch.requested_by_id == request.user.pk or all(any(str(d.get('actor_id')) == str(request.user.pk) for d in item.cleanup_approvals + list(item.approvals.values()) if isinstance(d,dict)) for item in items)
                        if not participant: raise ValidationError('Only a requester or recorded approver can authorize this plan.')
                        batch.execution_intent={'state':'armed','actor_id':str(request.user.pk),'actor_name':user_label(request.user),
                            'ticket':ticket,'fingerprint':digest,'expires_at':(timezone.now()+timedelta(hours=1)).isoformat()}
                        batch.save(update_fields=['execution_intent'])
                        record('nsx.deletion_auto_authorized','DeletionBatch',batch.pk,actor=request.user.pk,details=batch.execution_intent)
                    else:
                        for item in pending:
                            item.cleanup_approvals = item.cleanup_approvals + [{'actor_id':str(request.user.pk),'actor_name':user_label(request.user),'fingerprint':cleanup.fingerprint(item),'at':timezone.now().isoformat()}]
                            if len({str(d['actor_id']) for d in item.cleanup_approvals}) >= cleanup.requirement(item.finding, item.cleanup_plan):
                                cleanup.validate_approvals(item)
                                item.status='verified'
                                item.message='Cleanup approvals complete. Confirm execution or refresh expired verification.'
                            item.save(update_fields=['cleanup_approvals','status','message'])
                            record('nsx.deletion_cleanup_approved','DeletionItem',item.pk,actor=request.user.pk,details={'batch':str(batch.pk),'fingerprint':cleanup.fingerprint(item),'environment_id':batch.environment_id})
                maybe_schedule(batch.pk)
                return redirect('deletion-plan',pk=pk)
            except ValidationError as exc:
                error='; '.join(exc.messages)
    for item in items:
        item.execution_guidance = describe(request.user, item) if item.status == 'verified' else ''
        item.plan_summary=cleanup.summary(item.cleanup_plan) if item.cleanup_plan else 'Delete this object after fresh execution checks.'
        item.approval_count=len({str(d.get('actor_id')) for d in item.cleanup_approvals})
        item.approval_required=cleanup.requirement(item.finding, item.cleanup_plan) if item.cleanup_plan and item.finding else 0
        item.plan_status = {'verified':'Ready for confirmation', 'cleanup_review':'Awaiting cleanup approval', 'cleanup_recheck':'Rechecking approved cleanup', 'pending':'Waiting for verification', 'deleted':'Deleted', 'blocked':'Blocked', 'failed':'Failed', 'cancelled':'Cancelled', 'not_attempted':'Not attempted'}.get(item.status, item.status.replace('_',' ').capitalize())
    pending_items = [item for item in items if item.status == 'cleanup_review']
    remaining = sum(max(0, item.approval_required-item.approval_count) for item in pending_items)
    has_pending = any(not any(str(d.get('actor_id')) == str(request.user.pk) for d in item.cleanup_approvals) for item in pending_items)
    intent = batch.execution_intent
    state = intent.get('state', '')
    if batch.confirmed_at:
        status_title = 'Execution authorized'
        status_message = 'Follow deletion progress for verified outcomes, failures and operations not attempted.'
    elif state == 'stopped':
        status_title = 'Execution authorization stopped'
        status_message = intent.get('message') or 'Review the current plan before authorizing execution again.'
    elif pending_items:
        status_title = 'Waiting for remaining cleanup approvals'
        status_message = f'{remaining} approval(s) remain across {len(pending_items)} cleanup plan(s). ' + ('Review the exact changes and record your decision below.' if has_pending else 'Your approval is recorded. A different eligible administrator must review the remaining changes.')
    elif batch.status == 'preview_ready' and any(item.status == 'verified' and (not item.verified_at or timezone.now()-item.verified_at >= timedelta(minutes=10)) for item in items):
        status_title = 'Verification needs refreshing'
        status_message = 'Open deletion progress to refresh live checks. Existing approvals remain valid while the approved plan is unchanged.'
    elif batch.status == 'preview_ready':
        status_title = 'Ready for execution confirmation'
        status_message = 'Review the complete plan, then use deletion progress to confirm execution with a change ticket.'
    else:
        status_title = batch.status_label
        status_message = 'Open deletion progress for the current next step and each object outcome.'
    intent_labels = {'armed':'Authorized — waiting for approvals and verification', 'queued':'Execution queued', 'stopped':'Authorization stopped', 'revoked':'Authorization revoked'}
    response=render(request,'inventory/deletion_plan.html',{'batch':batch,'items':items,'fingerprint':digest,'error':error,
        'status_title':status_title,'status_message':status_message,
        'intent_label':intent_labels.get(state, 'Recorded authorization'),
        'intent_deadline':parse_datetime(intent.get('expires_at', '')),
        'can_review':batch.status=='preview_ready' and not batch.confirmed_at,
        'has_pending':has_pending})
    response['Cache-Control']='no-store'
    return response
