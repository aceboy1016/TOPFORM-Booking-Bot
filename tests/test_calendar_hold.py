import json
from datetime import timedelta
from unittest.mock import AsyncMock, Mock
import pytest
import calendar_hold
import calendar_service as cs
from calendar_service import BookingData, calendar_service
from config import settings
from tests.test_flows import event, user, future, customer


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    """These tests describe the hold itself, so they switch it on explicitly."""
    import calendar_hold
    monkeypatch.setattr(calendar_hold, 'HOLD_SLOTS_ON_CALENDAR', True)


@pytest.fixture
def calendar_api(monkeypatch):
    """Capture what would be written to Google Calendar."""
    sent = []
    def insert(calendarId, body):
        sent.append({'calendar': calendarId, 'body': body})
        return Mock(execute=Mock(return_value={'id': body['id']}))
    service = Mock(events=Mock(return_value=Mock(insert=insert)))
    monkeypatch.setattr(cs, 'build', lambda *a, **k: service)
    monkeypatch.setattr(calendar_service, '_credentials', Mock())
    # conftest stubs hold_slot for every other test; here we exercise the real one.
    monkeypatch.setattr(calendar_service, 'hold_slot',
                        cs.CalendarService.hold_slot.__get__(calendar_service))
    return sent


async def test_accepting_a_booking_holds_the_slot(service, database, calendar_api):
    slot = future().replace(hour=17)
    await service.handle_text_message(event(
        f'【予約希望】\n{slot:%Y/%m/%d} 17:00〜18:00 @半蔵門'), user())
    assert len(await database.get_user_bookings('u')) == 1
    assert len(calendar_api) == 1, '仮予約がカレンダーに入っていない'
    first = calendar_api[0]
    # The trainer's own calendar is what availability is read from.
    assert first['calendar'] == cs.CALENDAR_IDS['ishihara_work']
    assert first['body']['summary'] == '(半)架空太郎様'
    assert first['body']['start']['dateTime'].startswith(slot.strftime('%Y-%m-%dT17:00'))
    assert first['body']['end']['dateTime'].startswith(slot.strftime('%Y-%m-%dT18:00'))
    assert first['body']['extendedProperties']['private']['line_user_id'] == 'u'


def test_written_events_read_back_as_the_booking_they_describe():
    """The reader has to recognise what the writer produced."""
    slot = future().replace(hour=17)
    for store, marker in (('hanzoomon', '(半)'), ('ebisu', '(恵)')):
        title = cs.STORE_MARKERS[store] + '架空太郎様'
        assert title.startswith(marker)
        booking = calendar_service._transform_event({
            'id': 'x', 'summary': title,
            'start': {'dateTime': slot.isoformat()},
            'end': {'dateTime': (slot + timedelta(hours=1)).isoformat()},
            'extendedProperties': {'private': {'line_user_id': 'u'}},
        }, store, 'work')
        # Carrying the LINE id keeps it out of the resource-hold exclusion,
        # so the slot really is blocked rather than silently ignored.
        assert booking.customer_id == 'u'
        assert not cs.is_resource_hold(booking)
        assert cs.is_trainer_busy(slot, [booking], BookingData([], [], [booking]))
        assert cs.find_user_bookings('架空太郎', BookingData([], [], [booking]), 'u') == [booking]


async def test_a_failed_write_keeps_the_booking_and_warns(service, database, monkeypatch):
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    def explode(*a, **k): raise RuntimeError('calendar down')
    monkeypatch.setattr(calendar_service, 'hold_slot', explode)
    slot = future().replace(hour=17)
    await service.handle_text_message(event(
        f'【予約希望】\n{slot:%Y/%m/%d} 17:00〜18:00 @半蔵門'), user())
    assert len(await database.get_user_bookings('u')) == 1, '予約が失われている'
    warnings = [n for n in await database.notification_backlog()
                if n['recipient'] == 'audit-admin' and '自動登録に失敗' in n['body']]
    assert len(warnings) == 1
    assert '他のお客様にも空きとして案内され続けます' in warnings[0]['body']


def test_the_same_booking_never_creates_two_holds(calendar_api):
    slot = future().replace(hour=17)
    first = calendar_service.hold_slot('AbC-123-dEf', 'u', '架空太郎', 'hanzoomon', slot)
    second = calendar_service.hold_slot('AbC-123-dEf', 'u', '架空太郎', 'hanzoomon', slot)
    assert first == second
    # Google only accepts lowercase base32hex ids.
    assert first.isalnum() and first.islower()


def test_an_unknown_store_is_refused_rather_than_mislabelled(calendar_api):
    with pytest.raises(ValueError, match='Unknown store'):
        calendar_service.hold_slot('abc', 'u', '架空太郎', 'unknown', future())
    assert calendar_api == []


async def test_the_conversational_flow_also_holds_the_slot(service, database, calendar_api):
    from tests.test_conversation import confirm_action
    slot = future().replace(hour=17)
    await service.handle_text_message(event('予約したい'), user())
    await service.handle_text_message(event(f'{slot.month}/{slot.day} 17:00 恵比寿'), user())
    await service.handle_postback_event(event(data=confirm_action(service)), user())
    assert len(await database.get_user_bookings('u')) == 1
    assert len(calendar_api) == 1, '対話フローの仮予約がカレンダーに入っていない'
    assert calendar_api[0]['body']['summary'] == '(恵)架空太郎様'


