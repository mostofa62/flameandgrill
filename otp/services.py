"""Helpers for storefront password-change OTP."""

from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from siteconfig.utils import get_site_settings

from .models import OtpChallenge, OtpSetting


def send_change_password_code(user):
    setting = OtpSetting.get_solo()
    if not setting.enabled:
        return "disabled", 0
    wait = OtpChallenge.resend_in(user, setting)
    if wait:
        return "cooling", wait
    if OtpChallenge.sends_in_window(user) >= setting.max_sends_per_day:
        return "spent", 0
    challenge, code = OtpChallenge.issue(user, setting)
    context = {
        "site_name": get_site_settings().site_name,
        "recipient": user.email,
        "name": user.get_short_name(),
        "code": code,
        "expires_minutes": setting.expires_minutes,
    }
    subject = "".join(render_to_string("otp/code_subject.txt", context).splitlines()).strip()
    body = render_to_string("otp/code.txt", context)
    message = EmailMultiAlternatives(subject=subject, body=body, to=[user.email])
    message.send(fail_silently=False)
    return "sent", challenge.seconds_left()


def check_change_password_code(user, code):
    setting = OtpSetting.get_solo()
    if not setting.enabled:
        return ""
    challenge = OtpChallenge.current(user)
    if challenge is None:
        return "Ask for a code and check your email first."
    if not challenge.is_live():
        challenge.expire()
        return "That code has run out of time. Ask for another one."
    if challenge.matches(code):
        challenge.consume()
        return ""
    challenge.register_wrong_entry(setting)
    if not challenge.is_live():
        return "Too many tries with that code. Ask for a new one."
    return "That code is not right."
