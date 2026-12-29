"""Private storage for ticket attachments.

The project serves ``MEDIA_ROOT`` publicly through ``config/asset_urls.py``
(needed when ``DEBUG=False``). Ticket evidence can contain student records,
fees or login details, so it is stored in a separate directory outside
``MEDIA_ROOT`` and only ever handed out through a permission-checked view.
"""

import os
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible
from django.utils import timezone


ALLOWED_ATTACHMENT_EXTENSIONS = [
    "png", "jpg", "jpeg", "webp", "gif",
    "pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "zip",
]
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB per file
MAX_ATTACHMENTS_PER_UPLOAD = 5
MAX_TICKET_TOTAL_SIZE = 50 * 1024 * 1024  # 50 MB per ticket


@deconstructible
class PrivateTicketStorage(FileSystemStorage):
    """File system storage with no public URL, outside MEDIA_ROOT.

    The location is resolved from ``TICKET_PRIVATE_MEDIA_ROOT`` on each use so
    settings overrides (e.g. in tests or a different deployment path) take
    effect without baking an absolute path into migrations.
    """

    def __init__(self, location=None, **kwargs):
        self._configured_location = location
        super().__init__(location=location, **kwargs)

    @property
    def location(self):
        configured = self._configured_location or getattr(
            settings, "TICKET_PRIVATE_MEDIA_ROOT", None
        ) or os.path.join(settings.BASE_DIR, "private_ticket_media")
        return os.path.abspath(configured)

    @location.setter
    def location(self, value):
        self._configured_location = value

    @property
    def base_url(self):
        # Deliberately empty: ticket attachments are never served from a URL.
        return ""

    def url(self, name):
        # Fail loudly rather than risk generating a public media URL.
        raise ValueError("Ticket attachments are private and have no public URL.")


def private_ticket_upload_to(instance, filename):
    """Build a collision-free path with no user-controlled filename."""
    school_id = getattr(instance.ticket, "school_id", None) or "global"
    extension = os.path.splitext(filename or "")[1].lower().lstrip(".")
    safe_name = f"{uuid.uuid4().hex}"
    if extension:
        safe_name = f"{safe_name}.{extension}"
    now = timezone.now()
    return f"tickets/{school_id}/{now:%Y/%m}/{safe_name}"
