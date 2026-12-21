"""The Juneteenth launch moment (Sat June 19, 2027) belongs to Shari.

Sample and demo partner events must never land on June 19 or 20, in any year
the demo data is generated (dates are relative to today).
"""

import datetime as dt

LAUNCH_DAYS = {(6, 19), (6, 20)}


def clear_of_launch(start):
    """Move a sample partner event off June 19-20, to the next free day at the
    same time."""
    while (start.month, start.day) in LAUNCH_DAYS:
        start += dt.timedelta(days=1)
    return start
