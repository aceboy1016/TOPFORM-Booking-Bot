"""A pasted list of dates: one tap for what fits, a card only for what does not."""
import json
from datetime import timedelta
from unittest.mock import AsyncMock
from tests.test_flows import event, user, future, customer
from tests.test_conversation import state, confirm_action
from calendar_service import Booking, BookingData


def sent(service):
    return service.reply_messages.call_args.args[1]


def bubbles(service):
    """Every card shown, the bulk card included, in the order they appear."""
    out = []
    for message in sent(service)[1:]:
        shown = message.contents.to_dict()
        out.extend(shown['contents'] if shown.get('type') == 'carousel' else [shown])
    return out


def choices(service):
    """Only the cards that ask the member to pick something."""
    out = []
    for message in sent(service)[1:]:
        shown = message.contents.to_dict()
        if shown.get('type') == 'carousel':
            out.extend(shown['contents'])
    return out


def actions(card):
    return card.get('footer', {}).get('contents', [])


def tap(card, index=0):
    return json.loads(actions(card)[index]['action']['data'])


def requested(*days):
    return '\n'.join(f'{d:%Y/%m/%d} 10:00〜11:00 @恵比寿' for d in days)


async def test_the_days_that_fit_go_in_one_tap(service, database):
    """Four free Saturdays used to be four cards and four confirmations."""
    days = [future() + timedelta(days=7*i) for i in range(4)]
    await service.handle_text_message(event(requested(*days)), user())
    assert choices(service) == [], '選ばせる必要のないカードが出ている'
    bulk = bubbles(service)[0]
    assert '4件まとめて申し込めます' in json.dumps(bulk, ensure_ascii=False)
    assert await database.get_user_bookings('u') == [], 'まだ仮予約してはいけない'
    await service.handle_postback_event(event(data=tap(bulk)), user())
    rows = await database.get_user_bookings('u')
    assert len(rows) == 4, '1タップで全件入っていない'
    assert {r['metadata']['room'] for r in rows} == {'A'}
    assert '4件の仮予約を受け付けました' in sent(service)[0].text


async def test_only_the_days_that_do_not_fit_get_a_card(service, database):
    day, other = future(), future() + timedelta(days=1)
    service._get_bookings = AsyncMock(return_value=BookingData([
        Booking('busy', other, other+timedelta(hours=1), 'ebisu', '他の予約', room='A')], [], []))
    await service.handle_text_message(event(
        '来月の予約をします！\n' + requested(day, other)), user())
    bulk = bubbles(service)[0]
    assert '1件まとめて申し込めます' in json.dumps(bulk, ensure_ascii=False)
    shown = choices(service)
    assert len(shown) == 1, '代替を出すのは取れなかった日だけ'
    labels = [a['action']['label'] for a in actions(shown[0])]
    assert '10:00 個室B' in labels and any('個室A' in x for x in labels)
    # One tap for the day that fits, the card still usable for the other.
    await service.handle_postback_event(event(data=tap(bulk)), user())
    rows = await database.get_user_bookings('u')
    assert len(rows) == 1 and rows[0]['metadata']['room'] == 'A'
    await service.handle_postback_event(event(data=tap(shown[0])), user())
    _, draft = await state(database)
    assert draft['room'] == 'B' and draft['room_pref'] == 'A'
    await service.handle_postback_event(event(data=confirm_action(service)), user())
    rows = await database.get_user_bookings('u')
    assert len(rows) == 2
    assert {r['metadata']['room'] for r in rows} == {'A', 'B'}


async def test_a_stale_bulk_card_books_only_what_is_still_free(service, database):
    """The card can be tapped days after it was sent."""
    day, other = future(), future() + timedelta(days=1)
    await service.handle_text_message(event(requested(day, other)), user())
    bulk = bubbles(service)[0]
    service._get_bookings = AsyncMock(return_value=BookingData([
        Booking('busy', day, day+timedelta(hours=1), 'ebisu', '他の予約', room='A'),
        Booking('busy2', day, day+timedelta(hours=1), 'ebisu', '別の予約', room='B')], [], []))
    await service.handle_postback_event(event(data=tap(bulk)), user())
    rows = await database.get_user_bookings('u')
    assert len(rows) == 1, '埋まった枠まで予約している'
    assert rows[0]['slot_datetime'].startswith(other.strftime('%Y-%m-%d'))
    assert '先に埋まってしまいました' in sent(service)[0].text


