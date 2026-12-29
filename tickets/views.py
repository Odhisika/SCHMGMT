"""Views for the school ticket portal, superadmin support desk and lockout form."""

import csv
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import emails
from .forms import (
    EmergencyTicketForm,
    TicketCreateForm,
    TicketReplyForm,
    clean_attachments,
)
from .models import Ticket, TicketAttachment, TicketEvent, TicketMessage
from .permissions import (
    can_add_internal_note,
    can_create_tier2_ticket,
    can_escalate_ticket,
    can_manage_ticket,
    can_view_ticket,
    is_superuser,
    support_emails,
    visible_messages,
    visible_tickets,
)

logger = logging.getLogger(__name__)
User = get_user_model()
PAGE_SIZE = 25
TicketEventType = TicketEvent.EventType


def _is_superadmin_view(request):
    return is_superuser(request.user) and "/superadmin/tickets/" in request.path


def _filter_tickets(queryset, request):
    query = (request.GET.get("q") or "").strip()
    status = (request.GET.get("status") or "").strip()
    category = (request.GET.get("category") or "").strip()
    priority = (request.GET.get("priority") or "").strip()
    tier = (request.GET.get("tier") or "").strip()

    if query:
        queryset = queryset.filter(
            Q(ticket_number__icontains=query)
            | Q(subject__icontains=query)
            | Q(description__icontains=query)
            | Q(reporter_name__icontains=query)
            | Q(school_name__icontains=query)
        )
    if status == "MINE":
        queryset = queryset.filter(created_by=request.user)
    elif status in Ticket.Status.values:
        queryset = queryset.filter(status=status)
    if category in Ticket.Category.values:
        queryset = queryset.filter(category=category)
    if priority in Ticket.Priority.values:
        queryset = queryset.filter(priority=priority)
    if tier in Ticket.Tier.values:
        queryset = queryset.filter(tier=tier)
    return queryset


def _paginate(queryset, request):
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return page


def _ticket_attachment_bytes(ticket):
    """Total size of files already attached to a ticket."""
    return sum(
        attachment.file.size
        for attachment in ticket.attachments.all()
        if attachment.file
    )


def _create_attachments(ticket, files, actor=None, message=None):
    created = []
    for uploaded in files:
        created.append(
            TicketAttachment.objects.create(
                ticket=ticket,
                message=message,
                file=uploaded,
                original_filename=uploaded.name,
                uploaded_by=actor if actor and actor.is_authenticated else None,
            )
        )
    return created


@login_required
def ticket_list(request):
    """School portal ticket list, scoped by role and tenant."""
    base = visible_tickets(request.user, getattr(request, "school", None))
    filtered = _filter_tickets(base, request)
    page = _paginate(filtered, request)

    context = {
        "title": _("Support Tickets"),
        "tickets": page,
        "status": request.GET.get("status", ""),
        "status_choices": Ticket.Status.choices,
        "category_choices": Ticket.Category.choices,
        "priority_choices": Ticket.Priority.choices,
        "counts": {
            "all": base.count(),
            "open": base.exclude(status=Ticket.Status.RESOLVED).count(),
            "escalated": base.filter(status=Ticket.Status.ESCALATED).count(),
            "resolved": base.filter(status=Ticket.Status.RESOLVED).count(),
            "mine": base.filter(created_by=request.user).count(),
        },
        "query": request.GET.get("q", ""),
        "is_school_admin": can_create_tier2_ticket(request.user),
    }
    return render(request, "tickets/list.html", context)


@login_required
def ticket_export(request):
    """Export the searchable resolved-issue archive as CSV (tenant-scoped)."""
    base = visible_tickets(request.user, getattr(request, "school", None))
    if request.GET.get("status") not in Ticket.Status.values:
        base = base.filter(status=Ticket.Status.RESOLVED)
    queryset = _filter_tickets(base, request).order_by("created_at")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="ticket-archive.csv"'
    response["Cache-Control"] = "no-store"
    writer = csv.writer(response)
    writer.writerow([
        "Reference", "School", "Subject", "Category", "Tier", "Priority",
        "Status", "Reporter", "Created", "Resolved", "Resolution Summary",
    ])
    for ticket in queryset:
        writer.writerow([
            ticket.ticket_number,
            ticket.school_name,
            ticket.subject,
            ticket.get_category_display(),
            ticket.get_tier_display(),
            ticket.get_priority_display(),
            ticket.get_status_display(),
            ticket.reporter_display,
            ticket.created_at.strftime("%Y-%m-%d %H:%M"),
            ticket.resolved_at.strftime("%Y-%m-%d %H:%M") if ticket.resolved_at else "",
            ticket.resolution_summary,
        ])
    return response


