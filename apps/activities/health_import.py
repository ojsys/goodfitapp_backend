"""Connected apps (V2, launch scope): import workouts from Apple Health or
Health Connect so members who record on a watch don't record twice.

The app reads workouts only (never heart health, sleep or anything medical)
and posts them here. Each workout is saved once (source + its id), skipped if
it overlaps an activity the member already has, and stays private
(visibility 'me') unless "Post them to your feed" is on.

POST /api/activities/import/ {source, workouts: [{id, type, start, end,
     distance_m?, calories?, title?}]} -> {imported, skipped}
"""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Activity

MAX_BATCH = 200
KINDS = {'ride', 'run', 'walk', 'hike', 'yoga', 'strength', 'pilates', 'hiit', 'crossfit', 'swim', 'pickleball',
         'tennis', 'class'}
TITLES = {'ride': 'Ride', 'run': 'Run', 'walk': 'Walk', 'hike': 'Hike', 'yoga': 'Yoga', 'strength': 'Strength',
          'pilates': 'Pilates', 'hiit': 'HIIT', 'crossfit': 'CrossFit', 'swim': 'Swim', 'pickleball': 'Pickleball',
          'tennis': 'Tennis', 'class': 'Workout'}


def _overlaps(user, kind, start, end):
    """Already recorded in the app (or imported from the other store)?"""
    slack = timedelta(minutes=10)
    return Activity.objects.filter(user=user, type=kind, start_time__lt=end + slack,
                                   start_time__gt=start - (end - start) - slack).exists()


def import_workouts(user, source, workouts):
    imported = skipped = 0
    visibility = (user.default_visibility or 'followers') if user.health_share else 'me'
    for w in workouts[:MAX_BATCH]:
        ext = str(w.get('id') or '')[:128]
        kind = w.get('type') if w.get('type') in KINDS else 'class'
        start, end = parse_datetime(str(w.get('start') or '')), parse_datetime(str(w.get('end') or ''))
        if not ext or not start or not end or end <= start or end > timezone.now() + timedelta(minutes=5):
            skipped += 1
            continue
        if Activity.objects.filter(user=user, source=source, external_id=ext).exists() or \
                _overlaps(user, kind, start, end):
            skipped += 1
            continue
        seconds = int((end - start).total_seconds())
        try:
            distance = max(0.0, float(w.get('distance_m') or 0))
            calories = int(float(w['calories'])) if w.get('calories') not in (None, '') else None
        except (TypeError, ValueError):
            distance, calories = 0.0, None
        try:
            with transaction.atomic():
                Activity.objects.create(
                    user=user, type=kind, title=(str(w.get('title') or '') or TITLES[kind])[:200],
                    start_time=start, end_time=end, duration=max(1, seconds // 60), moving_time=seconds,
                    elapsed_time=seconds, distance=distance, calories_burned=calories,
                    visibility=visibility, source=source, external_id=ext)
            imported += 1
        except IntegrityError:
            skipped += 1
    user.health_synced_at = timezone.now()
    user.save(update_fields=['health_synced_at'])
    return {'imported': imported, 'skipped': skipped}


class ImportView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        u, d = request.user, request.data
        source = d.get('source')
        if source not in u.HEALTH_SOURCES or u.health_source != source:
            return Response({'code': 'not_connected', 'message': 'Connect it in Settings first.'},
                            status=status.HTTP_409_CONFLICT)
        if not u.health_import:
            return Response({'imported': 0, 'skipped': 0})
        workouts = d.get('workouts')
        if not isinstance(workouts, list):
            return Response({'code': 'workouts', 'message': 'Send a list of workouts.'}, status=400)
        return Response(import_workouts(u, source, workouts))
