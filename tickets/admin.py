from django.contrib import admin

from .models import Ticket, TicketAttachment, TicketEvent, TicketMessage, TicketSequence


class TicketMessageInline(admin.TabularInline):
    model = TicketMessage
    extra = 0
    readonly_fields = ("created_at",)


class TicketAttachmentInline(admin.TabularInline):
    model = TicketAttachment
    extra = 0
    readonly_fields = ("uploaded_at", "original_filename")


class TicketEventInline(admin.TabularInline):
    model = TicketEvent
    extra = 0
    can_delete = False
    readonly_fields = ("actor", "event_type", "from_value", "to_value", "note", "created_at")


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        "ticket_number", "subject", "school_name", "tier", "status",
        "priority", "category", "created_by", "created_at", "resolved_at",
    )
    list_filter = ("tier", "status", "priority", "category", "created_at")
    search_fields = ("ticket_number", "subject", "description", "school_name", "reporter_name", "reporter_email")
    readonly_fields = ("ticket_number", "school_name", "created_at", "updated_at", "escalated_at", "resolved_at")
    inlines = (TicketMessageInline, TicketAttachmentInline, TicketEventInline)


@admin.register(TicketSequence)
class TicketSequenceAdmin(admin.ModelAdmin):
    list_display = ("year", "last_number")
