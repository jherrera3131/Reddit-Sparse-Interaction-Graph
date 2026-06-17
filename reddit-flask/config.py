import os
from datetime import datetime, timezone

#Simple settings/constants
UA = "mental-health-network/0.1 (by u/MajorApplication6799)"
DELETED_NAMES = {"[deleted]", None}
#Skip AutoModerator explicitly
BOT_SUFFIX = "bot"

#Cutoff = now - 30 days (ms)
THIRTY_DAYS_MS = 30 * 24 * 60 * 60 * 1000

def now_ms_utc() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)

CUTOFF_UTC_MS = now_ms_utc() - THIRTY_DAYS_MS
