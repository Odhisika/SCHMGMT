"""Models for the internal ticketing and complaint workflow.

Tier 1 (``SCHOOL``) tickets are raised by students/staff and handled by the
school's admin. Tier 2 (``PLATFORM``) tickets are raised only by a School Admin
(or through the no-login lockout form) and handled by the superadmin / system
owner. Every status change is recorded in :class:`TicketEvent` so resolved
issues remain a permanent, auditable record.
"""

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .storage import (
    ALLOWED_ATTACHMENT_EXTENSIONS,
    PrivateTicketStorage,
    private_ticket_upload_to,
)


class TicketSequence(models.Model):
    """Per-year sequence used to generate unique, human-readable references."""

    year = models.PositiveSmallIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _("Ticket sequence")
        verbose_name_plural = _("Ticket sequences")

    def __str__(self):
        return f"{self.year} ({self.last_number})"


def generate_ticket_number():
    """Return the next ``TKT-YYYY-0001`` reference, safe under concurrency."""
    year = timezone.localdate().year
    with transaction.atomic():
        sequence, _ = TicketSequence.objects.select_for_update().get_or_create(year=year)
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        return f"TKT-{year}-{sequence.last_number:04d}"


class Ticket(models.Model):
    class Tier(models.TextChoices):
        SCHOOL = "SCHOOL", _("School Support")
        PLATFORM = "PLATFORM", _("Platform Support")

    class Status(models.TextChoices):
        OPEN = "OPEN", _("Open")
        IN_PROGRESS = "IN_PROGRESS", _("In Progress")
        AWAITING_INFO = "AWAITING_INFO", _("Awaiting Info")
        ESCALATED = "ESCALATED", _("Escalated")
        RESOLVED = "RESOLVED", _("Resolved")

    class Priority(models.TextChoices):
        LOW = "LOW", _("Low")
        NORMAL = "NORMAL", _("Normal")
        HIGH = "HIGH", _("High")
        URGENT = "URGENT", _("Urgent")

    class Category(models.TextChoices):
        # Tier 1 — handled by the school admin
        PASSWORD_RESET = "PASSWORD_RESET", _("Password Reset (Teacher / Student)")
        TEACHER_STUDENT_LOGIN = "TEACHER_STUDENT_LOGIN", _("Teacher / Student Login")
        STUDENT_RECORD = "STUDENT_RECORD", _("Student Record / Class Allocation")
        RESULTS_CORRECTION = "RESULTS_CORRECTION", _("Results Correction")
        TIMETABLE = "TIMETABLE", _("Timetable Issue")
        FEES_ISSUE = "FEES_ISSUE", _("Fees / Payment Issue")
        OTHER_SCHOOL_ISSUE = "OTHER_SCHOOL_ISSUE", _("Other School Issue")
        # Tier 2 — handled by superadmin / system owner
        SCHOOL_ADMIN_LOGIN = "SCHOOL_ADMIN_LOGIN", _("School Admin Login Problem")
        SYSTEM_BUG = "SYSTEM_BUG", _("System Bug / Error")
        PLATFORM_ACCESS = "PLATFORM_ACCESS", _("Platform Access / Subdomain")
        DATA_LOSS = "DATA_LOSS", _("Data Loss / Corruption")
        OTHER_PLATFORM_ISSUE = "OTHER_PLATFORM_ISSUE", _("Other System Issue")

    TIER_1_CATEGORIES = frozenset({
        Category.PASSWORD_RESET,
        Category.TEACHER_STUDENT_LOGIN,
        Category.STUDENT_RECORD,
        Category.RESULTS_CORRECTION,
        Category.TIMETABLE,
        Category.FEES_ISSUE,
        Category.OTHER_SCHOOL_ISSUE,
    })
    TIER_2_CATEGORIES = frozenset({
        Category.SCHOOL_ADMIN_LOGIN,
        Category.SYSTEM_BUG,
        Category.PLATFORM_ACCESS,
        Category.DATA_LOSS,
        Category.OTHER_PLATFORM_ISSUE,
    })

    ticket_number = models.CharField(
        max_length=32, unique=True, editable=False, db_index=True,
        verbose_name=_("Ticket reference"),
    )
    school = models.ForeignKey(
        "school.School",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tickets",
        verbose_name=_("School"),
    )
    school_name = models.CharField(max_length=200, blank=True, default="")
    tier = models.CharField(
        max_length=20, choices=Tier.choices, default=Tier.SCHOOL, db_index=True,
        verbose_name=_("Support tier"),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_tickets",
        verbose_name=_("Created by"),
    )
    reporter_name = models.CharField(max_length=150, blank=True, default="")
    reporter_email = models.EmailField(blank=True, default="")
    reported_on_behalf_of = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tickets_on_behalf",
        verbose_name=_("Reported on behalf of"),
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tickets",
        verbose_name=_("Assigned to"),
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True,
        verbose_name=_("Status"),
    )
    priority = models.CharField(
        max_length=20, choices=Priority.choices, default=Priority.NORMAL,
        verbose_name=_("Priority"),
    )
    category = models.CharField(
        max_length=40, choices=Category.choices, default=Category.OTHER_SCHOOL_ISSUE,
        verbose_name=_("Category"),
    )
    subject = models.CharField(max_length=200, verbose_name=_("Subject"))
    description = models.TextField(verbose_name=_("Description"))
    escalation_reason = models.TextField(blank=True, default="")
    escalated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="escalated_tickets",
        verbose_name=_("Escalated by"),
    )
    escalated_at = models.DateTimeField(null=True, blank=True)
    resolution_summary = models.TextField(blank=True, default="")
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_tickets",
        verbose_name=_("Resolved by"),
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = _("Ticket")
        verbose_name_plural = _("Tickets")
        indexes = [
            models.Index(fields=["school", "status"], name="ticket_school_status_idx"),
            models.Index(fields=["tier", "status"], name="ticket_tier_status_idx"),
            models.Index(fields=["created_by", "created_at"], name="ticket_reporter_idx"),
        ]

    def __str__(self):
        return f"{self.ticket_number}: {self.subject}"

    def save(self, *args, **kwargs):
        if not self.school_name and self.school_id and self.school:
            self.school_name = self.school.name
        if not self.ticket_number:
            self.ticket_number = generate_ticket_number()
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("tickets:detail", kwargs={"pk": self.pk})

    @property
    def is_resolved(self):
        return self.status == self.Status.RESOLVED

    @property
    def is_platform_ticket(self):
        return self.tier == self.Tier.PLATFORM

    @property
    def reporter_display(self):
        if self.created_by:
            return self.created_by.get_full_name or self.created_by.username
        return self.reporter_name or _("Unknown reporter")

    def record_event(
        self,
        actor,
        event_type,
        from_value="",
        to_value="",
        note="",
    ):
        return TicketEvent.objects.create(
            ticket=self,
            actor=actor if actor and actor.is_authenticated else None,
            event_type=event_type,
            from_value=str(from_value or ""),
            to_value=str(to_value or ""),
            note=note or "",
        )


