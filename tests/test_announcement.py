"""One-off announcements broadcast to every friend.

A broadcast reaches every customer at once and cannot be taken back, so what
matters here is that it goes out exactly once, at the right time, and that a
failure is either retried or reported rather than lost.
"""
from datetime import timedelta
from unittest.mock import AsyncMock

from announcement import announcements, dispatch, key_for, retry_key
from config import settings
import booking_actions
import line_service as ls
from tests.test_flows import event, user, customer


def only():
    """This build carries one announcement; the tests describe that one."""
    return announcements()[0]


class FakeApi:
    def __init__(self, fail=None):
        self.sent = []
        self.fail = fail

    async def broadcast(self, request, x_line_retry_key=None):
        if self.fail: raise self.fail
        self.sent.append((request, x_line_retry_key))


def fails_with(status):
    exc = RuntimeError('LINE said no')
    exc.status = status
    return exc


async def test_nothing_goes_out_before_its_time(database):
    api = FakeApi()
    assert await dispatch(api, only()['send_at'] - timedelta(minutes=1)) == []
    assert api.sent == [], '予定時刻より前に送られている'


async def test_it_goes_out_once_due(database):
    api = FakeApi()
    assert await dispatch(api, only()['send_at']) == [only()['id']]
    request, key = api.sent[0]
    body = request.messages[0].text
    assert settings.HOWTO_VIDEO_URL in body, '動画のリンクが入っていない'
    assert key == retry_key(only()['id']), 'LINE側の重複防止キーが違う'


async def test_it_never_goes_out_twice(database):
    """The five-minute job calls this again and again once the time has passed."""
    api = FakeApi()
    due = only()['send_at']
    await dispatch(api, due)
    await dispatch(api, due + timedelta(minutes=5))
    await dispatch(api, due + timedelta(days=3))
    assert len(api.sent) == 1, 'お知らせが複数回送られている'


async def test_a_transient_failure_is_retried(database, monkeypatch):
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    due = only()['send_at']
    assert await dispatch(FakeApi(fail=fails_with(500)), due) == []
    api = FakeApi()
    assert await dispatch(api, due + timedelta(minutes=5)) == [only()['id']], \
        '一時的な失敗のあと送れなくなっている'
    assert len(api.sent) == 1


async def test_a_rejected_announcement_is_closed_and_reported(database, monkeypatch):
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    due = only()['send_at']
    assert await dispatch(FakeApi(fail=fails_with(400)), due) == []
    api = FakeApi()
    await dispatch(api, due + timedelta(minutes=5))
    assert api.sent == [], '却下されたお知らせを送り続けている'
    warnings = [n for n in await database.notification_backlog()
                if n['recipient'] == 'audit-admin' and '一斉送信に失敗' in n['body']]
    assert len(warnings) == 1, '失敗が管理者に伝わっていない'


async def test_the_schedule_is_the_one_that_was_asked_for(database):
    """A typo in the date would send this at the wrong time, to everyone."""
    when = only()['send_at']
    assert when.weekday() == 2, '水曜日になっていない'
    assert (when.hour, when.minute) == (12, 0), '12時ちょうどになっていない'


async def test_every_announcement_has_its_own_id(database):
    ids = [a['id'] for a in announcements()]
    assert len(ids) == len(set(ids)), 'idが重複すると後のお知らせが送られない'


async def test_a_new_friend_is_told_to_wait_rather_than_shown_the_menu(
        service, database, monkeypatch):
    """Registration comes after friending; the gatekeeper refuses until then."""
    monkeypatch.setattr(service, 'get_user_profile', AsyncMock(return_value='架空太郎'))
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', '')
    monkeypatch.setattr(ls.sheets_service, 'get_customer_by_line_id', lambda uid: None)
    await service.handle_follow_event(event())
    text = service.reply_text.call_args.args[1]
    assert '登録' in text and 'お待ち' in text
    assert settings.HOWTO_VIDEO_URL not in text, '使えない段階で使い方を案内している'


async def test_registration_completing_sends_the_welcome_with_the_video(
        service, database, monkeypatch):
    # The event helper sends as 'u', so that is the administrator here.
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'u')
    await booking_actions.handle_action(
        service, event(data={'a': 'activate_user', 'uid': 'u'}), user())
    queued = [n for n in await database.notification_backlog() if n['recipient'] == 'u']
    assert len(queued) == 1, '登録完了の通知が届いていない'
    assert settings.HOWTO_VIDEO_URL in queued[0]['body'], '動画が案内されていない'
    assert '登録が完了' in queued[0]['body']


async def test_someone_re_adding_the_bot_gets_the_full_welcome(
        service, database, monkeypatch):
    """They are already registered, so there is nothing to wait for."""
    monkeypatch.setattr(service, 'get_user_profile', AsyncMock(return_value='架空太郎'))
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', '')
    await service.handle_follow_event(event())
    text = service.reply_text.call_args.args[1]
    assert settings.HOWTO_VIDEO_URL in text, '登録済みの人に使い方が出ていない'


async def test_the_howto_command_offers_the_video(service, database):
    await service.handle_text_message(event('使い方'), user())
    alt, card = service.reply_flex.call_args.args[1], service.reply_flex.call_args.args[2]
    assert alt, 'altTextが設定されていない'
    assert card['footer']['contents'][0]['action']['uri'] == settings.HOWTO_VIDEO_URL


async def test_the_menu_points_at_the_video(service, database):
    await service._handle_default('t')
    text = service.reply_text.call_args.args[1]
    labels = [i.action.label for i in service.reply_text.call_args.kwargs['quick_reply'].items]
    assert '使い方' in text
    assert any('使い方' in l for l in labels), 'メニューのボタンに無い'


async def test_it_gives_up_rather_than_retrying_for_ever(database, monkeypatch):
    """A month's message quota does not come back inside the retry window."""
    monkeypatch.setattr(settings, 'ADMIN_USER_ID', 'audit-admin')
    due = only()['send_at']
    assert await dispatch(FakeApi(fail=fails_with(429)), due) == []
    api = FakeApi()
    assert await dispatch(api, due + timedelta(hours=25)) == []
    assert api.sent == [], '丸1日遅れのお知らせが送られている'
    warnings = [n for n in await database.notification_backlog()
                if n['recipient'] == 'audit-admin' and '一斉送信に失敗' in n['body']]
    assert any('送信されません' in n['body'] for n in warnings), '打ち切りが管理者に伝わっていない'


async def test_a_late_start_still_sends_within_the_day(database):
    """Cloud Run sleeps; the job may first run some minutes after the time."""
    api = FakeApi()
    assert await dispatch(api, only()['send_at'] + timedelta(hours=6)) == [only()['id']]
