"""The business portal's API (portal/src talks only to these).

Signed in with a session cookie; every POST sends the CSRF token from
GET state/. Each answer carries the whole portal state for the signed-in
person (portal_state.build), so the front end never keeps data of its own.

GET   /api/business/portal/state/            {csrf, state}
POST  /api/business/portal/login/            {email, password}
POST  /api/business/portal/logout/
POST  /api/business/portal/signup/           {name, person, category, address, web, email, password, agree}
POST  /api/business/portal/do/<action>/      see portal_actions.ACTIONS
GET   /api/business/portal/people/?q=        members to invite to the team
POST  /api/business/portal/reach/            {hoods, interests}
"""

from django.contrib.auth import authenticate, login, logout
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import permissions, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import portal_actions as acts
from . import portal_state as ps
from . import services as svc


def _out(request, extra=None, code=200):
    body = {'csrf': get_token(request), 'state': ps.build(request)}
    body.update(extra or {})
    return Response(body, status=code)


def _error(request, e):
    return _out(request, dict({'code': e.code, 'message': e.message}, **e.extra), e.http)


class Base(APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [permissions.AllowAny]


@method_decorator(ensure_csrf_cookie, name='dispatch')
class StateView(Base):
    def get(self, request):
        return _out(request)


@method_decorator(csrf_protect, name='dispatch')
class LoginView(Base):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'

    def post(self, request):
        email = (request.data.get('email') or '').strip().lower()
        user = authenticate(request, username=email, password=request.data.get('password') or '')
        if user is None or not user.is_active:
            return Response({'code': 'login', 'message': 'That email and password don’t match.'}, status=400)
        if not svc.accounts_for(user):
            return Response({'code': 'no_business', 'message': 'We couldn’t find a business account for that '
                             'login. Create one to get started.'}, status=400)
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        for k in ('agf_acct', 'agf_epoch', 'agf_view_as'):
            request.session.pop(k, None)
        return _out(request)


@method_decorator(csrf_protect, name='dispatch')
class LogoutView(Base):
    def post(self, request):
        logout(request)
        return _out(request)


@method_decorator(csrf_protect, name='dispatch')
class SignupView(Base):
    """A new business account and, signed out, its login (work email +
    password). New accounts start unverified, on Partner Starter (billing starts once verified)."""
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'

    def post(self, request):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        from django.core.validators import validate_email
        from django.db import transaction
        from apps.users.models import User
        d = request.data
        person = (d.get('person') or '').strip()
        data = {'name': d.get('name'), 'category': ps.CATEGORY_KEY.get(d.get('category'), 'other'),
                'address': (d.get('address') or '').strip(), 'website': (d.get('web') or '').strip(),
                'agree': d.get('agree'), 'email': (d.get('email') or '').strip().lower()}
        user = request.user if request.user.is_authenticated else None
        try:
            if len(person) < 2:
                raise svc.Denied('person', 'Add your name.', 400)
            if len(data['address']) < 5:
                raise svc.Denied('address', 'Add the address members will come to.', 400)
            svc.check_signup(data)
            with transaction.atomic():
                if user is None:
                    try:
                        validate_email(data['email'])
                    except ValidationError:
                        raise svc.Denied('email', 'Use an email like you@yourstudio.com.', 400)
                    if User.objects.filter(email__iexact=data['email']).exists():
                        raise svc.Denied('email_taken', 'That email already has an A Good Fit login. Log in with it '
                                         'to add your business.', 409)
                    pw = d.get('password') or ''
                    try:
                        validate_password(pw)
                    except ValidationError as e:
                        raise svc.Denied('password', ' '.join(e.messages), 400)
                    parts = person.split(' ')
                    user = User.objects.create_user(email=data['email'], password=pw, first_name=parts[0][:30],
                                                    last_name=' '.join(parts[1:])[:30])
                acct = svc.signup(user, data)
        except svc.Denied as e:
            return Response({'code': e.code, 'message': e.message}, status=e.http)
        if not request.user.is_authenticated:
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        request.session['agf_acct'], request.session['agf_epoch'] = acct.id, acct.session_epoch
        request.session.pop('agf_view_as', None)
        return _out(request, {'message': 'Account created. We’ll verify it within 1 business day.'},
                    status.HTTP_201_CREATED)


@method_decorator(csrf_protect, name='dispatch')
class DoView(Base):
    def post(self, request, action):
        data = request.data if isinstance(request.data, dict) else {}
        try:
            result = acts.run(request, action, data)
        except svc.Denied as e:
            return _error(request, e)
        if isinstance(result, str):
            result = {'message': result}
        return _out(request, result or {})


class PeopleView(Base):
    def get(self, request):
        acct, access = ps.current(request)
        if acct is None or acct.offboarded or ps.viewing(request, acct):
            return Response({'people': []})
        try:
            return Response({'people': acts.people(acts.Ctx(request, acct, access), request.query_params.get('q'))})
        except svc.Denied as e:
            return Response({'code': e.code, 'message': e.message}, status=e.http)


@method_decorator(csrf_protect, name='dispatch')
class ReachView(Base):
    def post(self, request):
        acct, _ = ps.current(request)
        if acct is None:
            return Response({'code': 'signed_out'}, status=401)
        d = request.data
        interests = [ps.INTEREST_KEY.get(i, i) for i in (d.get('interests') or []) if isinstance(i, str)]
        hoods = [h for h in (d.get('hoods') or []) if isinstance(h, str)]
        return Response(svc.reach(hoods, interests))


def _demo_login(request, acct):
    user = ps.demo_user(acct)
    if user is None:
        raise svc.Denied('demo', 'That sample account has no owner.', 404)
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    request.session['agf_acct'], request.session['agf_epoch'] = acct.id, acct.session_epoch
    request.session.pop('agf_view_as', None)


@method_decorator(csrf_protect, name='dispatch')
class DemoLoginView(Base):
    """Prototype sample logins: tap an account, no password. BUSINESS_DEMO only."""

    def post(self, request):
        from django.conf import settings
        from django.http import Http404
        from .models import BusinessAccount
        if not settings.BUSINESS_DEMO:
            raise Http404
        acct = BusinessAccount.objects.filter(pk=request.data.get('account'), name__in=ps.DEMO_ORDER).first()
        if acct is None:
            return Response({'code': 'demo', 'message': 'We couldn’t find a business account with that email.'}, status=400)
        try:
            _demo_login(request, acct)
        except svc.Denied as e:
            return Response({'code': e.code, 'message': e.message}, status=e.http)
        return _out(request)


@method_decorator(csrf_protect, name='dispatch')
class DemoResetView(Base):
    """Settings > Reset sample data: reload the prototype's sample data and
    stay signed in to the same business. BUSINESS_DEMO only."""

    def post(self, request):
        from django.conf import settings
        from django.core.management import call_command
        from django.http import Http404
        from .models import BusinessAccount
        if not settings.BUSINESS_DEMO:
            raise Http404
        acct, _ = ps.current(request)
        name = acct.name if acct else None
        call_command('seed_portal_demo', verbosity=0)
        logout(request)
        acct = BusinessAccount.objects.filter(name=name if name in ps.DEMO_ORDER else 'Lumen Yoga Studio').first()
        if acct:
            _demo_login(request, acct)
        return _out(request, {'message': 'Sample data reset'})