class TicketMessage(models.Model):
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name="messages",
        verbose_name=_("Ticket"),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ticket_messages",
        verbose_name=_("Author"),
    )
    body = models.TextField(blank=True, default="", verbose_name=_("Message"))
    is_internal_note = models.BooleanField(default=False, verbose_name=_("Internal note"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = _("Ticket message")
        verbose_name_plural = _("Ticket messages")

    def __str__(self):
        return f"Message on {self.ticket.ticket_number}"

    @property
    def author_display(self):
        if self.author:
            return self.author.get_full_name or self.author.username
        return self.ticket.reporter_display


class TicketAttachment(models.Model):
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name="attachments",
        verbose_name=_("Ticket"),
    )
    message = models.ForeignKey(
        TicketMessage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attachments",
        verbose_name=_("Message"),
    )
    file = models.FileField(
        upload_to=private_ticket_upload_to,
        storage=PrivateTicketStorage(),
        max_length=255,
        validators=[FileExtensionValidator(ALLOWED_ATTACHMENT_EXTENSIONS)],
        verbose_name=_("File"),
    )
    original_filename = models.CharField(max_length=255, blank=True, default="")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ticket_attachments",
        verbose_name=_("Uploaded by"),
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("uploaded_at", "pk")
        verbose_name = _("Ticket attachment")
        verbose_name_plural = _("Ticket attachments")

    def __str__(self):
        return f"{self.original_filename or self.file.name} ({self.ticket.ticket_number})"

    def save(self, *args, **kwargs):
        if not self.original_filename and self.file:
            self.original_filename = self.file.name.split("/")[-1]
        super().save(*args, **kwargs)

    def get_download_url(self):
        return reverse(
            "tickets:attachment_download",
            kwargs={"ticket_pk": self.ticket_id, "attachment_pk": self.pk},
        )

    def delete(self, *args, **kwargs):
        file_field = self.file
        result = super().delete(*args, **kwargs)
        if file_field:
            file_field.delete(save=False)
        return result


class TicketEvent(models.Model):
    class EventType(models.TextChoices):
        CREATED = "CREATED", _("Created")
        STATUS_CHANGED = "STATUS_CHANGED", _("Status changed")
        TIER_CHANGED = "TIER_CHANGED", _("Tier changed")
        ASSIGNED = "ASSIGNED", _("Assigned")
        UPDATED = "UPDATED", _("Details updated")
        ESCALATED = "ESCALATED", _("Escalated")
        REPLY_ADDED = "REPLY_ADDED", _("Reply added")
        INTERNAL_NOTE = "INTERNAL_NOTE", _("Internal note")
        RESOLVED = "RESOLVED", _("Resolved")
        REOPENED = "REOPENED", _("Reopened")

    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name="events",
        verbose_name=_("Ticket"),
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ticket_events",
        verbose_name=_("Actor"),
    )
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    from_value = models.CharField(max_length=60, blank=True, default="")
    to_value = models.CharField(max_length=60, blank=True, default="")
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")
        verbose_name = _("Ticket event")
        verbose_name_plural = _("Ticket events")

    def __str__(self):
        return f"{self.get_event_type_display()} on {self.ticket.ticket_number}"

    @property
    def actor_display(self):
        if self.actor:
            return self.actor.get_full_name or self.actor.username
        return self.note or _("System")
