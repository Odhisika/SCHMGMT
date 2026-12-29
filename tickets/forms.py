"""Forms for creating, replying to and reporting tickets."""

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from school.models import School
from .models import Ticket
from .permissions import can_create_tier2_ticket
from .storage import (
    ALLOWED_ATTACHMENT_EXTENSIONS,
    MAX_ATTACHMENT_SIZE,
    MAX_ATTACHMENTS_PER_UPLOAD,
    MAX_TICKET_TOTAL_SIZE,
)


class TicketCreateForm(forms.ModelForm):
    """Students/staff only see Tier 1 categories; School Admins also see Tier 2."""

    report_as_system_issue = forms.BooleanField(
        required=False,
        label=_("Report as a system issue to the superadmin / system owner"),
        help_text=_(
            "Use this for system faults or when a School Admin cannot log in. "
            "Available to School Administrators only."
        ),
    )

    class Meta:
        model = Ticket
        fields = ("category", "subject", "description", "priority", "reported_on_behalf_of")
        widgets = {
            "category": forms.Select(attrs={"class": "form-select"}),
            "priority": forms.Select(attrs={"class": "form-select"}),
            "reported_on_behalf_of": forms.Select(attrs={"class": "form-select"}),
            "subject": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": _("Brief summary of the issue"),
            }),
            "description": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 5,
                "placeholder": _("Describe what happened, when, and any steps you already tried"),
            }),
        }

    def __init__(self, *args, user=None, school=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.school = school or getattr(user, "school", None)
        self.is_admin = can_create_tier2_ticket(user)

        if self.is_admin:
            allowed = set(Ticket.TIER_1_CATEGORIES) | set(Ticket.TIER_2_CATEGORIES)
        else:
            allowed = set(Ticket.TIER_1_CATEGORIES)
            self.fields.pop("report_as_system_issue")

        self.fields["category"].choices = [
            (value, label) for value, label in Ticket.Category.choices if value in allowed
        ]
        self.fields["reported_on_behalf_of"].queryset = (
            School.objects.none()
        )
        if self.is_admin and self.school:
            from django.contrib.auth import get_user_model

            self.fields["reported_on_behalf_of"].queryset = get_user_model().objects.filter(
                school=self.school, is_active=True
            )
        else:
            self.fields.pop("reported_on_behalf_of")

    def clean_report_as_system_issue(self):
        flagged = self.cleaned_data.get("report_as_system_issue", False)
        if flagged and not self.is_admin:
            raise ValidationError(_("Only a School Administrator can report a system issue."))
        return flagged

    def clean_category(self):
        category = self.cleaned_data["category"]
        if category in Ticket.TIER_2_CATEGORIES and not self.is_admin:
            raise ValidationError(_("Only a School Administrator can report a system issue."))
        return category

    def clean(self):
        cleaned = super().clean()
        category = cleaned.get("category")
        flagged = cleaned.get("report_as_system_issue", False)
        if flagged and category not in Ticket.TIER_2_CATEGORIES:
            # System-issue checkbox forces a platform-appropriate category.
            if category not in Ticket.TIER_2_CATEGORIES:
                cleaned["category"] = Ticket.Category.OTHER_PLATFORM_ISSUE
        if not flagged and category in Ticket.TIER_2_CATEGORIES:
            cleaned["report_as_system_issue"] = True
        return cleaned

    @property
    def target_tier(self):
        if not self.is_valid():
            return Ticket.Tier.SCHOOL
        category = self.cleaned_data.get("category")
        if self.cleaned_data.get("report_as_system_issue") or category in Ticket.TIER_2_CATEGORIES:
            return Ticket.Tier.PLATFORM
        return Ticket.Tier.SCHOOL


class TicketReplyForm(forms.Form):
    body = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={
            "class": "form-control",
            "rows": 4,
            "placeholder": _("Write a reply"),
        }),
        label=_("Message"),
    )
    is_internal_note = forms.BooleanField(
        required=False,
        label=_("Internal note (hidden from the reporter)"),
    )

    def __init__(self, *args, can_add_internal_note=False, has_files=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_files = has_files
        if not can_add_internal_note:
            self.fields.pop("is_internal_note")

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("body") or "").strip() and not self.has_files:
            raise ValidationError(_("Write a message or attach a file before replying."))
        return cleaned


class TicketActionForm(forms.Form):
    """Small form for status, resolution and escalation actions."""

    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    resolution_summary = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "placeholder": _("What was done to resolve this issue?")}),
        label=_("Resolution summary"),
    )
    escalation_reason = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": _("Why does this need superadmin attention?")}),
        label=_("Reason for escalation"),
    )


class EmergencyTicketForm(forms.Form):
    """No-login form for School Admins locked out of their account."""

    school = forms.ModelChoiceField(
        queryset=School.objects.filter(is_active=True).order_by("name"),
        widget=forms.Select(attrs={"class": "form-select"}),
        label=_("School"),
    )
    reporter_name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control"}),
        label=_("Your full name"),
    )
    reporter_email = forms.EmailField(
        widget=forms.EmailInput(attrs={"class": "form-control"}),
        label=_("Work email address"),
    )
    username = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
        label=_("Admin username (if known)"),
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={
            "class": "form-control",
            "rows": 5,
            "placeholder": _("Describe the login problem or system issue"),
        }),
        label=_("What is happening?"),
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput(), label="")

    def clean_website(self):
        # Honeypot: genuine browsers leave this hidden field empty.
        if self.cleaned_data.get("website"):
            raise ValidationError(_("Submission rejected."))
        return ""


def clean_attachments(files, existing_bytes=0):
    """Validate a list of UploadedFile objects; return (files, errors)."""
    errors = []
    if len(files) > MAX_ATTACHMENTS_PER_UPLOAD:
        return [], [_("You can attach at most %(count)s files.") % {"count": MAX_ATTACHMENTS_PER_UPLOAD}]

    valid = []
    total_bytes = existing_bytes
    for uploaded in files:
        name = uploaded.name or ""
        extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if extension not in ALLOWED_ATTACHMENT_EXTENSIONS:
            errors.append(
                _("%(name)s: unsupported file type. Allowed: %(types)s") % {
                    "name": name,
                    "types": ", ".join(ALLOWED_ATTACHMENT_EXTENSIONS),
                }
            )
            continue
        if uploaded.size > MAX_ATTACHMENT_SIZE:
            errors.append(
                _("%(name)s: file is larger than %(size)s MB.") % {
                    "name": name,
                    "size": MAX_ATTACHMENT_SIZE // (1024 * 1024),
                }
            )
            continue
        if not uploaded.size:
            errors.append(_("%(name)s: file is empty.") % {"name": name})
            continue
        total_bytes += uploaded.size
        if total_bytes > MAX_TICKET_TOTAL_SIZE:
            errors.append(
                _("Attachments for one ticket cannot exceed %(size)s MB in total.") % {
                    "size": MAX_TICKET_TOTAL_SIZE // (1024 * 1024),
                }
            )
            continue
        valid.append(uploaded)
    return valid, errors
