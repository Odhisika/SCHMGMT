"""Tests for the internal ticketing system: routing, permissions, emails and media."""

import io
import os
import tempfile

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from school.models import School

from .models import Ticket
from .permissions import support_emails, visible_tickets

OWNER_EMAIL = "system.owner@example.com"
SUPPORT_EMAIL = "helpdesk@example.com"
TEMP_MEDIA = tempfile.mkdtemp(prefix="ticket-test-media-")


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_FROM_ADDRESS="SkyLearn <no-reply@example.com>",
    TICKET_SYSTEM_OWNER_EMAIL=OWNER_EMAIL,
    TICKET_SUPPORT_EMAILS=[SUPPORT_EMAIL],
    TICKET_PRIVATE_MEDIA_ROOT=TEMP_MEDIA,
    TICKET_NOTIFICATIONS_ENABLED=True,
)
class TicketWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school_a = School.objects.create(
            name="Greenwood Academy", slug="greenwood", subdomain="greenwood"
        )
        cls.school_b = School.objects.create(
            name="Hillside School", slug="hillside", subdomain="hillside"
        )
        cls.admin_a = User.objects.create_user(
            username="admin_a",
            password="Passw0rd!",
            first_name="Ama",
            last_name="Admin",
            email="ama@greenwood.test",
            school=cls.school_a,
            is_school_admin=True,
        )
        cls.teacher_a = User.objects.create_user(
            username="teacher_a",
            password="Passw0rd!",
            first_name="Tunde",
            last_name="Teacher",
            email="tunde@greenwood.test",
            school=cls.school_a,
            is_teacher=True,
        )
        cls.student_a = User.objects.create_user(
            username="student_a",
            password="Passw0rd!",
            first_name="Kojo",
            last_name="Student",
            email="kojo@greenwood.test",
            school=cls.school_a,
            is_student=True,
        )
        cls.admin_b = User.objects.create_user(
            username="admin_b",
            password="Passw0rd!",
            first_name="Bola",
            last_name="Admin",
            email="bola@hillside.test",
            school=cls.school_b,
            is_school_admin=True,
        )
        cls.superuser1 = User.objects.create_superuser(
            username="root1",
            password="Passw0rd!",
            email="root1@example.com",
            first_name="Root",
            last_name="One",
        )
        cls.superuser2 = User.objects.create_superuser(
            username="root2",
            password="Passw0rd!",
            email="root2@example.com",
            first_name="Root",
            last_name="Two",
        )
        cls.inactive_superuser = User.objects.create_superuser(
            username="root_old",
            password="Passw0rd!",
            email="old@example.com",
            is_active=False,
        )

    def setUp(self):
        mail.outbox = []

    def _create_ticket(self, **kwargs):
        defaults = {
            "school": self.school_a,
            "school_name": self.school_a.name,
            "created_by": self.teacher_a,
            "reporter_name": "Tunde Teacher",
            "reporter_email": self.teacher_a.email,
            "subject": "Cannot log in",
            "description": "My login is failing since morning.",
            "category": Ticket.Category.TEACHER_STUDENT_LOGIN,
        }
        defaults.update(kwargs)
        return Ticket.objects.create(**defaults)

    # --- Model & permissions -------------------------------------------------

    def test_ticket_number_sequence_and_school_snapshot(self):
        t1 = self._create_ticket()
        t2 = self._create_ticket()
        self.assertNotEqual(t1.ticket_number, t2.ticket_number)
        self.assertTrue(t1.ticket_number.startswith("TKT-"))
        self.assertEqual(t1.school_name, self.school_a.name)

        # Deleting the school must not delete resolved records.
        self.school_a.delete()
        t1.refresh_from_db()
        self.assertIsNone(t1.school)
        self.assertEqual(t1.school_name, "Greenwood Academy")

    def test_support_emails_include_owner_and_active_superusers(self):
        emails = support_emails()
        self.assertIn(OWNER_EMAIL, emails)
        self.assertIn(SUPPORT_EMAIL, emails)
        self.assertIn("root1@example.com", emails)
        self.assertIn("root2@example.com", emails)
        self.assertNotIn("old@example.com", emails)

    def test_tenant_and_role_visibility(self):
        ticket = self._create_ticket()
        other = self._create_ticket(
            school=self.school_b,
            school_name=self.school_b.name,
            created_by=self.admin_b,
        )
        self.assertIn(ticket, visible_tickets(self.admin_a))
        self.assertNotIn(other, visible_tickets(self.admin_a))
        self.assertIn(ticket, visible_tickets(self.teacher_a))
        self.assertNotIn(ticket, visible_tickets(self.student_a))
        self.assertIn(other, visible_tickets(self.superuser1))

    # --- Tier 1 submission ---------------------------------------------------

    def test_student_can_create_tier1_ticket_and_admin_is_alerted(self):
        self.client.force_login(self.student_a)
        url = reverse("tickets:create")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "report_as_system_issue")
        self.assertNotContains(response, "SCHOOL_ADMIN_LOGIN")

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {
                "category": Ticket.Category.PASSWORD_RESET,
                "priority": Ticket.Priority.NORMAL,
                "subject": "Forgot student portal ID",
                "description": "Please help me recover my ID.",
            })
        self.assertEqual(response.status_code, 302)
        ticket = Ticket.objects.get(subject="Forgot student portal ID")
        self.assertEqual(ticket.tier, Ticket.Tier.SCHOOL)
        self.assertEqual(ticket.school, self.school_a)
        self.assertEqual(ticket.created_by, self.student_a)
        self.assertEqual(ticket.events.first().event_type, "CREATED")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("ama@greenwood.test", mail.outbox[0].to)
        self.assertNotIn(OWNER_EMAIL, mail.outbox[0].to)

    def test_non_admin_cannot_post_tier2_ticket(self):
        self.client.force_login(self.teacher_a)
        response = self.client.post(reverse("tickets:create"), {
            "category": Ticket.Category.SYSTEM_BUG,
            "priority": Ticket.Priority.HIGH,
            "subject": "System broken",
            "description": "Trying to bypass tier restrictions.",
            "report_as_system_issue": "on",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Ticket.objects.filter(subject="System broken").exists())

    def test_school_admin_can_create_tier2_ticket_and_owner_is_emailed(self):
        self.client.force_login(self.admin_a)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("tickets:create"), {
                "category": Ticket.Category.SYSTEM_BUG,
                "priority": Ticket.Priority.URGENT,
                "subject": "Results page throws 500",
                "description": "Every time I open the results page.",
                "report_as_system_issue": "on",
            })
        self.assertEqual(response.status_code, 302)
        ticket = Ticket.objects.get(subject="Results page throws 500")
        self.assertEqual(ticket.tier, Ticket.Tier.PLATFORM)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        for expected in (OWNER_EMAIL, SUPPORT_EMAIL, "root1@example.com", "root2@example.com", "ama@greenwood.test"):
            self.assertIn(expected, message.to)
        self.assertIn(ticket.ticket_number, message.subject)
        self.assertIn(ticket.get_absolute_url(), message.body)

    # --- Escalation, replies, resolution ------------------------------------

    def test_escalation_sends_tier2_alert_and_blocks_second_escalation(self):
        ticket = self._create_ticket()
        self.client.force_login(self.admin_a)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("tickets:escalate", kwargs={"pk": ticket.pk}),
                {"escalation_reason": "Needs server log inspection"},
            )
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.tier, Ticket.Tier.PLATFORM)
        self.assertEqual(ticket.status, Ticket.Status.ESCALATED)
        self.assertEqual(ticket.escalated_by, self.admin_a)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(OWNER_EMAIL, mail.outbox[0].to)
        self.assertIn("root1@example.com", mail.outbox[0].to)

        second = self.client.post(
            reverse("tickets:escalate", kwargs={"pk": ticket.pk}),
            {"escalation_reason": "Again"},
        )
        self.assertEqual(second.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)

    def test_reply_internal_note_visibility_and_resolution_archive(self):
        ticket = self._create_ticket()
        self.client.force_login(self.admin_a)
        self.client.post(
            reverse("tickets:reply", kwargs={"pk": ticket.pk}),
            {"body": "Internal note about credentials", "is_internal_note": "on"},
        )
        self.client.post(
            reverse("tickets:reply", kwargs={"pk": ticket.pk}),
            {"body": "We have reset your account."},
        )
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("tickets:resolve", kwargs={"pk": ticket.pk}),
                {"resolution_summary": "Password reset completed and verified."},
            )
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.RESOLVED)
        self.assertIsNotNone(ticket.resolved_at)
        self.assertIn("Password reset completed", ticket.resolution_summary)

        # Reporter sees public replies and resolution, not internal notes.
        self.client.force_login(self.teacher_a)
        detail = self.client.get(reverse("tickets:detail", kwargs={"pk": ticket.pk}))
        self.assertContains(detail, "We have reset your account.")
        self.assertNotContains(detail, "Internal note about credentials")
        self.assertContains(detail, "Password reset completed and verified.")

        archive = self.client.get(reverse("tickets:list"), {"status": "RESOLVED", "q": ticket.ticket_number})
        self.assertContains(archive, ticket.ticket_number)

        # CSV export includes the resolved ticket's summary and respects filters.
        archive_csv = self.client.get(reverse("tickets:export"), {"status": "RESOLVED"})
        self.assertEqual(archive_csv.status_code, 200)
        self.assertIn(ticket.ticket_number, archive_csv.content.decode())
        self.assertIn("Password reset completed", archive_csv.content.decode())

        # Reopen clears the resolution.
        self.client.force_login(self.admin_a)
        self.client.post(
            reverse("tickets:status_action", kwargs={"pk": ticket.pk, "action": "reopen"}),
            {"note": "Password reset did not work."},
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.OPEN)
        self.assertEqual(ticket.resolution_summary, "")
        self.assertEqual(ticket.events.last().event_type, "REOPENED")

    def test_priority_and_assignment_updates_are_audited(self):
        ticket = self._create_ticket()
        self.client.force_login(self.admin_a)
        response = self.client.post(reverse("tickets:update", kwargs={"pk": ticket.pk}), {
            "priority": Ticket.Priority.URGENT,
            "assigned_to": str(self.admin_a.pk),
        })
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.priority, Ticket.Priority.URGENT)
        self.assertEqual(ticket.assigned_to, self.admin_a)
        self.assertEqual(
            list(ticket.events.values_list("event_type", flat=True)),
            ["UPDATED", "ASSIGNED"],
        )

    def test_non_admin_cannot_update_status_or_resolve(self):
        ticket = self._create_ticket()
        self.client.force_login(self.teacher_a)
        resp = self.client.post(reverse("tickets:resolve", kwargs={"pk": ticket.pk}),
                                {"resolution_summary": "Done"})
        self.assertEqual(resp.status_code, 302)
        ticket.refresh_from_db()
        self.assertNotEqual(ticket.status, Ticket.Status.RESOLVED)
        self.assertTrue(
            self.client.get(reverse("tickets:detail", kwargs={"pk": ticket.pk}))
            .context["can_manage"] is False
        )

    def test_tenant_isolation_on_ticket_detail(self):
        ticket = self._create_ticket()
        self.client.force_login(self.admin_b)
        self.assertEqual(
            self.client.get(reverse("tickets:detail", kwargs={"pk": ticket.pk})).status_code,
            404,
        )
        self.client.force_login(self.superuser1)
        self.assertEqual(
            self.client.get(reverse("tickets:detail", kwargs={"pk": ticket.pk})).status_code,
            200,
        )

    # --- No-login emergency report ------------------------------------------

    def test_emergency_report_creates_tier2_without_login(self):
        url = reverse("tickets:emergency_report")
        self.assertEqual(self.client.get(url).status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {
                "school": self.school_a.pk,
                "reporter_name": "Ama Admin",
                "reporter_email": "ama@greenwood.test",
                "username": "admin_a",
                "description": "Locked out of the school admin account.",
                "website": "",
            })
        self.assertEqual(response.status_code, 302)
        ticket = Ticket.objects.get(category=Ticket.Category.SCHOOL_ADMIN_LOGIN)
        self.assertEqual(ticket.tier, Ticket.Tier.PLATFORM)
        self.assertIsNone(ticket.created_by)
        self.assertEqual(ticket.reporter_name, "Ama Admin")
        self.assertEqual(ticket.priority, Ticket.Priority.HIGH)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(OWNER_EMAIL, mail.outbox[0].to)
        self.assertIn("root1@example.com", mail.outbox[0].to)

    def test_emergency_report_honeypot_rejects_bots(self):
        response = self.client.post(reverse("tickets:emergency_report"), {
            "school": self.school_a.pk,
            "reporter_name": "Bot",
            "reporter_email": "bot@example.com",
            "description": "Spam",
            "website": "http://spam.example.com",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Ticket.objects.count(), 0)

    # --- Private attachment handling ----------------------------------------

    def test_private_attachments_upload_download_and_access_control(self):
        upload = SimpleUploadedFile(
            "student-record.pdf", b"%PDF-1.4 private student data", content_type="application/pdf"
        )
        self.client.force_login(self.teacher_a)
        response = self.client.post(reverse("tickets:create"), {
            "category": Ticket.Category.STUDENT_RECORD,
            "priority": Ticket.Priority.NORMAL,
            "subject": "Wrong class allocation",
            "description": "See attached record.",
            "attachments": [upload],
        })
        self.assertEqual(response.status_code, 302)
        ticket = Ticket.objects.get(subject="Wrong class allocation")
        attachment = ticket.attachments.get()
        self.assertEqual(attachment.original_filename, "student-record.pdf")
        self.assertTrue(attachment.file.name.startswith(f"tickets/{self.school_a.pk}/"))
        self.assertNotIn("student-record.pdf", attachment.file.name)
        with self.assertRaises(ValueError):
            _ = attachment.file.url
        self.assertTrue(attachment.file.path.startswith(os.path.abspath(TEMP_MEDIA)))
        self.assertNotIn(settings.MEDIA_ROOT, attachment.file.path)

        download_url = attachment.get_download_url()
        # Author and school admin can download.
        self.assertEqual(self.client.get(download_url).status_code, 200)
        self.client.force_login(self.admin_a)
        download = self.client.get(download_url)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(b"".join(download.streaming_content), b"%PDF-1.4 private student data")
        self.assertIn("no-store", download["Cache-Control"])
        self.assertEqual(download["X-Content-Type-Options"], "nosniff")

        # Anonymous and cross-tenant users cannot download.
        self.client.logout()
        self.assertEqual(self.client.get(download_url).status_code, 302)
        self.client.force_login(self.admin_b)
        self.assertEqual(self.client.get(download_url).status_code, 404)
        self.client.force_login(self.superuser1)
        self.assertEqual(self.client.get(download_url).status_code, 200)

    def test_attachment_validation_rejects_executable_and_oversize(self):
        bad = SimpleUploadedFile("malware.exe", b"MZ", content_type="application/octet-stream")
        self.client.force_login(self.teacher_a)
        response = self.client.post(reverse("tickets:create"), {
            "category": Ticket.Category.OTHER_SCHOOL_ISSUE,
            "priority": Ticket.Priority.NORMAL,
            "subject": "Bad file",
            "description": "Executable test",
            "attachments": [bad],
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Ticket.objects.filter(subject="Bad file").exists())

        oversize = SimpleUploadedFile(
            "huge.pdf", b"0" * (10 * 1024 * 1024 + 1), content_type="application/pdf"
        )
        response = self.client.post(reverse("tickets:create"), {
            "category": Ticket.Category.OTHER_SCHOOL_ISSUE,
            "priority": Ticket.Priority.NORMAL,
            "subject": "Huge file",
            "description": "Oversize test",
            "attachments": [oversize],
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Ticket.objects.filter(subject="Huge file").exists())

    # --- Superadmin queue & navigation --------------------------------------

    @override_settings(
        ALLOWED_HOSTS=["admin.localhost", "testserver"],
        ROOT_URLCONF="config.urls_master",
    )
    def test_superadmin_queue_renders_platform_tickets(self):
        platform = self._create_ticket(tier=Ticket.Tier.PLATFORM, status=Ticket.Status.ESCALATED)
        school_only = self._create_ticket(subject="School-only issue")
        self.client.force_login(self.superuser1)
        host = {"SERVER_NAME": "admin.localhost"}
        response = self.client.get(reverse("tickets:support_list"), **host)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, platform.ticket_number)
        self.assertNotContains(response, school_only.ticket_number)

        detail = self.client.get(reverse("tickets:detail", kwargs={"pk": platform.pk}), **host)
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.context["is_superadmin_view"])

        # The login page on the master domain can render the emergency link.
        self.client.logout()
        login = self.client.get(reverse("login"), **host)
        self.assertEqual(login.status_code, 200)
        self.assertContains(login, reverse("tickets:emergency_report"))

    def test_superadmin_queue_still_requires_superuser(self):
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(reverse("tickets:support_list")).status_code, 302)

    def test_navigation_links_exist(self):
        self.client.force_login(self.teacher_a)
        self.assertContains(self.client.get(reverse("home")), reverse("tickets:list"))
        self.client.logout()
        login = self.client.get(reverse("login"))
        self.assertContains(login, reverse("tickets:emergency_report"))

    @override_settings(
        SITE_URL="https://ssm.imperialacademy.edu.gh",
        PUBLIC_DOMAINS=["imperialacademy.edu.gh"],
    )
    def test_ticket_email_link_uses_school_subdomain(self):
        from .emails import ticket_absolute_url

        ticket = self._create_ticket()
        self.assertEqual(
            ticket_absolute_url(ticket),
            f"https://greenwood.imperialacademy.edu.gh/en/tickets/{ticket.pk}/",
        )
