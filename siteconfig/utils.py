from django.apps import apps


def get_site_settings():
    SiteSetting = apps.get_model("siteconfig", "SiteSetting")
    return SiteSetting.get_solo()
