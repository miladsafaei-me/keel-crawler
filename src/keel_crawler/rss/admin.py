"""Admin classes for the feed watchlist and its staged items. Not registered here.

Registering a model adds admin pages to every host that installs this app, so the
package only ships the classes. A host registers them where it wants the pages:

    from django.contrib import admin
    from keel_crawler.models import FeedSource, FeedItemCandidate
    from keel_crawler.rss.admin import FeedSourceAdmin, FeedItemCandidateAdmin

    admin.site.register(FeedSource, FeedSourceAdmin)
    admin.site.register(FeedItemCandidate, FeedItemCandidateAdmin)

A host that wants a fixed set of categories subclasses ``FeedSourceAdmin`` and sets
``category_choices`` (a list of ``(value, label)``); the field then becomes a select.
"""
from __future__ import annotations

from django import forms
from django.contrib import admin
from django.utils.text import Truncator

from keel_crawler.models import FeedItemCandidate


class FeedSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "url", "weight", "is_active", "last_polled_at", "last_status")
    list_editable = ("weight", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "url", "category")
    readonly_fields = ("last_polled_at", "last_status", "created_at", "updated_at")
    fields = ("name", "url", "category", "weight", "is_active", *readonly_fields)
    list_per_page = 100

    #: ``[(value, label), ...]`` to turn the free-text category into a select. ``None`` keeps free text.
    category_choices: list[tuple[str, str]] | None = None

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "category" and self.category_choices is not None:
            return forms.ChoiceField(
                choices=self.category_choices, required=False, label=db_field.verbose_name.capitalize(),
                help_text="Which section this feed serves. Leave empty for a feed that serves every section.")
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class FeedItemCandidateAdmin(admin.ModelAdmin):
    list_display = ("headline", "source", "status", "published_at", "relevance_score")
    list_filter = ("status", "source__category", "source")
    search_fields = ("title", "link", "summary")
    date_hierarchy = "published_at"
    list_select_related = ("source",)
    readonly_fields = ("guid", "source", "title", "link", "summary", "author", "published_at", "raw",
                       "filter_reason", "created_at", "updated_at")
    fields = ("title", "link", "source", "published_at", "status", "relevance_score", "triage_reason",
              "filter_reason", "summary", "author", "guid", "raw", "created_at", "updated_at")
    actions = ["mark_selected", "mark_discarded"]
    list_per_page = 100

    @admin.display(description="Headline", ordering="title")
    def headline(self, obj):
        return Truncator(obj.title).chars(90)

    def _mark(self, request, queryset, status, label):
        count = queryset.update(status=status)
        self.message_user(request, f"{count} item{'s' if count != 1 else ''} marked {label}.")

    @admin.action(description="Mark as selected")
    def mark_selected(self, request, queryset):
        self._mark(request, queryset, FeedItemCandidate.Status.SELECTED, "selected")

    @admin.action(description="Mark as discarded")
    def mark_discarded(self, request, queryset):
        self._mark(request, queryset, FeedItemCandidate.Status.DISCARDED, "discarded")
