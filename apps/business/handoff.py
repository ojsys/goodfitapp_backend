"""Business mode from the app (V2: an Instagram-style switch in You).

One login: a member's business accounts are BusinessMember rows on the same
User. The portal uses a session cookie, the app uses JWTs, so switching hands
the app's sign-in to the browser with a one-time link:

GET  /api/business/mine/       (JWT) the member's business accounts
POST /api/business/handoff/    (JWT) {next?} -> {url}; valid 60 s, single use
GET  /business/handoff/<token> (browser) signs the session in, opens the portal
"""

import secrets

from django.contrib.auth import login
from django.core.cache import cache
from django.http import HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.models import User

from .models import BusinessMember

TTL = 60


def accounts(user):
    rows = (BusinessMember.objects.filter(user=user, account__offboarded_at__isnull=True)
            .select_related('account', 'account__club').order_by('created_at'))
    return [{'id': m.account_id, 'name': m.account.name, 'initials': m.account.initials,
             'color': m.account.tile_color or (m.account.club.color if m.account.club_id else '') or '#164A3A',
             'role': m.get_role_display()} for m in rows]


class MineView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response({'accounts': accounts(request.user)})


class HandoffView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        nxt = request.data.get('next') or '/business'
        if not str(nxt).startswith('/business'):
            nxt = '/business'
        token = secrets.token_urlsafe(32)
        cache.set(f'biz-handoff:{token}', {'user': request.user.id, 'next': nxt}, TTL)
        return Response({'url': request.build_absolute_uri(f'/business/handoff/{token}')})


def redeem(request, token):
    """Browser side: sign in once, then open the portal (or its sign-up)."""
    data = cache.get(f'biz-handoff:{token}')
    cache.delete(f'biz-handoff:{token}')
    if not data:
        return HttpResponseRedirect('/business')
    user = User.objects.filter(pk=data['user'], is_active=True).first()
    if user is None:
        return HttpResponseRedirect('/business')
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    nxt = data['next']
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        nxt = '/business'
    return HttpResponseRedirect(nxt)