@login_required
@user_passes_test(is_superuser, login_url="/accounts/login/")
def support_ticket_list(request):
    """Superadmin / system owner support queue (Tier 2 by default)."""
    base = Ticket.objects.select_related("school", "created_by", "assigned_to")
    if not request.GET.get("tier"):
        base = base.filter(tier=Ticket.Tier.PLATFORM)
    filtered = _filter_tickets(base, request)
    page = _paginate(filtered, request)

    context = {
        "title": _("Platform Support Tickets"),
        "tickets": page,
        "status": request.GET.get("status", ""),
        "tier": request.GET.get("tier", "PLATFORM"),
        "status_choices": Ticket.Status.choices,
        "category_choices": Ticket.Category.choices,
        "priority_choices": Ticket.Priority.choices,
        "counts": {
            "platform_open": base.filter(tier=Ticket.Tier.PLATFORM).exclude(status=Ticket.Status.RESOLVED).count(),
            "platform_resolved": base.filter(tier=Ticket.Tier.PLATFORM, status=Ticket.Status.RESOLVED).count(),
            "all_tickets": Ticket.objects.count(),
        },
        "query": request.GET.get("q", ""),
    }
    return render(request, "tickets/superadmin_list.html", context)


@login_required
def ticket_create(request):
    """Create a Tier 1 ticket, or a Tier 2 system issue if School Admin."""
    school = getattr(request, "school", None) or request.user.school
    initial_category = Ticket.Category.OTHER_PLATFORM_ISSUE if (
        can_create_tier2_ticket(request.user) and request.GET.get("system_issue") == "1"
    ) else None

    if request.method == "POST":
        form = TicketCreateForm(request.POST, user=request.user, school=school)
        attachments, errors = clean_attachments(request.FILES.getlist("attachments"))
        if form.is_valid() and not errors:
            tier = form.target_tier
            reporter = request.user
            ticket = Ticket(
                school=school,
                school_name=school.name if school else "",
                tier=tier,
                created_by=reporter,
                reporter_name=reporter.get_full_name or reporter.username,
                reporter_email=reporter.email or "",
                reported_on_behalf_of=form.cleaned_data.get("reported_on_behalf_of"),
                status=Ticket.Status.OPEN,
                priority=form.cleaned_data["priority"],
                category=form.cleaned_data["category"],
                subject=form.cleaned_data["subject"].strip(),
                description=form.cleaned_data["description"].strip(),
            )
            with transaction.atomic():
                ticket.save()
                ticket.record_event(
                    reporter,
                    TicketEventType.CREATED,
                    to_value=tier,
                    note=_("Ticket submitted"),
                )
                _create_attachments(ticket, attachments, actor=reporter)
            emails.notify_created(ticket, actor=reporter)
            messages.success(
                request,
                _("Ticket %(number)s has been logged. Reference: %(number)s") % {"number": ticket.ticket_number},
            )
            return redirect("tickets:detail", pk=ticket.pk)

        for error in errors:
            form.add_error(None, error)
    else:
        form = TicketCreateForm(user=request.user, school=school, initial={"category": initial_category})

    context = {
        "title": _("Report an Issue"),
        "form": form,
        "is_admin": can_create_tier2_ticket(request.user),
        "max_file_size_mb": 10,
        "max_files": 5,
    }
    return render(request, "tickets/create.html", context)