async def test_a_hold_never_breaks_the_booking_it_belongs_to(service, database, monkeypatch):
    """The booking is already stored: a calendar problem must not reach the member."""
    from calendar_hold import hold
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    def explode(*a, **k): raise RuntimeError('calendar down')
    monkeypatch.setattr(calendar_service, 'hold_slot', explode)
    assert await hold('u', '架空太郎', 'hanzoomon', future()) is None
    warnings = [n for n in await database.notification_backlog()
                if n['recipient'] == 'audit-admin' and '自動登録に失敗' in n['body']]
    assert len(warnings) == 1, '失敗が管理者に伝わっていない'


def test_the_hold_id_comes_from_the_booking_itself():
    """No lookup stands between accepting a booking and holding its slot."""
    from calendar_hold import event_id
    slot = future()
    same = event_id('u', 'ebisu', slot)
    assert same == event_id('u', 'ebisu', slot)
    assert same != event_id('u', 'hanzoomon', slot)
    assert same != event_id('other', 'ebisu', slot)
    assert same != event_id('u', 'ebisu', slot + timedelta(hours=1))
    # Google only accepts lowercase base32hex ids of at least five characters.
    assert len(same) >= 5 and same.isalnum() and same.islower()


async def test_switched_off_it_writes_nothing_and_says_nothing(service, database, monkeypatch):
    """While the calendar cannot be written to, bookings go through in silence."""
    import calendar_hold
    monkeypatch.setattr(calendar_hold, 'HOLD_SLOTS_ON_CALENDAR', False)
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    def explode(*a, **k): raise AssertionError('カレンダーに書き込もうとしている')
    monkeypatch.setattr(calendar_service, 'hold_slot', explode)
    slot = future().replace(hour=17)
    await service.handle_text_message(event(
        f'【予約希望】\n{slot:%Y/%m/%d} 17:00〜18:00 @半蔵門'), user())
    assert len(await database.get_user_bookings('u')) == 1, '予約は通常どおり受け付ける'
    assert [n for n in await database.notification_backlog()
            if '自動登録に失敗' in n['body']] == [], '失敗警告が出ている'


def test_the_direct_write_stays_off():
    """It can only 403: the organisation forbids granting edit rights outside
    itself, so gas/calendar-sync.gs writes as the calendar's owner instead."""
    import config
    assert config.HOLD_SLOTS_ON_CALENDAR is False


class Denied(Exception):
    resp = Mock(status=403)

    def __str__(self): return 'requiredAccessLevel'


async def test_a_permission_failure_names_the_account_to_grant(service, database, monkeypatch):
    """Guessing that address is what made the first attempt fail."""
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    monkeypatch.setattr(calendar_service, '_credentials',
                        Mock(service_account_email='bot@topform.iam.gserviceaccount.com'))
    def explode(*a, **k): raise Denied()
    monkeypatch.setattr(calendar_service, 'hold_slot', explode)
    slot = future().replace(hour=17)
    await service.handle_text_message(event(
        f'【予約希望】\n{slot:%Y/%m/%d} 17:00〜18:00 @半蔵門'), user())
    assert len(await database.get_user_bookings('u')) == 1, '予約が失われている'
    body = [n['body'] for n in await database.notification_backlog()
            if n['recipient'] == 'audit-admin' and '自動登録に失敗' in n['body']][0]
    assert 'bot@topform.iam.gserviceaccount.com' in body, '権限を付ける先が書かれていない'
    assert '予定の変更権限' in body, '何をすればよいか書かれていない'


async def test_an_ordinary_failure_does_not_blame_permissions(service, database, monkeypatch):
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    def explode(*a, **k): raise RuntimeError('calendar down')
    monkeypatch.setattr(calendar_service, 'hold_slot', explode)
    slot = future().replace(hour=17)
    await service.handle_text_message(event(
        f'【予約希望】\n{slot:%Y/%m/%d} 17:00〜18:00 @半蔵門'), user())
    body = [n['body'] for n in await database.notification_backlog()
            if n['recipient'] == 'audit-admin' and '自動登録に失敗' in n['body']][0]
    assert '予定の変更権限' not in body, '権限と無関係な失敗で権限の話をしている'


def test_the_write_check_reports_the_account_and_cleans_up(monkeypatch):
    calls = []
    def insert(calendarId, body):
        calls.append(('insert', body['id']))
        return Mock(execute=Mock(return_value={'id': body['id']}))
    def delete(calendarId, eventId):
        calls.append(('delete', eventId))
        return Mock(execute=Mock(return_value=''))
    monkeypatch.setattr(cs, 'build', lambda *a, **k: Mock(
        events=Mock(return_value=Mock(insert=insert, delete=delete))))
    monkeypatch.setattr(calendar_service, '_credentials',
                        Mock(service_account_email='bot@example.iam.gserviceaccount.com'))
    result = cs.CalendarService.write_selftest(calendar_service)
    assert result['can_write'] is True
    assert result['service_account'] == 'bot@example.iam.gserviceaccount.com'
    assert [kind for kind, _ in calls] == ['insert', 'delete'], '確認用の予定を残している'
    assert calls[0][1] == calls[1][1]
    # Google only accepts lowercase base32hex ids.
    assert calls[0][1].isalnum() and calls[0][1].islower()
    assert all(c in '0123456789abcdefghijklmnopqrstuv' for c in calls[0][1])


def test_the_write_check_reports_a_missing_permission(monkeypatch):
    def insert(calendarId, body): raise Denied()
    monkeypatch.setattr(cs, 'build', lambda *a, **k: Mock(
        events=Mock(return_value=Mock(insert=insert))))
    monkeypatch.setattr(calendar_service, '_credentials',
                        Mock(service_account_email='bot@example.iam.gserviceaccount.com'))
    result = cs.CalendarService.write_selftest(calendar_service)
    assert result['can_write'] is False
    assert '403' in result['detail']
    assert result['service_account'] == 'bot@example.iam.gserviceaccount.com', \
        '権限を付ける先が分からない'
