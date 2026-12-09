"""Per-date availability for a pasted booking list; no implicit submissions.

Several dates used to mean several taps: a card for each one, each needing its
own confirmation screen. A date that can be taken exactly as written asks the
member nothing, so those are gathered behind one button. Only the dates that
need a decision — a different time, a different room — still get a card.
"""
import json
import uuid
from datetime import timedelta
from linebot.v3.messaging import FlexMessage, FlexContainer, TextMessage
from config import STORE_NAMES
from database import db
from booking_rules import parse_slot
from booking_cards import card, details, button
from calendar_service import check_availability, get_available_slots

MAX_ENTRIES = 20
# Dates named on the bulk card before it falls back to a count.
LISTED = 8


def line_for(slot, store, room=None):
    return ('📅 ' + slot.strftime('%m/%d') + '（' + '月火水木金土日'[slot.weekday()] + '）'
            + slot.strftime(' %H:%M') + '〜  📍 ' + STORE_NAMES.get(store, store)
            + (f'（個室{room}）' if room else ''))


async def assess(service, uid, user, entries, snapshot, existing):
    """Split a request into what can be taken as asked and what cannot.

    Returns (ready, cards). `ready` needs no decision from the member; each
    card asks for one.
    """
    ready, cards, seen = [], [], set()
    preferred = user.get('room_pref')
    for entry in entries:
        store = entry['store']
        key = (entry['date_str'], entry['time_str'], store)
        if key in seen:
            continue
        seen.add(key)
        actions = []
        try:
            slot = parse_slot(entry['date_str'], entry['time_str'])
            if parse_slot(entry['date_str'], entry['end_time']) - slot != timedelta(hours=1):
                raise ValueError('duration')
            body = details({'slot_datetime': slot.isoformat(), 'store': store})
        except ValueError:
            cards.append(card('📅 日時をご確認ください', '#167D8D', [
                {'type': 'text', 'text': entry['display'] + '\n1枠60分の日時を教えてください😊', 'wrap': True}]))
            continue
        if (slot, store) in existing:
            cards.append(card('📋 受付済みです', '#167D8D', body))
            continue
        result = check_availability(slot, store, snapshot)
        rooms = result.get('rooms_available', [])
        wanted = preferred if store == 'ebisu' else None
        if result['is_available'] and (not wanted or wanted in rooms):
            # Nothing to choose: this one rides on the bulk button.
            ready.append({'date': slot.strftime('%Y-%m-%d'), 'time': slot.strftime('%H:%M'),
                          'store': store, 'room': wanted, 'slot': slot})
            continue

        async def add_choice(candidate, room):
            label = candidate.strftime('%H:%M') + (f' 個室{room}' if room else '')
            payload = {'a': 'bulk_room_pick', 'date': candidate.strftime('%Y-%m-%d'),
                       'time': candidate.strftime('%H:%M'), 'store': store, 'room': room}
            action = await db.make_action(uid, payload, ttl=7*24*60)
            actions.append(button(label, action, room == wanted))

        if result['is_available'] and rooms:
            other = rooms[0]
            body.append({'type': 'text', 'text': f'ご希望の時間は個室{other}なら空いています。\n個室{wanted}をご希望なら、近い時間はこちらです👇', 'wrap': True})
            await add_choice(slot, other)
        else:
            body.append({'type': 'text', 'text': 'ご希望の時間はご案内できません。近い時間を確認しました😊', 'wrap': True})
        nearby = [s for s in get_available_slots(slot, store, snapshot)
                  if s != slot and abs((s-slot).total_seconds()) <= 2*3600
                  and (s, store) not in existing
                  and (not wanted or wanted in check_availability(s, store, snapshot).get('rooms_available', []))]
        for candidate in sorted(nearby, key=lambda s: (abs((s-slot).total_seconds()), s))[:2]:
            await add_choice(candidate, wanted)
        if not nearby:
            body.append({'type': 'text', 'text': '前後2時間には' + (f'個室{wanted}の' if wanted else '') + '空きがありません。別の時間帯・日付もご相談ください。', 'wrap': True, 'size': 'sm'})
        cards.append(card('📅 こちらはいかがですか？', '#167D8D', body, actions))
    return ready, cards


async def bulk_card(uid, ready, remaining):
    """One button for every date that needs no decision."""
    body = [{'type': 'text', 'text': 'この日時のままお取りできます😊', 'wrap': True}]
    for pick in ready[:LISTED]:
        body.append({'type': 'text', 'text': line_for(pick['slot'], pick['store'], pick['room']),
                     'wrap': True, 'size': 'sm'})
    if len(ready) > LISTED:
        body.append({'type': 'text', 'text': f'…ほか{len(ready)-LISTED}件', 'size': 'sm'})
    if remaining:
        body.append({'type': 'text', 'text': f'残り{remaining}件は、このあとのカードからお選びください。',
                     'wrap': True, 'size': 'sm'})
    payload = {'a': 'bulk_submit', 'bulk_id': uuid.uuid4().hex,
               'picks': [{k: pick[k] for k in ('date', 'time', 'store', 'room')} for pick in ready]}
    action = await db.make_action(uid, payload, ttl=7*24*60)
    return card(f'✅ {len(ready)}件まとめて申し込めます', '#15803D', body,
                [button(f'✅ この{len(ready)}件を申し込む', action, True)])


def intro(ready, cards):
    lines = ['📩 ご希望の日程を確認しました😊', '']
    if ready:
        lines.append(f'✅ {len(ready)}件はご希望のままお取りできます。')
        lines.append('　下のボタン1つでまとめて申し込めます。')
    if cards:
        if ready: lines.append('')
        lines.append(f'🌱 {len(cards)}件はご希望どおりにはお取りできませんでした。')
        lines.append('　カードから時間をお選びください。')
    lines.extend(['', '※ まだ仮予約はしていません。'])
    return '\n'.join(lines)