@login_required
def ticket_detail(request, pk):
    """Single ticket with conversation, attachments and action controls."""
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    can_manage = can_manage_ticket(request.user, ticket)
    ticket_messages = visible_messages(ticket, request.user)
    # Attachments submitted with the ticket (not tied to a reply) are shown here;
    # reply attachments are rendered inside their own message.
    attachments = ticket.attachments.filter(message__isnull=True).select_related("uploaded_by")

    context = {
        "title": ticket.ticket_number,
        "ticket": ticket,
        "messages": ticket_messages,
        "attachments": attachments,
        "events": ticket.events.select_related("actor") if can_manage else [],
        "can_manage": can_manage,
        "can_escalate": can_escalate_ticket(request.user, ticket),
        "can_internal_note": can_add_internal_note(request.user, ticket),
        "assignee_choices": User.objects.filter(is_active=True).order_by("first_name", "username")
        if request.user.is_superuser
        else User.objects.filter(school_id=ticket.school_id, is_active=True).order_by("first_name", "username"),
        "reply_form": TicketReplyForm(can_add_internal_note=can_manage),
        "status_choices": Ticket.Status.choices,
        "priority_choices": Ticket.Priority.choices,
        "is_superadmin_view": _is_superadmin_view(request),
    }
    template = "tickets/superadmin_detail.html" if context["is_superadmin_view"] else "tickets/detail.html"
    return render(request, template, context)


@require_POST
@login_required
def ticket_reply(request, pk):
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    if ticket.is_resolved:
        messages.error(request, _("Reopen this ticket before posting a reply."))
        return redirect("tickets:detail", pk=ticket.pk)

    files, errors = clean_attachments(
        request.FILES.getlist("attachments"),
        existing_bytes=_ticket_attachment_bytes(ticket),
    )
    form = TicketReplyForm(
        request.POST,
        can_add_internal_note=can_add_internal_note(request.user, ticket),
        has_files=bool(files),
    )
    if form.is_valid() and not errors:
        note = form.cleaned_data.get("is_internal_note", False)
        with transaction.atomic():
            message = TicketMessage.objects.create(
                ticket=ticket,
                author=request.user,
                body=form.cleaned_data["body"].strip(),
                is_internal_note=note,
            )
            _create_attachments(ticket, files, actor=request.user, message=message)
            ticket.record_event(
                request.user,
                TicketEventType.INTERNAL_NOTE if note else TicketEventType.REPLY_ADDED,
                note=_(message.body[:120]),
            )
            ticket.save(update_fields=["updated_at"])
        emails.notify_reply(ticket, message, request.user)
        messages.success(request, _("Your reply has been added."))
    else:
        for error in errors:
            form.add_error(None, error)
        for error in form.errors.values():
            messages.error(request, "; ".join(error))
    return redirect("tickets:detail", pk=ticket.pk)


@require_POST
@login_required
def ticket_status_action(request, pk, action):
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    if not can_manage_ticket(request.user, ticket):
        messages.error(request, _("You do not have permission to update this ticket."))
        return redirect("tickets:detail", pk=ticket.pk)

    transitions = {
        "in_progress": (Ticket.Status.IN_PROGRESS, _("Marked in progress"), "in progress"),
        "awaiting_info": (Ticket.Status.AWAITING_INFO, _("Awaiting information"), "awaiting info"),
        "reopen": (Ticket.Status.OPEN, _("Ticket reopened"), "open"),
    }
    if action not in transitions:
        raise Http404("Unknown ticket action")
    if action == "reopen" and not ticket.is_resolved:
        messages.error(request, _("Only resolved tickets can be reopened."))
        return redirect("tickets:detail", pk=ticket.pk)
    if action != "reopen" and ticket.is_resolved:
        messages.error(request, _("Reopen this ticket before changing its status."))
        return redirect("tickets:detail", pk=ticket.pk)

    new_status, heading, label = transitions[action]
    note = (request.POST.get("note") or "").strip()
    if action == "reopen" and not note:
        messages.error(request, _("Please give a reason before reopening the ticket."))
        return redirect("tickets:detail", pk=ticket.pk)
    previous = ticket.status
    with transaction.atomic():
        ticket.status = new_status
        if action == "reopen":
            ticket.resolution_summary = ""
            ticket.resolved_by = None
            ticket.resolved_at = None
        ticket.save()
        ticket.record_event(
            request.user,
            TicketEventType.REOPENED if action == "reopen" else TicketEventType.STATUS_CHANGED,
            from_value=previous,
            to_value=new_status,
            note=note,
        )
    emails.notify_status_changed(
        ticket,
        request.user,
        heading,
        _("%(actor)s changed the status to %(status)s.") % {
            "actor": request.user.get_full_name or request.user.username,
            "status": label,
        },
    )
    messages.success(request, heading)
    return redirect("tickets:detail", pk=ticket.pk)


