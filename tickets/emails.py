"""Email and in-app alerts for ticket events.

Tier 2 events always notify the configured system owner email address and all
active superusers. Delivery runs on ``transaction.on_commit`` so a mail server
failure never rolls back a ticket update; failures are logged, not raised.
"""

import logging

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from core.utils import send_html_email
from .permissions import school_admin_emails, support_emails

logger = logging.getLogger(__name__)

EMAIL_TEMPLATE = "tickets/emails/notification.html"


def ticket_absolute_url(ticket):
    """Build an absolute link pointing at the ticket's school subdomain."""
    from urllib.parse import urlsplit, urlunsplit

    base = (settings.SITE_URL or "http://localhost:8000").rstrip("/")
    parts = urlsplit(base)
    hostname = parts.hostname or "localhost"
    path = reverse("tickets:detail", kwargs={"pk": ticket.pk})

    if ticket.school_id and ticket.school and ticket.school.subdomain:
        public_domains = getattr(settings, "PUBLIC_DOMAINS", None) or []
        public_domain = (
            public_domains[0].strip().lower().split(":")[0] if public_domains else ""
        )
        if hostname == "127.0.0.1":
            # Local IP hosts cannot carry a subdomain; keep SITE_URL as-is.
            school_host = hostname
        elif public_domain and (
            hostname == public_domain
            or hostname.endswith(f".{public_domain}")
            or (public_domain == "localhost" and hostname.endswith("localhost"))
        ):
            school_host = f"{ticket.school.subdomain}.{public_domain}"
        else:
            school_host = hostname
        if school_host != hostname:
            netloc = school_host + (f":{parts.port}" if parts.port else "")
            base = urlunsplit((parts.scheme, netloc, "", "", "")).rstrip("/")

    return f"{base}{path}"


def list_absolute_url(ticket, status=None):
    base = ticket_absolute_url(ticket).rsplit("/tickets/", 1)[0]
    params = urlencode({"status": status}) if status else ""
    return f"{base}/tickets/{('?' + params) if params else ''}"


def notify_ticket_event(
    *,
    ticket,
    subject,
    heading,
    message,
    recipients,
    actor=None,
    action_label=None,
    action_url=None,
    notify_school_admins=False,
):
    """Send a ticket email (and optionally an in-app admin notification)."""
    recipients = sorted({email.strip() for email in recipients if email and email.strip()})
    context = {
        "ticket": ticket,
        "school": ticket.school,
        "heading": heading,
        "message": message,
        "actor": actor,
        "ticket_url": ticket_absolute_url(ticket),
        "action_label": action_label,
        "action_url": action_url,
        "site_url": settings.SITE_URL,
    }

    if recipients and getattr(settings, "TICKET_NOTIFICATIONS_ENABLED", True):
        def _send():
            try:
                send_html_email(
                    subject=subject,
                    recipient_list=recipients,
                    template=EMAIL_TEMPLATE,
                    context=context,
                )
            except Exception:
                logger.exception(
                    "Failed to send ticket email for %s to %s",
                    ticket.ticket_number,
                    ", ".join(recipients),
                )

        transaction.on_commit(_send)
    elif not getattr(settings, "TICKET_NOTIFICATIONS_ENABLED", True):
        logger.debug("Ticket email disabled; skipped %s", subject)
    else:
        logger.warning("No recipients for ticket email %s (%s)", subject, ticket.ticket_number)

    if notify_school_admins and ticket.school_id:
        from core.notifications import notify_admins

        def _notify():
            try:
                notify_admins(
                    ticket.school,
                    title=heading,
                    message=f"{ticket.ticket_number}: {message}",
                    link=reverse("tickets:detail", kwargs={"pk": ticket.pk}),
                )
            except Exception:
                logger.exception(
                    "Failed to create in-app ticket notification for %s",
                    ticket.ticket_number,
                )

        transaction.on_commit(_notify)


