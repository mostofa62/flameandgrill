from django import forms

from .models import WEEKDAYS


class MarkupEditorWidget(forms.Textarea):
    """Lightweight admin markup editor: monospace source with a live preview tab."""

    template_name = "admin/siteconfig/markup_editor.html"

    class Media:
        css = {"all": ("admin/css/siteconfig_editors.css",)}
        js = ("js/siteconfig_editors.js",)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        widget_attrs["class"] = (widget_attrs.get("class", "") + " siteconfig-markup-input").strip()
        widget_attrs["data-sc-markup"] = "true"
        return context


class OpeningHoursWidget(forms.Textarea):
    """Visual weekday editor plus a plain-text JSON pane for opening hours."""

    template_name = "admin/siteconfig/opening_hours_editor.html"

    class Media:
        css = {"all": ("admin/css/siteconfig_editors.css",)}
        js = ("js/siteconfig_editors.js",)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        widget_attrs["class"] = (widget_attrs.get("class", "") + " siteconfig-hours-input").strip()
        widget_attrs["data-sc-json"] = "true"
        context["weekdays"] = WEEKDAYS
        return context