@require_POST
@login_required
def ticket_resolve(request, pk):
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    if not can_manage_ticket(request.user, ticket):
        messages.error(request, _("You do not have permission to resolve this ticket."))
        return redirect("tickets:detail", pk=ticket.pk)

    summary = (request.POST.get("resolution_summary") or "").strip()
    if not summary:
        messages.error(request, _("Please provide a resolution summary before resolving the ticket."))
        return redirect("tickets:detail", pk=ticket.pk)

    from django.utils import timezone

    previous = ticket.status
    with transaction.atomic():
        ticket.status = Ticket.Status.RESOLVED
        ticket.resolution_summary = summary
        ticket.resolved_by = request.user
        ticket.resolved_at = timezone.now()
        ticket.save()
        ticket.record_event(
            request.user,
            TicketEventType.RESOLVED,
            from_value=previous,
            to_value=Ticket.Status.RESOLVED,
            note=summary,
        )
    emails.notify_status_changed(
        ticket,
        request.user,
        _("Ticket resolved"),
        summary,
    )
    messages.success(request, _("Ticket marked as resolved."))
    return redirect("tickets:detail", pk=ticket.pk)


@require_POST
@login_required
def ticket_update(request, pk):
    """Update priority and/or assignment for a managed ticket."""
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    if not can_manage_ticket(request.user, ticket):
        messages.error(request, _("You do not have permission to update this ticket."))
        return redirect("tickets:detail", pk=ticket.pk)

    priority = (request.POST.get("priority") or "").strip()
    assigned_to_id = (request.POST.get("assigned_to") or "").strip()
    changed = False
    with transaction.atomic():
        if priority in Ticket.Priority.values and priority != ticket.priority:
            previous = ticket.priority
            ticket.priority = priority
            ticket.record_event(
                request.user,
                TicketEventType.UPDATED,
                from_value=previous,
                to_value=priority,
                note=_("Priority updated"),
            )
            changed = True

        if assigned_to_id != str(ticket.assigned_to_id or ""):
            new_assignee = None
            if assigned_to_id.isdigit():
                candidates = User.objects.filter(pk=int(assigned_to_id), is_active=True)
                if not request.user.is_superuser:
                    candidates = candidates.filter(school_id=ticket.school_id)
                new_assignee = candidates.first()
            elif assigned_to_id == "":
                new_assignee = None
            else:
                messages.error(request, _("Invalid assignee selected."))
                return redirect("tickets:detail", pk=ticket.pk)
            previous_assignee = ticket.assigned_to_id
            ticket.assigned_to = new_assignee
            ticket.record_event(
                request.user,
                TicketEventType.ASSIGNED,
                from_value=str(previous_assignee or ""),
                to_value=str(new_assignee.pk) if new_assignee else "",
                note=_("Assigned to %(user)s") % {
                    "user": (new_assignee.get_full_name or new_assignee.username) if new_assignee else _("Unassigned"),
                },
            )
            changed = True

        if changed:
            ticket.save()
    if changed:
        messages.success(request, _("Ticket details updated."))
    else:
        messages.info(request, _("No changes to save."))
    return redirect("tickets:detail", pk=ticket.pk)


@require_POST
@login_required
def ticket_escalate(request, pk):
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=pk,
    )
    if not can_escalate_ticket(request.user, ticket):
        messages.error(request, _("This ticket cannot be escalated."))
        return redirect("tickets:detail", pk=ticket.pk)

    reason = (request.POST.get("escalation_reason") or "").strip()
    if not reason:
        messages.error(request, _("Please give a reason before escalating to the support team."))
        return redirect("tickets:detail", pk=ticket.pk)

    from django.utils import timezone

    previous_tier = ticket.tier
    previous_status = ticket.status
    with transaction.atomic():
        ticket.tier = Ticket.Tier.PLATFORM
        ticket.status = Ticket.Status.ESCALATED
        ticket.escalation_reason = reason
        ticket.escalated_by = request.user
        ticket.escalated_at = timezone.now()
        ticket.save()
        ticket.record_event(
            request.user,
            TicketEventType.ESCALATED,
            from_value=previous_tier,
            to_value=Ticket.Tier.PLATFORM,
            note=reason,
        )
    emails.notify_escalated(ticket, request.user, reason)
    messages.success(request, _("Ticket escalated to the platform support team."))
    return redirect("tickets:detail", pk=ticket.pk)


