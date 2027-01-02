from django import forms

from .models import WEEKDAYS


class MarkupEditorWidget(forms.Textarea):
    """Admin textarea upgraded to a CodeMirror HTML/markup editor."""

    template_name = "admin/siteconfig/markup_editor.html"

    class Media:
        css = {
            "all": (
                "vendor/codemirror/codemirror.min.css",
                "admin/css/siteconfig_editors.css",
            )
        }
        js = (
            "vendor/codemirror/codemirror.min.js",
            "vendor/codemirror/mode/xml/xml.min.js",
            "vendor/codemirror/mode/css/css.min.js",
            "vendor/codemirror/mode/javascript/javascript.min.js",
            "vendor/codemirror/mode/htmlmixed/htmlmixed.min.js",
            "vendor/codemirror/addon/fold/xml-fold.min.js",
            "vendor/codemirror/addon/edit/closetag.min.js",
            "vendor/codemirror/addon/edit/matchtags.min.js",
            "vendor/codemirror/addon/fold/foldcode.min.js",
            "vendor/codemirror/addon/fold/foldgutter.min.js",
            "vendor/codemirror/addon/fold/brace-fold.min.js",
            "js/siteconfig_editors.js",
        )

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        widget_attrs["class"] = (widget_attrs.get("class", "") + " siteconfig-markup-input").strip()
        return context


class OpeningHoursWidget(forms.Textarea):
    """Visual weekday editor plus a CodeMirror JSON pane for opening hours."""

    template_name = "admin/siteconfig/opening_hours_editor.html"

    class Media:
        css = {
            "all": (
                "vendor/codemirror/codemirror.min.css",
                "vendor/codemirror/addon/fold/foldgutter.min.css",
                "admin/css/siteconfig_editors.css",
            )
        }
        js = (
            "vendor/codemirror/codemirror.min.js",
            "vendor/codemirror/mode/javascript/javascript.min.js",
            "vendor/codemirror/addon/edit/closebrackets.min.js",
            "vendor/codemirror/addon/edit/matchbrackets.min.js",
            "vendor/codemirror/addon/fold/foldcode.min.js",
            "vendor/codemirror/addon/fold/foldgutter.min.js",
            "vendor/codemirror/addon/fold/brace-fold.min.js",
            "js/siteconfig_editors.js",
        )

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        widget_attrs["class"] = (widget_attrs.get("class", "") + " siteconfig-hours-input").strip()
        widget_attrs["data-sc-json"] = "true"
        context["weekdays"] = WEEKDAYS
        return context
