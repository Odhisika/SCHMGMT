from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.conf.urls.i18n import i18n_patterns

from django.views.i18n import JavaScriptCatalog

from config.asset_urls import media_urlpatterns

# Super Admin / Master Console URLs
# This file is ONLY loaded when accessing via the Admin Domain (e.g. admin.localhost)

admin.site.site_header = "SkyLearn Master Console"

urlpatterns = [
    # JavaScript Catalog for i18n
    path("jsi18n/", JavaScriptCatalog.as_view(), name="javascript-catalog"),

    # Support ticket desk (before the general superadmin include)
    path("superadmin/tickets/", include("tickets.urls")),
    # No-login lockout form reachable from the master-domain login page
    path("tickets/", include("tickets.urls_emergency")),

    # Direct access to Super Admin Portal at root
    path("", include("superadmin.urls")),
    # Also support /superadmin/ for muscle memory
    path("superadmin/", include("superadmin.urls")),

    # We still need authentication
    path("accounts/", include("accounts.urls")),
    path("resources/", include("resources.urls")),
    path("attendance/", include("attendance.urls")),
    path("fees/", include("fees.urls")),

    # Django Admin for low-level debugging
    path("django-admin/", admin.site.urls),

    # i18n support
    path("i18n/", include("django.conf.urls.i18n")),
]

# Language-prefixed versions (LocaleMiddleware may redirect to /en/...).
urlpatterns += i18n_patterns(
    path("superadmin/tickets/", include("tickets.urls")),
    path("tickets/", include("tickets.urls_emergency")),
    path("", include("superadmin.urls")),
    path("superadmin/", include("superadmin.urls")),
    path("accounts/", include("accounts.urls")),
    path("resources/", include("resources.urls")),
    path("attendance/", include("attendance.urls")),
    path("fees/", include("fees.urls")),
)

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Uploaded files must keep working when DEBUG is False.
urlpatterns += media_urlpatterns()
