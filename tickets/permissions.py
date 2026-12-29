"""Role and tenant checks for the ticketing system.

All functions follow the project's existing boolean-flag role model
(``accounts.User``) and the tenant isolation enforced by
``school.middleware.SchoolMiddleware``. Queryset-level filtering is always
preferred over object-level checks alone.
"""

import logging

from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import Ticket


logger = logging.getLogger(__name__)
User = get_user_model()


def is_superuser(user):
    return bool(user and user.is_authenticated and user.is_active and user.is_superuser)


def is_school_admin(user):
    return bool(
        user
        and user.is_authenticated
        and user.is_active
        and (user.is_school_admin or user.is_superuser)
    )


def can_create_tier2_ticket(user):
    """Only a School Admin (or superuser) may file a platform/system ticket."""
    return is_school_admin(user)


def visible_tickets(user, school=None):
    """Tickets the user is allowed to see, scoped to the active tenant."""
    if not user or not user.is_authenticated or not user.is_active:
        return Ticket.objects.none()

    queryset = Ticket.objects.select_related("school", "created_by", "assigned_to")
    if user.is_superuser:
        return queryset

    user_school = school or user.school
    if user_school is None or user.school_id != user_school.pk:
        return queryset.none()

    queryset = queryset.filter(school=user_school)
    if not user.is_school_admin:
        # Students, teachers and staff may only see tickets they created.
        queryset = queryset.filter(created_by=user)
    return queryset


def can_view_ticket(user, ticket):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if not ticket.school_id or user.school_id != ticket.school_id:
        return False
    if user.is_school_admin:
        return True
    return ticket.created_by_id == user.pk


def can_manage_ticket(user, ticket):
    """Triaging, status changes, escalation, resolution and internal notes."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return bool(
        user.is_school_admin
        and ticket.school_id
        and user.school_id == ticket.school_id
    )


def can_escalate_ticket(user, ticket):
    return (
        can_manage_ticket(user, ticket)
        and ticket.tier == Ticket.Tier.SCHOOL
        and not ticket.is_resolved
    )


def can_add_internal_note(user, ticket):
    return can_manage_ticket(user, ticket)


def school_admin_emails(school):
    if not school:
        return []
    return list(
        User.objects.filter(
            school=school, is_school_admin=True, is_active=True
        ).exclude(email="").exclude(email__isnull=True).values_list("email", flat=True)
    )


def support_emails():
    """System owner, configured support addresses and all active superusers."""
    from django.conf import settings

    recipients = []
    owner = getattr(settings, "TICKET_SYSTEM_OWNER_EMAIL", "")
    if owner:
        recipients.append(owner)
    else:
        logger.error(
            "TICKET_SYSTEM_OWNER_EMAIL is not configured; Tier 2 alerts will only reach superusers."
        )
    recipients.extend(getattr(settings, "TICKET_SUPPORT_EMAILS", []) or [])
    recipients.extend(
        User.objects.filter(
            is_superuser=True, is_active=True
        ).exclude(email="").exclude(email__isnull=True).values_list("email", flat=True)
    )
    return sorted({email.strip() for email in recipients if email and email.strip()})


def ticket_participant_emails(ticket, include_reporter=True):
    """Emails of users involved in a ticket's conversation."""
    emails = set()
    if ticket.created_by_id and ticket.created_by and ticket.created_by.email:
        if include_reporter:
            emails.add(ticket.created_by.email.strip())
    for author_id in ticket.messages.values_list("author_id", flat=True).distinct():
        if author_id:
            try:
                author = User.objects.get(pk=author_id)
            except User.DoesNotExist:
                continue
            if author.email and (include_reporter or can_manage_ticket(author, ticket)):
                emails.add(author.email.strip())
    if ticket.assigned_to_id and ticket.assigned_to and ticket.assigned_to.email:
        emails.add(ticket.assigned_to.email.strip())
    return sorted(email for email in emails if email)


def visible_messages(ticket, user):
    messages = ticket.messages.select_related("author").prefetch_related("attachments")
    if can_manage_ticket(user, ticket):
        return messages
    return messages.filter(is_internal_note=False)


def matching_administrators(school, query):
    """School admins matching a search query, for the 'on behalf of' field."""
    if not school or not query:
        return User.objects.none()
    return User.objects.filter(school=school, is_active=True).filter(
        Q(first_name__icontains=query)
        | Q(last_name__icontains=query)
        | Q(username__icontains=query)
        | Q(admission_number__icontains=query)
    )[:20]
