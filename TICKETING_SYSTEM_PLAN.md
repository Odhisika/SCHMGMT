;# Plan: Internal Ticketing & Complaint System

**Status:** Implemented — SMTP connection verified, owner email & permanent retention confirmed; pending full test-suite pass and rollout  
**Target launch:** Q1 2027  
**For review:** Francis, Kayy, management

---

## 1. Objective

Give students and staff a professional, traceable way to log internal issues for their **School Admin** to resolve, and give **School Admins** a direct route to the **Superadmin / System Owner** for school-admin lockouts and system faults — with a permanent record of how each issue was resolved.

Success looks like:
- Every issue gets a unique reference number and a clear status from "logged" to "resolved".
- Nothing gets lost in WhatsApp/phone calls — there is one official trail.
- Resolved issues stay searchable as an audit/knowledge archive.
- The **system owner email address** and superusers are alerted for every Tier 2 issue, including when a School Admin cannot log in at all.
- Attached evidence is private: only people allowed to see the ticket can download it.

---

## 2. Scope & Definitions (agreed)

| Decision | Choice |
| --- | --- |
| Who logs Tier 1 tickets | **Students, teachers, non-teaching staff** → routed to their **School Admin** |
| Who resolves Tier 1 | **School Admin** — teacher/student password resets, login help, school-level corrections |
| Who logs Tier 2 tickets | **School Admin only** — system issues to superuser / system owner, or escalation of a Tier 1 ticket |
| Who resolves Tier 2 | **Superadmin / System Owner** |
| Locked-out School Admin | **No-login emergency report form** (School Admin identity details, creates Tier 2) |
| Alerts | **System owner email + all superusers** on Tier 2; school admins + reporter on Tier 1 |
| Attachments | **Included in Q1**, stored privately and served through an auth-checked download view |
| Launch version | **Core workflow + email alerts** (no SLA timers, CSAT, or canned replies in Q1) |

### Two queues, one system

**Tier 1 — School-level issues (resolved by School Admin)**
- Student / teacher / staff login problems and **password resets** (School Admin uses the existing `users/<id>/reset-password/` action in `accounts/urls.py`, backed by `PasswordResetAudit` in `accounts/models.py:767-790`).
- Student record, class, result, timetable, or fee issues the school can fix itself.
- Submitted by a student, teacher or staff member; School Admins can also log one on someone's behalf.

**Tier 2 — Platform / superadmin issues (resolved by Superadmin & System Owner)**
- **School Admin login not working** (password reset, locked account, missing school link, subdomain issue).
- System faults, bugs, broken features, data loss, or anything a school cannot fix.
- **Only a School Admin can create a Tier 2 ticket** — either directly as a system issue, by escalating a Tier 1 ticket, or through the no-login emergency form.
- **System owner and all superusers are emailed** and attend to it in the Super Admin Portal.

> Students and staff have **no** path to Tier 2: their "System issue" option is not exposed. If they report a platform problem, their School Admin triages it and escalates if needed.

---

## 3. How This Fits the Existing System

Findings from the codebase that shape the design:

