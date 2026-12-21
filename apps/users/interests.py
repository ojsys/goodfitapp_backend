"""The one interests list (V2, Dec 18 2026).

Shared by onboarding and Edit Profile, in the order the app shows them
(v2main/v2/screens/Onboarding-Interests.dc.html). The Flutter app keeps the
same keys in lib/models/interests.dart. Members pick 1 to MAX_INTERESTS.
"""

MAX_INTERESTS = 5

# key -> label. The first ten show first; the rest sit behind "More".
INTEREST_LABELS = {
    'running': 'Running',
    'cycling': 'Cycling',
    'strength': 'Strength',
    'yoga': 'Yoga',
    'hiking': 'Hiking',
    'walking': 'Walking',
    'pickleball': 'Pickleball',
    'skating': 'Skating',
    'rollerblading': 'Rollerblading',
    'athome': 'At-home & indoor',
    'pilates': 'Pilates',
    'hiit': 'HIIT',
    'crossfit': 'CrossFit',
    'swimming': 'Swimming',
    'tennis': 'Tennis',
    'dance': 'Dance',
}

INTERESTS = tuple(INTEREST_LABELS)


# Interest -> the Record activity it starts (interests with no recordable
# activity, like pickleball or tennis, are skipped).
INTEREST_TO_KIND = {
    'cycling': 'ride', 'running': 'run', 'yoga': 'yoga', 'walking': 'walk', 'hiking': 'hike',
    'strength': 'strength', 'pilates': 'pilates', 'hiit': 'hiit', 'crossfit': 'crossfit', 'swimming': 'swim',
}


def top_activity(user, days=90):
    """What Record starts on for this member: the activity they recorded most
    in the last [days], else their first interest that maps to one, else ride.
    (Shari: Record defaults to each member's top activity, not always Run.)"""
    import datetime as dt

    from django.db.models import Count
    from django.utils import timezone

    from apps.activities.models import Activity
    top = (Activity.objects.filter(user=user, start_time__gte=timezone.now() - dt.timedelta(days=days))
           .values('type').annotate(n=Count('id')).order_by('-n', 'type').first())
    if top:
        return top['type']
    for i in user.interests or []:
        if i in INTEREST_TO_KIND:
            return INTEREST_TO_KIND[i]
    return 'ride'