async def show(service, token, uid, user, entries):
    if len(entries) > MAX_ENTRIES:
        await service.reply_text(token, '📅 一度に20件まで確認できます。分けて送ってください😊')
        return
    snapshot = await service._get_bookings(force=True)
    from booking_view import user_bookings
    existing = {(b['dt'], b['store']) for b in await user_bookings(service, uid, user)}
    ready, cards = await assess(service, uid, user, entries, snapshot, existing)
    await db.set_session(uid, 'booking', 'select_date', json.dumps(
        {'room_pref': user.get('room_pref'), 'store': user.get('store_pref') or 'ebisu'}))
    messages = [TextMessage(text=intro(ready, cards))]
    if ready:
        messages.append(FlexMessage(alt_text=f'✅ {len(ready)}件まとめて申し込めます',
                                    contents=FlexContainer.from_dict(await bulk_card(uid, ready, len(cards)))))
    for i in range(0, len(cards), 10):
        messages.append(FlexMessage(alt_text='📅 日付ごとの空きと個室の候補',
                                    contents=FlexContainer.from_dict({'type': 'carousel', 'contents': cards[i:i+10]})))
    await service.reply_messages(token, messages)


async def submit(service, token, uid, user, data):
    """Take every slot on the bulk card at once."""
    picks = data.get('picks') or []
    if not picks:
        await service.reply_text(token, '💡 この申込みは終了しています。')
        return
    session = await db.get_session(uid)
    context = json.loads(session.get('flow_data', '{}')) if session else {}
    if context.get('mode') == 'change' or context.get('intent') in ('change', 'cancel'):
        await service.reply_text(token, '📅 このカードは新しい予約用です。変更中の操作を終えてから選んでください😊')
        return
    # Two taps must not book the same days twice. The claim settles the race;
    # the already-booked check below settles everything slower than that.
    key = 'bulk:' + str(data.get('bulk_id', ''))
    if await db.is_done(key):
        await service.reply_text(token, '📋 この申込みは受付済みです。\n「予約確認」から内容をご確認ください😊')
        return
    owner = await db.claim(key, ttl=180)
    if not owner:
        await service.reply_text(token, '⏳ ただいま受け付けています。少しお待ちください😊')
        return
    try:
        taken, already, lost = await _take(service, uid, user, picks)
    except Exception:
        await db.release(key, owner)  # nothing was reported, so a retry must work
        raise
    await db.release(key, owner, done=True)
    await _report(service, token, uid, user, taken, already, lost)


async def _take(service, uid, user, picks):
    from booking_view import user_bookings
    from calendar_hold import hold
    existing = {(b['dt'], b['store']) for b in await user_bookings(service, uid, user)}
    # Read the calendar again: these slots were offered minutes or days ago.
    snapshot = await service._get_bookings(force=True)
    taken, already, lost, last = [], [], [], None
    for pick in picks:
        store = pick.get('store')
        if store not in STORE_NAMES:
            continue
        try:
            slot = parse_slot(pick.get('date', ''), pick.get('time', ''))
        except (ValueError, TypeError):
            continue
        if (slot, store) in existing:
            already.append((slot, store))
            continue
        room = pick.get('room')
        result = check_availability(slot, store, snapshot)
        if not result['is_available'] or (room and room not in result.get('rooms_available', [])):
            lost.append({'date_str': slot.strftime('%Y-%m-%d'), 'time_str': slot.strftime('%H:%M'),
                         'end_time': (slot + timedelta(hours=1)).strftime('%H:%M'),
                         'store': store, 'display': line_for(slot, store, room)})
            continue
        last = await db.save_booking(uid, store, slot.isoformat(), 'provisional',
                                     {'room': room, 'customer_name': user.get('display_name', '')})
        await hold(uid, user.get('display_name', ''), store, slot)
        existing.add((slot, store))
        taken.append((slot, store, room))
    if last:
        from conversation import remember
        await remember(uid, last, {})
    service._invalidate_cache()
    return taken, already, lost


async def _report(service, token, uid, user, taken, already, lost):
    lines = []
    if taken:
        lines.append(f'✅ {len(taken)}件の仮予約を受け付けました！')
        lines.append('')
        lines.extend(line_for(slot, store, room) for slot, store, room in taken)
    if already:
        if lines: lines.append('')
        lines.append(f'📋 受付済み：{len(already)}件（追加していません）')
    if lost:
        if lines: lines.append('')
        lines.append(f'🌱 {len(lost)}件は、先に埋まってしまいました。')
        lines.append('　近い時間を確認したので、カードからお選びください😊')
    if taken:
        lines.extend(['', '⏳ まだ予約は確定していません。',
                      'スタッフが確認後、このLINEに確定のご案内をお送りします📩'])
    if not lines:
        lines = ['🌱 お取りできる日時がありませんでした。', '別の日時を教えてくださいね😊']
    messages = [TextMessage(text='\n'.join(lines))]
    if lost:
        snapshot = await service._get_bookings(force=True)
        from booking_view import user_bookings
        existing = {(b['dt'], b['store']) for b in await user_bookings(service, uid, user)}
        _, cards = await assess(service, uid, user, lost, snapshot, existing)
        await db.set_session(uid, 'booking', 'select_date', json.dumps(
            {'room_pref': user.get('room_pref'), 'store': user.get('store_pref') or 'ebisu'}))
        for i in range(0, len(cards), 10):
            messages.append(FlexMessage(alt_text='📅 近い時間の候補',
                                        contents=FlexContainer.from_dict({'type': 'carousel', 'contents': cards[i:i+10]})))
    await service.reply_messages(token, messages)