- **Roles are boolean flags on `accounts.User`** (`is_school_admin`, `is_superuser`, `is_teacher`, `is_student`, `is_non_teaching_staff`, etc.), not Django Groups/Permissions. Authorization uses decorators in `accounts/decorators.py` (`@admin_required`, `@school_admin_required`, `@lecturer_required`, `@student_required`) plus `@user_passes_test` for superadmin views. We follow the same pattern — no new role system.
- **Multi-tenancy is school-scoped:** `request.school` comes from `school.middleware.SchoolMiddleware`, which also enforces that non-superusers only access their own school. Every ticket query will be explicitly filtered by school as well (defence in depth).
- **Password-reset workflow already exists:** `accounts/urls.py` has `users/<id>/reset-password/`; `accounts/models.py` has `PasswordResetAudit`; `accounts/middleware.py:32-44` has `TemporaryPasswordMiddleware` for `must_change_password`. Tier 1 password-reset tickets link to this existing action rather than duplicating it — **never put passwords or reset tokens in ticket messages or emails**.
- **Three URL configurations** exist: `config/urls.py`, `config/urls_public.py` (school domains), `config/urls_master.py` (master/admin domains). Ticket routes must be registered in the relevant ones.
- **Navigation is role-gated** in `templates/sidebar.html` (school portal) and `templates/superadmin/base_superadmin.html` (master console).
- **Reusable building blocks:** `core.notifications` for tenant-safe in-app alerts; `core.utils.send_html_email` and `accounts.utils.EmailThread` for email; `FileExtensionValidator` pattern from `resources/models.py`; `ActivityLog` / `PasswordResetAudit` for audit conventions; `core.testing.DemoDataTestCase` and `core/test_notifications.py` for test conventions; `School.support_email` / `School.subdomain` in `school/models.py:25-123`.
- **No existing ticket/complaint/messaging system.** This will be a self-contained new app.

---

## 4. Proposed Data Model (new `tickets` Django app)

