from django.urls import path

from . import webhooks

app_name = "email_webhooks"

urlpatterns = [
    path("webhooks/mailjet/", webhooks.mailjet_webhook, name="mailjet_webhook"),
    path("webhooks/mailtrap/", webhooks.mailtrap_webhook, name="mailtrap_webhook"),
    path("webhooks/brevo/", webhooks.brevo_webhook, name="brevo_webhook"),
]
