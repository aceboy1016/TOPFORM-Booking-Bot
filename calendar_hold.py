"""Put a provisional booking on the calendar as soon as it is accepted.

Availability is read from the calendar alone, so until a booking appears there
the same slot keeps being offered to the next member. Writing the hold at
acceptance closes that window.

Nothing here may raise or stay silent: the booking is already stored by the
time this runs, so a failure must neither break the reply to the member nor
pass unnoticed by the administrator.
"""
import hashlib
import logging
from async_services import google_call
from booking_rules import as_jst
from calendar_service import calendar_service
from config import settings, STORE_NAMES, HOLD_SLOTS_ON_CALENDAR
from database import db

logger = logging.getLogger(__name__)


def event_id(line_user_id, store, slot):
    """A stable id for this booking's hold.

    Derived from the booking itself rather than read back from storage, so a
    retry re-sends the same event and no lookup can fail on the way.
    """
    seed = '\x00'.join((line_user_id, store, as_jst(slot).isoformat()))
    return hashlib.sha256(seed.encode()).hexdigest()[:32]


async def hold(line_user_id, name, store, slot):
    """Hold the slot on the calendar. Returns the event id, or None on failure."""
    # Switched off while the calendar cannot be written to: warning on every
    # booking tells the administrator nothing they do not already know.
    if not HOLD_SLOTS_ON_CALENDAR: return None
    try:
        slot = as_jst(slot)
        return await google_call(calendar_service.hold_slot,
                                 event_id(line_user_id, store, slot),
                                 line_user_id, name, store, slot)
    except Exception as exc:
        logger.exception('Calendar hold failed for %s %s %s', line_user_id, store, slot)
        await _warn_admin(name, store, slot, exc)
        return None


def _denied(exc):
    status = getattr(getattr(exc, 'resp', None), 'status', None)
    return status in (401, 403) or 'requiredAccessLevel' in str(exc)


def grant_hint():
    """Which account the calendar has to be shared with.

    Nobody can guess this address, and guessing it is what made the first
    attempt fail, so it is read from the credentials actually in use.
    """
    from calendar_service import calendar_service, CALENDAR_IDS
    account = getattr(calendar_service._credentials, 'service_account_email', '') or '(取得できません)'
    return ('🔑 カレンダーの編集権限がありません。\n\n'
            'Googleカレンダーで\n' + CALENDAR_IDS['ishihara_work'] + '\nを開き、'
            '「設定と共有」→「特定のユーザーやグループと共有」で\n\n'
            + account + '\n\n'
            'を「予定の変更権限」で追加してください。')


async def _warn_admin(name, store, slot, exc=None):
    """The slot is still being offered to others until someone enters it."""
    if not settings.ADMIN_USER_ID: return
    try:
        slot = as_jst(slot)
        body = ('⚠️ カレンダーへの自動登録に失敗しました。\n\n'
                '👤 ' + str(name or 'お客様') + ' 様\n'
                '📅 ' + slot.strftime('%m/%d') + '（' + '月火水木金土日'[slot.weekday()] + '）'
                + slot.strftime('%H:%M') + '\n'
                '📍 ' + STORE_NAMES.get(store, store) + '\n\n'
                'この枠は他のお客様にも空きとして案内され続けます。\n'
                '手動でカレンダーに登録してください。')
        if _denied(exc):
            try: body += '\n\n' + grant_hint()
            except Exception: logger.exception('Could not read the service account')
        await db.enqueue(
            'hold-failed:' + event_id(settings.ADMIN_USER_ID, store, slot),
            settings.ADMIN_USER_ID, body)
    except Exception:
        logger.exception('Could not warn the administrator about %s %s', store, slot)
