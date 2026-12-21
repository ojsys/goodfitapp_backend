"""Phone verification by SMS code (V2: personal clubs need a verified phone).

Twilio Verify does the sending and checking once TWILIO_* settings are set
(plain HTTPS, like billing.py). Without them, PHONE_DEV_CODES (development)
keeps a code in the cache and logs it; production refuses with sms_unavailable.
"""

import logging
import re
import secrets

import requests
from django.conf import settings
from django.core.cache import cache

log = logging.getLogger(__name__)
API = 'https://verify.twilio.com/v2/Services'


class PhoneError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def normalize(raw):
    """US numbers to E.164: '(718) 555-0142' -> '+17185550142'. Other
    countries must start with '+'."""
    s = (raw or '').strip()
    digits = re.sub(r'\D', '', s)
    if s.startswith('+'):
        if 8 <= len(digits) <= 15:
            return '+' + digits
    elif len(digits) == 10:
        return '+1' + digits
    elif len(digits) == 11 and digits.startswith('1'):
        return '+' + digits
    raise PhoneError('phone', 'Enter a mobile number.')


def masked(phone):
    """'+17185550142' -> '+1 ••• ••• 0142' (Community-Hub)."""
    if not phone:
        return ''
    cc = '+1' if phone.startswith('+1') else phone[:-10] or phone[:3]
    return f'{cc} ••• ••• {phone[-4:]}'


def _twilio():
    return settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN and settings.TWILIO_VERIFY_SID


def _post(path, data):
    try:
        r = requests.post(f'{API}/{settings.TWILIO_VERIFY_SID}/{path}', data=data, timeout=15,
                          auth=(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN))
    except requests.RequestException as e:
        log.warning('Twilio Verify failed: %s', e)
        raise PhoneError('sms_unavailable', 'We couldn’t send a code right now. Try again soon.')
    if r.status_code >= 400:
        log.warning('Twilio Verify %s: %s', r.status_code, r.text[:300])
        if r.status_code == 429:
            raise PhoneError('too_many', 'Too many tries. Wait a few minutes and try again.')
        raise PhoneError('phone', 'That number can’t get texts. Check it and try again.')
    return r.json()


def send_code(phone):
    if _twilio():
        _post('Verifications', {'To': phone, 'Channel': 'sms'})
        return
    if not settings.PHONE_DEV_CODES:
        raise PhoneError('sms_unavailable', 'Phone verification isn’t available yet.')
    code = f'{secrets.randbelow(10**6):06d}'
    cache.set(f'phone-code:{phone}', code, 600)
    log.warning('DEV phone code for %s: %s', phone, code)


def check_code(phone, code):
    code = re.sub(r'\D', '', code or '')
    if len(code) < 4:
        raise PhoneError('code', 'Enter the code we texted you.')
    if _twilio():
        ok = _post('VerificationCheck', {'To': phone, 'Code': code}).get('status') == 'approved'
    else:
        ok = settings.PHONE_DEV_CODES and cache.get(f'phone-code:{phone}') == code
        if ok:
            cache.delete(f'phone-code:{phone}')
    if not ok:
        raise PhoneError('code', 'That code didn’t match. Check it and try again.')