@login_required
def attachment_download(request, ticket_pk, attachment_pk):
    """Serve a ticket attachment only to users allowed to view the ticket."""
    ticket = get_object_or_404(
        visible_tickets(request.user, getattr(request, "school", None)),
        pk=ticket_pk,
    )
    attachment = get_object_or_404(TicketAttachment, pk=attachment_pk, ticket=ticket)

    if attachment.message_id and attachment.message.is_internal_note and not can_manage_ticket(request.user, ticket):
        raise Http404("Attachment not found")

    try:
        file_handle = attachment.file.open("rb")
    except (FileNotFoundError, OSError, ValueError):
        logger.warning("Missing ticket attachment file for %s", attachment.pk)
        raise Http404("Attachment file not found")

    response = FileResponse(
        file_handle,
        as_attachment=True,
        filename=attachment.original_filename or attachment.file.name.split("/")[-1],
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


def emergency_report(request):
    """Public lockout form for a School Admin whose login is not working.

    Creates a Tier 2 ticket and emails the system owner and all superusers.
    """
    if request.method == "POST":
        if getattr(settings, "USE_X_FORWARDED_HOST", False):
            ip = (
                request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
                or request.META.get("REMOTE_ADDR", "unknown")
            )
        else:
            ip = request.META.get("REMOTE_ADDR", "unknown")
        school_id = request.POST.get("school", "")
        ip_key = f"ticket-emergency-ip-{ip}"
        school_key = f"ticket-emergency-ip-school-{ip}-{school_id}"
        if cache.get(ip_key, 0) >= 10 or cache.get(school_key, 0) >= 3:
            messages.error(
                request,
                _("Too many submissions. Please wait an hour or contact support directly."),
            )
            return render(request, "tickets/emergency_report.html", {
                "title": _("Report a School Admin Login / System Issue"),
                "form": EmergencyTicketForm(request.POST),
            })

        form = EmergencyTicketForm(request.POST)
        files, errors = clean_attachments(request.FILES.getlist("attachments"))
        if form.is_valid() and not errors:
            school = form.cleaned_data["school"]
            reporter_name = form.cleaned_data["reporter_name"].strip()
            reporter_email = form.cleaned_data["reporter_email"].strip()
            username = form.cleaned_data["username"].strip()
            description = form.cleaned_data["description"].strip()
            subject = _("School Admin login / system issue: %(school)s") % {"school": school.name}
            full_description = description
            if username:
                full_description = _("Admin username: %(username)s\n\n%(description)s") % {
                    "username": username,
                    "description": description,
                }

            ticket = Ticket(
                school=school,
                school_name=school.name,
                tier=Ticket.Tier.PLATFORM,
                created_by=None,
                reporter_name=reporter_name,
                reporter_email=reporter_email,
                status=Ticket.Status.OPEN,
                priority=Ticket.Priority.HIGH,
                category=Ticket.Category.SCHOOL_ADMIN_LOGIN,
                subject=subject[:200],
                description=full_description,
            )
            with transaction.atomic():
                ticket.save()
                ticket.record_event(
                    None,
                    TicketEventType.CREATED,
                    to_value=Ticket.Tier.PLATFORM,
                    note=_("Submitted via no-login lockout form"),
                )
                _create_attachments(ticket, files)
            emails.notify_created(ticket)
            cache.set(ip_key, cache.get(ip_key, 0) + 1, 3600)
            cache.set(school_key, cache.get(school_key, 0) + 1, 3600)
            return redirect("tickets:emergency_thanks", ticket_number=ticket.ticket_number)

        for error in errors:
            form.add_error(None, error)
    else:
        form = EmergencyTicketForm()

    return render(request, "tickets/emergency_report.html", {
        "title": _("Report a School Admin Login / System Issue"),
        "form": form,
    })


def emergency_thanks(request, ticket_number):
    return render(request, "tickets/emergency_thanks.html", {
        "title": _("Issue Reported"),
        "ticket_number": ticket_number,
        "support_emails": support_emails(),
    })