def notify_created(ticket, actor=None):
    """Alert the right queue when a ticket is created."""
    is_admin_ticket = ticket.is_platform_ticket
    reporter_email = [ticket.reporter_email] if ticket.reporter_email else []
    if ticket.created_by_id and ticket.created_by and ticket.created_by.email:
        reporter_email.append(ticket.created_by.email)

    if is_admin_ticket:
        recipients = support_emails() + reporter_email
        heading = _("New platform support ticket")
        message = _(
            "%(reporter)s from %(school)s reported a system issue: %(subject)s"
        ) % {
            "reporter": ticket.reporter_display,
            "school": ticket.school_name or _("your school"),
            "subject": ticket.subject,
        }
        notify_ticket_event(
            ticket=ticket,
            subject=f"[{ticket.ticket_number}] {_('System issue reported')}: {ticket.subject}",
            heading=heading,
            message=message,
            recipients=recipients,
            actor=actor,
            action_label=_("Open support ticket"),
            action_url=ticket_absolute_url(ticket),
            # A locked-out admin filing via the no-login form has no login to
            # receive in-app alerts, so alert the school's other admins too.
            notify_school_admins=not ticket.created_by_id,
        )
    else:
        recipients = school_admin_emails(ticket.school) + reporter_email
        heading = _("New support ticket")
        message = _(
            "%(reporter)s logged a ticket: %(subject)s"
        ) % {"reporter": ticket.reporter_display, "subject": ticket.subject}
        notify_ticket_event(
            ticket=ticket,
            subject=f"[{ticket.ticket_number}] {_('New ticket')}: {ticket.subject}",
            heading=heading,
            message=message,
            recipients=recipients,
            actor=actor,
            action_label=_("View ticket"),
            action_url=ticket_absolute_url(ticket),
            notify_school_admins=True,
        )


def notify_escalated(ticket, actor, reason):
    recipients = support_emails() + school_admin_emails(ticket.school)
    notify_ticket_event(
        ticket=ticket,
        subject=f"[{ticket.ticket_number}] {_('Ticket escalated to support')}: {ticket.subject}",
        heading=_("Ticket escalated to platform support"),
        message=_("%(actor)s escalated this ticket. Reason: %(reason)s") % {
            "actor": actor.get_full_name or actor.username,
            "reason": reason,
        },
        recipients=recipients,
        actor=actor,
        action_label=_("Open support ticket"),
        action_url=ticket_absolute_url(ticket),
    )


def notify_reply(ticket, message, actor):
    from .permissions import ticket_participant_emails

    if message.is_internal_note:
        recipients = (
            support_emails() if ticket.is_platform_ticket
            else school_admin_emails(ticket.school)
        )
        heading = _("New internal note")
    else:
        recipients = ticket_participant_emails(ticket, include_reporter=True)
        heading = _("New reply on your ticket")

    # Do not email the author about their own message.
    if actor and actor.email:
        recipients = [email for email in recipients if email.strip().lower() != actor.email.strip().lower()]

    notify_ticket_event(
        ticket=ticket,
        subject=f"[{ticket.ticket_number}] {heading}: {ticket.subject}",
        heading=heading,
        message=_(message.body or "An attachment was added."),
        recipients=recipients,
        actor=actor,
        action_label=_("View conversation"),
        action_url=ticket_absolute_url(ticket),
    )


def notify_status_changed(ticket, actor, heading, summary, extra_recipients=None):
    from .permissions import ticket_participant_emails

    recipients = ticket_participant_emails(ticket, include_reporter=True)
    if ticket.is_platform_ticket:
        recipients = recipients + support_emails()
    else:
        recipients = recipients + school_admin_emails(ticket.school)
    recipients = recipients + list(extra_recipients or [])
    notify_ticket_event(
        ticket=ticket,
        subject=f"[{ticket.ticket_number}] {heading}: {ticket.subject}",
        heading=heading,
        message=summary,
        recipients=recipients,
        actor=actor,
        action_label=_("View ticket"),
        action_url=ticket_absolute_url(ticket),
    )
