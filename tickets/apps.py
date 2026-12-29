import os

from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _


class TicketsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tickets"
    verbose_name = _("Support Tickets")

    def ready(self):
        # config/asset_urls.py serves all of MEDIA_ROOT publicly even with
        # DEBUG=False, so private ticket uploads must never live inside it.
        private_root = os.path.abspath(settings.TICKET_PRIVATE_MEDIA_ROOT)
        media_root = os.path.abspath(settings.MEDIA_ROOT)
        if private_root == media_root or private_root.startswith(media_root + os.sep):
            raise ImproperlyConfigured(
                "TICKET_PRIVATE_MEDIA_ROOT must be outside MEDIA_ROOT so ticket "
                "attachments cannot be served publicly."
            )