async def test_what_was_lost_comes_back_as_alternatives(service, database):
    """"そこだけ代替を提案する": the lost day returns as a card, not a dead end."""
    day, other = future(), future() + timedelta(days=1)
    await service.handle_text_message(event(requested(day, other)), user())
    bulk = bubbles(service)[0]
    service._get_bookings = AsyncMock(return_value=BookingData([
        Booking('busy', day, day+timedelta(hours=1), 'ebisu', '他の予約', room='A'),
        Booking('busy2', day, day+timedelta(hours=1), 'ebisu', '別の予約', room='B')], [], []))
    await service.handle_postback_event(event(data=tap(bulk)), user())
    offered = choices(service)
    assert len(offered) == 1, '取れなかった日の代替が出ていない'
    assert [a['action']['label'] for a in actions(offered[0])], '候補の時間が無い'


async def test_tapping_the_same_bulk_card_twice_books_nothing_extra(service, database):
    days = [future(), future() + timedelta(days=1)]
    await service.handle_text_message(event(requested(*days)), user())
    bulk = bubbles(service)[0]
    await service.handle_postback_event(event(data=tap(bulk)), user())
    await service.handle_postback_event(event(data=tap(bulk)), user())
    assert len(await database.get_user_bookings('u')) == 2, '二重に予約されている'
    assert '受付済み' in service.reply_text.call_args.args[1]


async def test_the_bulk_card_cannot_submit_while_a_change_is_open(service, database):
    days = [future(), future() + timedelta(days=1)]
    await service.handle_text_message(event(requested(*days)), user())
    bulk = bubbles(service)[0]
    await database.set_session('u', 'booking', 'select_date',
                               json.dumps({'mode': 'change', 'target_booking_id': 'original'}))
    await service.handle_postback_event(event(data=tap(bulk)), user())
    assert await database.get_user_bookings('u') == [], '変更中に新規予約が入っている'
    assert '新しい予約用' in service.reply_text.call_args.args[1]


async def test_no_nearby_a_and_a_choice_card_cannot_change_another_booking(service, database):
    day = future()
    service._get_bookings = AsyncMock(return_value=BookingData([
        Booking('busy', day.replace(hour=8), day.replace(hour=23), 'ebisu', '他の予約', room='A')], [], []))
    await service.handle_text_message(event(requested(day, day+timedelta(days=1))), user())
    shown = choices(service)
    assert len(actions(shown[0])) == 1
    assert '前後2時間には個室Aの空きがありません' in json.dumps(shown[0], ensure_ascii=False)
    await database.set_session('u', 'booking', 'select_date',
                               json.dumps({'mode': 'change', 'target_booking_id': 'original'}))
    await service.handle_postback_event(event(data=tap(shown[0])), user())
    assert (await state(database))[1]['target_booking_id'] == 'original'
    assert '新しい予約用' in service.reply_text.call_args.args[1]


async def test_twenty_choice_cards_are_split_into_valid_carousels(service, database):
    """LINE refuses a carousel of more than ten bubbles."""
    day = future()
    service._get_bookings = AsyncMock(return_value=BookingData([
        Booking(f'busy{i}', day+timedelta(days=i), day+timedelta(days=i, hours=1),
                'ebisu', '他の予約', room='A') for i in range(20)], [], []))
    await service.handle_text_message(event(requested(
        *[day + timedelta(days=i) for i in range(20)])), user())
    carousels = [m for m in sent(service)[1:] if m.contents.to_dict().get('type') == 'carousel']
    assert [len(m.contents.to_dict()['contents']) for m in carousels] == [10, 10]
    assert await database.get_user_bookings('u') == []


async def test_more_than_twenty_days_are_refused_rather_than_truncated(service, database):
    day = future()
    await service.handle_text_message(event(requested(
        *[day + timedelta(days=i) for i in range(21)])), user())
    assert '20件まで' in service.reply_text.call_args.args[1]
    assert await database.get_user_bookings('u') == []