### `Ticket`
| Field | Purpose |
| --- | --- |
| `ticket_number` | Unique human-readable reference, e.g. `TKT-2027-0001`, shown to reporters and in emails |
| `school` | FK to `school.School` (`SET_NULL` + `school_name` snapshot so resolved records survive school deletion) |
| `tier` | `SCHOOL` (Tier 1) or `PLATFORM` (Tier 2) — determines owning queue; server-enforced to `PLATFORM` only for School Admin submissions |
| `created_by` | FK to `accounts.User`, nullable (`SET_NULL` + `reporter_name` / `reporter_email` snapshots) — nullable so a **locked-out School Admin** can submit via the emergency form |
| `reported_on_behalf_of` | Optional FK to `accounts.User` (e.g. School Admin logging a student's issue) |
| `assigned_to` | FK to `accounts.User`, nullable |
| `status` | `OPEN`, `IN_PROGRESS`, `AWAITING_INFO`, `ESCALATED`, `RESOLVED` |
| `priority` | `LOW`, `NORMAL`, `HIGH`, `URGENT` |
| `category` | See routing table below (constants first; configurable categories later) |
| `subject`, `description` | The issue itself |
| `escalation_reason`, `escalated_by`, `escalated_at` | Context for Tier 1 → Tier 2 escalation |
| `resolution_summary`, `resolved_by`, `resolved_at` | **Required** to mark resolved — keeps the "what was done" record |
| `created_at`, `updated_at` | Timestamps |

### Category → default tier routing
| Tier 1 (School Admin resolves) | Tier 2 (Superadmin / System Owner resolves — **School Admin only**) |
| --- | --- |
| `PASSWORD_RESET` (teacher/student/staff) | `SCHOOL_ADMIN_LOGIN` (admin locked out) |
| `TEACHER_STUDENT_LOGIN` | `SYSTEM_BUG` / `PLATFORM_ERROR` |
| `STUDENT_RECORD` / `CLASS_ALLOCATION` | `PLATFORM_ACCESS` / `SUBDOMAIN_ISSUE` |
| `RESULTS_CORRECTION` | `DATA_LOSS` |
| `TIMETABLE` / `FEES_ISSUE` | `OTHER_PLATFORM_ISSUE` |
| `OTHER_SCHOOL_ISSUE` | |

Tier 2 categories are hidden from non-admin submitters in the UI **and** rejected server-side if a non-admin posts them. A School Admin can also escalate any Tier 1 ticket to Tier 2 with a required reason.

### `TicketMessage` — threaded discussion
`ticket` FK, `author` FK (nullable for emergency-form follow-ups), `body`, `is_internal_note` (bool), `created_at`.  
Internal notes let school admins and superadmins coordinate without exposing internal commentary in the reporter-facing thread. Internal notes are **not emailed** to the reporter.

### `TicketAttachment` — evidence / screenshots (private media)
`ticket` FK, `message` FK (optional), `file` (`FileField` using a private storage path), `uploaded_by` (nullable), `original_filename`, `uploaded_at`. See Section 7 for media handling.

### `TicketEvent` — immutable audit trail
`ticket` FK, `actor` FK (nullable), `event_type` (`CREATED`, `STATUS_CHANGED`, `TIER_CHANGED`, `ASSIGNED`, `ESCALATED`, `REPLY_ADDED`, `RESOLVED`, `REOPENED`), `from_value`, `to_value`, `note`, `created_at`.  
Append-only. Makes the archive trustworthy for management review.

### Status flow
```
OPEN ──► IN_PROGRESS ──► AWAITING_INFO ──► (back to IN_PROGRESS)
  │            │
  │            ├──► ESCALATED / Tier 2 (superadmin queue, School Admin only)
  │            │
  └────────────┴──► RESOLVED (requires resolution summary)
                       │
                       └──► OPEN (reopen, reason required)
```
Every transition writes a `TicketEvent`. Resolving requires a non-empty `resolution_summary` and sets `resolved_at` / `resolved_by`.

---

## 5. Permissions Matrix

| Action | Student / Teacher / Staff | School Admin | Superadmin |
| --- | --- | --- | --- |
| Create Tier 1 ticket | Yes | Yes (can log on behalf of others) | Yes |
| Create Tier 2 ticket (system issue) | **No** | **Yes** | Yes |
| Submit via no-login lockout form | No | **Yes** (locked-out admins) | — |
| View tickets | **Only tickets they created** | All tickets of their own school | All tickets across all schools |
| Reply | Own tickets | Own school's tickets | All tickets |
| Add internal note | No | Own school's tickets | All tickets |
| Change status / priority / assign | No | Own school's tickets | All tickets |
| Escalate Tier 1 → Tier 2 | No | Own school's tickets | — |
| Resolve / reopen | No | Own school's tickets | All tickets |
| Download attachments | Own tickets only | Own school's tickets only | All tickets |
| View resolved archive & search | Own tickets only | Own school only | All schools |

Implementation: `@login_required` + existing role decorators; `@user_passes_test(lambda u: u.is_superuser)` for superadmin views; a small `tickets/permissions.py` (`can_view_ticket`, `can_manage_ticket`, `visible_tickets`, `can_create_tier2_ticket`) used on every list, detail, create, reply, and download view. No access via URL guessing or ID enumeration.

---

## 6. User Experience & Screens

### School portal (`/tickets/`)
1. **Ticket list** — status tabs (`Open`, `In Progress`, `Escalated`, `Resolved Archive`) plus `My Tickets` for non-admin reporters; search by reference/subject, filters by category, priority, tier and date range; open-ticket counter.
2. **New ticket form**
   - **Students / teachers / staff:** Tier 1 categories only, subject, description, priority, optional attachments, optional "on behalf of" (staff reporting a student issue). Confirmation shows the ticket reference and who will handle it (School Admin).
   - **School Admin:** same form **plus** a clearly separated **"Report a system issue to support"** section with Tier 2 categories (system bug, admin login, platform access) that emails the system owner and superusers.
3. **Ticket detail** — reference, tier/status/priority badges, reporter, dates, resolution summary when resolved, threaded replies, internal-note toggle (staff only), private attachment list, complete event history. Action buttons: *Reply*, *Mark In Progress*, *Request Info*, *Reset User Password* (Tier 1 password-reset tickets → existing admin reset view), *Escalate to Superadmin* (School Admin only, reason required), *Resolve* (summary required), *Reopen*.
4. **Resolved archive** — permanent, searchable record of resolved issues for the school.

Navigation: **"Support Tickets"** in `templates/sidebar.html` (School Admin) and a compact **"Report an Issue"** link for students/staff; **"Support Tickets"** in `templates/superadmin/base_superadmin.html`.

### No-login emergency form (`/tickets/report-issue/`)
For **"the School Admin's login is not working"**:
- Accessible **without logging in**, on the school's subdomain (and from the master domain).
- Fields: school (auto-detected from subdomain or selected), School Admin name, work email/phone, admin username if known, description, optional screenshot. Issue type fixed to `SCHOOL_ADMIN_LOGIN` / `PLATFORM_ACCESS` → **Tier 2**.
- Creates a Tier 2 ticket with `created_by=None` and reporter snapshots → immediately emails the **system owner and all superusers**, plus in-app alert to that school's other admins.
- Anti-abuse: rate limiting per IP/school, honeypot or simple captcha, field validation, and no password fields. Superadmin verifies the reported admin's identity before any account change.

### Superadmin console (`/superadmin/tickets/`)
- Default queue: `PLATFORM` tier (`OPEN` / `ESCALATED`), with tabs for All Open / All Tickets / Resolved Archive, filterable by school, priority and category. Read-only oversight of Tier 1 tickets for reporting.
- Detail view: school name, reporter contact, full conversation + internal notes + audit trail; actions to reply, request info, assign, resolve, or reopen.

UI follows `.better-web-ui.md`: Bootstrap 5, `static/css/design-system.css`, restrained navy/blue academic palette, clear status badges, touch-friendly controls, and `gettext_lazy` strings consistent with the project.

---

## 7. Media & Attachment Handling (decided: do it in Q1)

`config/asset_urls.py:18-36` serves **all of `MEDIA_ROOT` publicly** via `django.views.static.serve` (needed when `DEBUG=False`). Ticket evidence (screenshots of results, fees, student records, login errors) must not be exposed that way.

Design:
- **Private storage location:** `TICKET_PRIVATE_MEDIA_ROOT` (default `BASE_DIR / "private_ticket_media"`, overridable via `.env`), **outside `MEDIA_ROOT`**, so `media_urlpatterns()` can never reach it. Uploads go to `tickets/<school_id>/<year>/<month>/<uuid>.<ext>` via a custom Django `FileSystemStorage` subclass; the user's original filename is stored only in `TicketAttachment.original_filename`.
- **Controlled download:** `GET /tickets/attachments/<ticket_id>/<attachment_id>/download/` behind `@login_required` + `can_view_ticket(user, ticket)`. Resolve the file path from the DB record only (never from user-supplied path); return `FileResponse` with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, and `Cache-Control: private, no-store`.
- **Upload validation:** `FileExtensionValidator` allowlist (png, jpg, jpeg, webp, gif, pdf, doc, docx, xls, xlsx, csv, txt, zip), max 10 MB per file, max 5 files per message/ticket submission, total per-ticket cap (e.g. 50 MB), CSRF-protected POST, and `require_POST` on upload/download actions.
- **Lifecycle:** attachments are retained with the resolved archive; deletion of files happens only via a superadmin-restricted ticket delete (model `delete()` / `post_delete` signal cleaning up the file, following `resources/models.py`).
- **Backups:** include `private_ticket_media/` in the production backup job alongside `db.sqlite3` / Postgres and `media/`. Note in `deploy.sh` / deployment docs.

---

## 8. Notifications & Email Alerts

**In-app (school side):** reuse `core.notifications.notify_admins(school, ...)` with a direct link to the ticket (tenant-safe). For Tier 2 tickets with `created_by=None` (lockout form), notify all school admins of that school so they know a lockout report was filed.

**Email (via `core.utils.send_html_email` / `accounts.utils.EmailThread`, templates in `templates/tickets/emails/`):**

| Event | Recipients |
| --- | --- |
| Tier 1 ticket created | Reporter (confirmation with reference) + that school's admins |
| Tier 2 ticket created (incl. no-login lockout form) | **System owner + all superusers** + reporter confirmation |
| Tier 1 escalated to Tier 2 | **System owner + all superusers** + that school's admins |
| Reply added | Other thread participants (internal notes excluded from reporter emails) |
| Resolved / reopened | Reporter + involved admins; superusers and system owner for Tier 2 |

Configuration in `config/settings.py` (from `.env`):
- `TICKET_SYSTEM_OWNER_EMAIL` — system owner address, always copied on Tier 2. Defaults to the address in `EMAIL_FROM_ADDRESS` (the existing Brevo from-email, `no-reply@lig.com.gh` in production); override in `.env` if a separate support mailbox is wanted. A missing value is logged as a configuration error.
- `TICKET_SUPPORT_EMAILS` — optional extra support addresses.
- Superuser recipients gathered dynamically from `User.objects.filter(is_superuser=True, is_active=True).exclude(email="")`, so new superusers are covered automatically.
- `TICKET_NOTIFICATIONS_ENABLED` — silences ticket emails in staging/tests.
- `TICKET_PRIVATE_MEDIA_ROOT` — private attachment directory (Section 7).

Emails include the ticket number, school, status, short summary and an absolute link to the right school subdomain (built from `settings.SITE_URL` / `School.subdomain`). Send on `transaction.on_commit` so an SMTP failure never rolls back a ticket update; log failures.

> Note: `core.notifications.notify()` requires a school-scoped recipient, so superadmins (normally `school=None`) receive **email** alerts rather than in-app bell notifications in Q1. Extending in-app notifications to superadmins can be a later improvement.

---

## 9. Implementation Phases (Q1 2027)

| Phase | Work | Exit criteria |
| --- | --- | --- |
| **0. Sign-off** (Dec 2026 – early Jan) | Confirm owner address (default: Brevo from-email), permanent retention and SMTP mailbox | Confirmed by Francis |
| **1. Foundation** | `tickets` app, models, migrations (school/tier/status indexes), Django admin registration, permission helpers, private storage class, state-machine & tenant tests | `manage.py test tickets` green; migration reversible |
| **2. School workflow** | Forms & views for create/list/detail/reply/status/resolve/escalate/reopen, role-restricted Tier 2 creation, password-reset handoff, private attachment upload + download, sidebar links, in-app alerts | School admin completes Tier 1 and Tier 2 lifecycles in UAT |
| **3. Superadmin desk, emergency form & email** | Superadmin queue & detail views, no-login lockout form with rate limiting, HTML emails to owner + superusers, master-console sidebar link | Lockout scenario, private-media access control, and all email triggers verified with real SMTP |
| **4. Archive, polish & rollout** | Resolved-issue search/export, dashboard counters, UI polish, user guide (`TICKETING_USER_GUIDE.md`), pilot with 2 schools, staged rollout, backup job updated for private media | Pilot schools sign off; launch notes ready |

Testing follows existing conventions (`django.test.TestCase`, `DemoDataTestCase`, two-school isolation tests modelled on `core/test_notifications.py`), covering: cross-school access denial, reporter-only visibility, **non-admin cannot create Tier 2**, permissions on every action, status/tier transitions, required resolution summary, emergency-form creation, **private attachment upload/download authorization and file-type/size rejection**, and email dispatch to owner + superusers.

---

## 10. Remaining Decisions / Pre-launch Checks

1. **System owner email address:** resolved — defaults to the existing Brevo from-email (`no-reply@lig.com.gh`); override with `TICKET_SYSTEM_OWNER_EMAIL` in `.env` if a separate mailbox is preferred.
2. **SMTP verification:** Brevo SMTP connection (`smtp-relay.brevo.com:587`, TLS) verified with `django.core.mail.get_connection().open()`; optional `manage.py send_test_email you@example.com` to confirm inbox delivery.
3. **Record retention period:** resolved — permanent searchable archive; `SET_NULL` + snapshots keep records intact even if a school is deleted.
4. **No new roles/permissions groups:** we keep the existing boolean-flag pattern for consistency and minimal risk to existing screens.

Deferred to post-Q1: SLA timers, automated reminders, escalation timeouts, CSAT surveys, canned replies, knowledge base, WhatsApp/SMS intake.

---

**Next step:** confirm the full test suite is green, commit the changes and run `./deploy.sh` to roll out.
