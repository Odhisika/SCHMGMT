# SkyLearn Support Tickets — User & Operations Guide

## Who uses what

| Role | What they can do |
| --- | --- |
| Student / Teacher / Non-teaching staff | Log Tier 1 issues for their School Admin, reply to their own tickets, download attachments on their own tickets, search their own resolved archive. |
| School Admin | Manage all tickets for their school, reset teacher/student passwords via the existing audited reset action, set priority/assignee, escalate Tier 1 to Tier 2, resolve with a summary, reopen, **and log Tier 2 system issues directly**. |
| Superadmin / System Owner | Work the Tier 2 queue from the Master Console (`/superadmin/tickets/`), reply, assign, resolve, reopen, and export the archive across all schools. |

Every ticket gets a unique reference (`TKT-YYYY-0001`) and an audit log of status changes, replies, escalations and resolution.

---

## 1. Logging an issue (School portal)

1. Open **Support Tickets** in the sidebar → **Report an Issue**.
2. Pick the category, priority, subject and description. Students and staff only see Tier 1 categories; School Admins also see Tier 2 system categories and the **"Report as a system issue"** toggle.
3. Add screenshots or documents if helpful (max 5 files, 10 MB each, 50 MB total per ticket; images, PDF, Office files, CSV, TXT, ZIP). Attachments are **private** — only people who can view the ticket can download them.
4. Submit. The reference number appears on the ticket page and in the confirmation email.

**Password resets:** For teacher/student password issues, select *Password Reset (Teacher / Student)* and, as School Admin, record the affected user in *Reported on behalf of*. On the ticket detail page use **Reset User Password**, which opens the existing `users/<id>/reset-password/` flow with `PasswordResetAudit`. **Never put passwords or reset links in ticket descriptions, replies or emails.**

---

## 2. Working a ticket

- **Reply** to keep the conversation in one place. Internal notes are only visible to admins and superadmins and are never emailed to the reporter.
- **Mark In Progress / Awaiting Information** to reflect current state.
- **Manage Ticket** panel: update priority and assignment.
- **Escalate to Superadmin / System Owner** (School Admin only, Tier 1 open tickets): requires a reason; changes the ticket to Tier 2 / Escalated and emails the system owner and all active superusers.
- **Mark Resolved**: a resolution summary is required and is kept permanently in the searchable archive.
- **Reopen** a resolved ticket if the issue returns (reason required).

---

## 3. School Admin locked out — no-login report

If a School Admin cannot sign in at all:

1. From the login screen (on the school subdomain or the master domain), select **"School Admin login not working? Report to support"**, or visit `/tickets/report-issue/` directly.
2. Choose the school, enter your name, work email, username (if known) and a description of the problem. Optionally attach a screenshot. **Never enter your password.**
3. Submitting creates a Tier 2 ticket and immediately emails the **system owner and all active superusers**, plus an in-app alert to the school's other admins. You will see a confirmation with the ticket reference.
4. A superuser verifies identity before resetting access. Rate limiting and a honeypot field protect the form.

---

## 4. Superadmin support desk

- Visit **Support Tickets** in the Master Console sidebar (`/superadmin/tickets/`).
- Default view shows the `PLATFORM` queue (system issues and escalations). Tabs cover Escalated, Resolved Archive and All Tickets; search by reference, subject, school or reporter, and filter by status/priority.
- Open a ticket to see its full conversation, internal notes, private attachments and audit log, then reply, change status/priority/assignment, resolve or reopen.
- Resolved issues stay searchable permanently; **Export CSV** from the list downloads the filtered archive.

---

## 5. Email alerts

| Event | Recipients |
| --- | --- |
| Tier 1 created | School admins + reporter |
| Tier 2 created (including no-login lockout) | **System owner + all active superusers** + reporter confirmation |
| Tier 1 escalated to Tier 2 | **System owner + all active superusers** + school admins |
| Reply | Other thread participants (internal notes stay internal) |
| Resolved / reopened | Reporter, participants and the owning support queue |

Emails are sent on `transaction.on_commit`; SMTP failures are logged and never roll back a ticket update.

### Required configuration (`.env`)

```env
# Optional: defaults to the address in EMAIL_FROM_ADDRESS (Brevo from-email)
# TICKET_SYSTEM_OWNER_EMAIL=no-reply@yourdomain.com
# Optional additional addresses, comma-separated:
TICKET_SUPPORT_EMAILS=
TICKET_NOTIFICATIONS_ENABLED=True
# Optional: must remain outside MEDIA_ROOT
# TICKET_PRIVATE_MEDIA_ROOT=/path/to/private_ticket_media
```

By default the Tier 2 alert goes to the existing Brevo from-email address (`no-reply@lig.com.gh` in production `.env`), and all active superusers are added automatically. Run `./venv/bin/python manage.py send_test_email you@example.com` to verify SMTP delivery.

---

## 6. Private attachments & backups

- Ticket uploads are stored under `TICKET_PRIVATE_MEDIA_ROOT` (default `BASE_DIR/private_ticket_media`), **outside `MEDIA_ROOT`**, because `config/asset_urls.py` serves `MEDIA_ROOT` publicly even when `DEBUG=False`.
- Filenames are UUIDs; original filenames are kept in the database. There is no public media URL — downloads go through a login-required, permission-checked view with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff` and no-store headers.
- Allowed extensions: `png, jpg, jpeg, webp, gif, pdf, doc, docx, xls, xlsx, csv, txt, zip`. Maximum 10 MB per file, 5 files per submission, 50 MB total per ticket.
- **Operations:** include `private_ticket_media/` in the production backup job alongside the database and `media/`. `compose.yaml` mounts `./private_ticket_media:/app/private_ticket_media` so Docker deployments persist the files; `deploy.sh` prints a backup reminder. Keep directory permissions restricted to the app user. Resolved tickets and their attachments are retained permanently in the searchable archive.
