import json
from datetime import timedelta
from unittest.mock import AsyncMock
from calendar_service import Booking, BookingData
from change_pairs import pairs
from tests.test_flows import event, user, future, customer
from tests.test_conversation import reserve, state, confirm_action
import line_service as ls


def card(service):
    """The one change card on screen; the rest wait their turn."""
    return service.reply_messages.call_args.args[1][-1].contents.to_dict()


def note(service):
    return service.reply_messages.call_args.args[1][0].text


def texts(card):
    return [c['text'] for c in card['body']['contents']] + [c['text'] for c in card['header']['contents']]


def actions(card):
    return [b['action'] for b in card.get('footer', {}).get('contents', [])]


async def tap(service, action):
    await service.handle_postback_event(event(data=json.loads(action['data'])), user())


def test_pairs_keeps_each_source_with_its_own_destination():
    assert pairs('石原さん\n日程変更21日を25日17時\n23日を27日17時\n変更できますか。') == [
        ('21日を', '25日17時\n'), ('23日を', '27日17時\n変更できますか。')]


def test_pairs_reads_arrows_and_explicit_dates():
    assert [s for s, _ in pairs('21日→25日17時\n23日→27日17時 変更可能ですか')] == ['21日→', '23日→']
    assert [s for s, _ in pairs('11/21を11/25 17:00に、11/23を11/27 17:00に変更できますか')] == ['11/21を', '11/23を']


def test_pairs_ignores_single_change_so_existing_routing_still_runs():
    assert pairs('21日を25日17時に変更お願いします') == [('21日を', '25日17時に変更お願いします')]
    assert pairs('11/21 16:00〜@恵比寿\n↓\n11/25 15:30〜@半蔵門\nに変更お願いします') == []


async def test_two_changes_are_walked_one_at_a_time(service, database):
    """Both at once cannot work: only one change is in progress at a time."""
    first, one = await reserve(database, days=0, hour=16)
    second, two = await reserve(database, days=2, hour=16)
    want_one, want_two = one + timedelta(days=4), two + timedelta(days=4)
    await service.handle_text_message(event(
        f'石原さん\n日程変更{one.day}日を{want_one.day}日17時\n{two.day}日を{want_two.day}日17時\n変更できますか。'), user())
    assert '2件の変更' in note(service) and '1件ずつ' in note(service)
    shown = ' '.join(texts(card(service)))
    assert want_one.strftime('%m/%d') in shown, '1件目が出ていない'
    assert want_two.strftime('%m/%d') not in shown, '2件目まで一度に出している'
    assert len(await database.get_user_bookings('u')) == 2, 'タップ前に申し込んでいる'


async def test_the_second_change_keeps_its_own_booking_as_the_source(service, database):
    """The second card used to reuse the first card's source and offer to move
    the wrong booking. It has to name the booking the member actually asked for."""
    first, one = await reserve(database, days=0, hour=16)
    second, two = await reserve(database, days=2, hour=16)
    want_one, want_two = one + timedelta(days=4), two + timedelta(days=4)
    await service.handle_text_message(event(
        f'{one.day}日を{want_one.day}日17時、{two.day}日を{want_two.day}日17時に変更できますか'), user())
    await tap(service, actions(card(service))[0])
    _, data = await state(database)
    assert data['target_booking_id'] == first, '1件目の変更元が違う'
    await service.handle_postback_event(event(data=confirm_action(service)), user())
    # The next change is offered straight away, pointing at the other booking.
    assert '残り1件' in note(service)
    following = actions(card(service))
    assert following, '2件目のボタンが無い'
    await tap(service, following[0])
    _, data = await state(database)
    assert data['target_booking_id'] == second, '2件目の変更元が1件目のまま'
    assert data['date'] == want_two.strftime('%Y-%m-%d') and data['time'] == '17:00'


async def test_a_weekday_and_time_before_the_connector_still_pairs(service, database):
    """「1/9土曜17:30を1/10日曜10:00」 named neither change before this."""
    first, one = await reserve(database, days=0, hour=16)
    second, two = await reserve(database, days=2, hour=16)
    want_one, want_two = one + timedelta(days=4), two + timedelta(days=4)
    week = '月火水木金土日'
    await service.handle_text_message(event(
        f'{one.month}/{one.day}{week[one.weekday()]}曜16:00を{want_one.month}/{want_one.day}'
        f'{week[want_one.weekday()]}曜17:00\n'
        f'{two.month}/{two.day}{week[two.weekday()]}曜16:00を{want_two.month}/{want_two.day}'
        f'{week[want_two.weekday()]}曜17:00に変更お願いします'), user())
    assert '2件の変更' in note(service), 'ペアとして読めていない'
    await tap(service, actions(card(service))[0])
    _, data = await state(database)
    assert data['target_booking_id'] == first
    assert data['date'] == want_one.strftime('%Y-%m-%d') and data['time'] == '17:00'


async def test_taken_slot_is_named_and_alternatives_offered(service, database):
    first, one = await reserve(database, days=0, hour=16)
    second, two = await reserve(database, days=2, hour=16)
    want_one, want_two = one + timedelta(days=4), two + timedelta(days=4)
    busy = want_one.replace(hour=17)
    # Both Ebisu rooms taken by other customers: the requested hour is genuinely full.
    service._get_bookings = AsyncMock(return_value=BookingData(
        [Booking(room, busy, busy + timedelta(hours=1), 'ebisu', '他のお客様', room=room)
         for room in ('A', 'B')], [], []))
    await service.handle_text_message(event(
        f'{one.day}日を{want_one.day}日17時、{two.day}日を{want_two.day}日17時に変更できますか'), user())
    taken = card(service)
    assert '埋まって' in ' '.join(texts(taken))
    assert actions(taken), '代替候補が1件も出ていない'
    stamp = busy.strftime('%m/%d') + '（' + '月火水木金土日'[busy.weekday()] + '）' + busy.strftime('%H:%M')
    assert all(not action['label'].startswith(stamp) for action in actions(taken))


async def test_bare_day_prefers_the_nearest_month(service, database):
    near, one = await reserve(database, days=0, hour=16)
    far, _ = await reserve(database, days=28, hour=16)
    other, two = await reserve(database, days=2, hour=16)
    want_one, want_two = one + timedelta(days=4), two + timedelta(days=4)
    await service.handle_text_message(event(
        f'{one.day}日を{want_one.day}日17時、{two.day}日を{want_two.day}日17時に変更できますか'), user())
    await tap(service, actions(card(service))[0])
    _, data = await state(database)
    assert data['target_booking_id'] == near


async def test_unknown_source_asks_instead_of_guessing(service, database):
    _, one = await reserve(database, days=0, hour=16)
    missing = one + timedelta(days=10)
    want = one + timedelta(days=4)
    await service.handle_text_message(event(
        f'{missing.day}日を{want.day}日17時、{one.day}日を{want.day}日17時に変更できますか'), user())
    shown = card(service)
    assert '見つかりませんでした' in ' '.join(texts(shown))
    assert actions(shown) == []
