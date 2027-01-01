"""The emailed code that stands in for the old password on the storefront.

Two calls, both asked by the change-password page: send one, and take one back. The numbers that
control them (length, expiry, waiting time, tries) live in the ``OtpSetting`` row the admin edits,
read at the moment they matter so a change takes effect without a restart.
"""

from notifications.outbox import send_otp_code

from .models import OtpChallenge, OtpSetting


def send_change_password_code(user):
    """Email a code, or say why this account cannot have one right now.

    Returns ``(state, seconds)``; the page does the wording, because "ask again in 40 seconds"
    and "no codes left today" belong in a template rather than here.
    """
    setting = OtpSetting.get_solo()
    if not setting.enabled:
        return "disabled", 0
    wait = OtpChallenge.resend_in(user, setting)
    if wait:
        return "cooling", wait
    if OtpChallenge.sends_in_window(user) >= setting.max_sends_per_day:
        return "spent", 0
    challenge, code = OtpChallenge.issue(user, setting)
    if not send_otp_code(user.email, code, setting.expires_minutes, name=user.get_short_name()):
        return "failed", 0
    return "sent", challenge.seconds_left()


def check_change_password_code(user, code):
    """Match the digits a form was given against the live code.

    Returns "" when they will do, otherwise the sentence to show. An exhausted or out-of-date
    code is closed here so it stops counting as a live one.
    """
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
