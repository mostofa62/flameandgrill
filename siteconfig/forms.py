from django import forms

from .models import SiteSetting
from .widgets import MarkupEditorWidget, OpeningHoursWidget


class SiteSettingForm(forms.ModelForm):
    class Meta:
        model = SiteSetting
        fields = "__all__"
        widgets = {
            "tagline": MarkupEditorWidget(attrs={"rows": 3}),
            "footer_markup": MarkupEditorWidget(attrs={"rows": 8}),
            "opening_hours": OpeningHoursWidget(attrs={"rows": 12}),
        }
