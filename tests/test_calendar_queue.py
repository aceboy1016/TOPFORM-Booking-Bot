"""The queue an Apps Script works from.

The service account cannot write to the work calendar — the organisation
forbids granting edit rights to anyone outside itself — so a script running as
the calendar's owner does it. What matters here is that the script is never
told to write the same booking twice, and that a booking which stops being
provisional has its hold taken back off the calendar.
"""
from datetime import timedelta
import httpx
import pytest
import main
from booking_rules import JST
from datetime import datetime
from config import settings


@pytest.fixture
async def client(database):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                 base_url='http://test') as c:
        yield c


def auth():
    return {'Authorization': 'Bearer ' + settings.ADMIN_API_TOKEN}


async def booked(database, store='ebisu', name='木村 圭吾', days=3):
    slot = (datetime.now(JST) + timedelta(days=days)).replace(
        hour=17, minute=0, second=0, microsecond=0)
    bid = await database.save_booking('u', store, slot.isoformat(), 'provisional',
                                      {'customer_name': name})
    row = await database.get_booking(bid, 'u')
    return row['public_id'], slot


async def queue(client):
    response = await client.get('/api/calendar/queue', headers=auth())
    assert response.status_code == 200
    return response.json()


async def test_the_queue_is_closed_to_anyone_without_the_token(client):
    assert (await client.get('/api/calendar/queue')).status_code == 401
    assert (await client.post('/api/calendar/queue', json={})).status_code == 401


async def test_a_provisional_booking_is_offered_with_its_store_marker(client, database):
    public_id, slot = await booked(database)
    entries = (await queue(client))['create']
    assert len(entries) == 1
    entry = entries[0]
    assert entry['id'] == public_id
    assert entry['title'] == '(恵)木村様', 'カレンダーの表示名が違う'
    assert entry['start'].startswith(slot.strftime('%Y-%m-%dT17:00'))
    assert entry['end'].startswith(slot.strftime('%Y-%m-%dT18:00'))


async def test_the_hanzoomon_marker_is_used_for_the_other_store(client, database):
    await booked(database, store='hanzoomon', name='鈴木')
    assert (await queue(client))['create'][0]['title'] == '(半)鈴木様'


async def test_a_booking_already_written_is_not_offered_again(client, database):
    public_id, _ = await booked(database)
    recorded = await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': public_id, 'event_id': 'evt-1'}]})
    assert recorded.status_code == 200 and recorded.json()['updated'] == 1
    assert (await queue(client))['create'] == [], '同じ予約を二重に書き込ませている'


async def test_a_cancelled_booking_is_taken_back_off_the_calendar(client, database):
    public_id, _ = await booked(database)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': public_id, 'event_id': 'evt-1'}]})
    rows = await database.get_user_bookings('u')
    await database.cancel_booking(rows[0]['id'], 'u')
    removals = (await queue(client))['remove']
    assert [r['id'] for r in removals] == [public_id], '取消した枠が空きに戻らない'
    assert removals[0]['event_id'] == 'evt-1'


async def test_a_confirmed_booking_releases_the_provisional_hold(client, database):
    """The administrator's own system enters the confirmed booking itself."""
    public_id, _ = await booked(database)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': public_id, 'event_id': 'evt-1'}]})
    assert await database.review_booking(public_id, 'confirmed', 'admin-event')
    queued = await queue(client)
    assert [r['id'] for r in queued['remove']] == [public_id]
    assert queued['create'] == [], '確定済みをもう一度書こうとしている'


async def test_reporting_a_removal_closes_it_out(client, database):
    public_id, _ = await booked(database)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': public_id, 'event_id': 'evt-1'}]})
    rows = await database.get_user_bookings('u')
    await database.cancel_booking(rows[0]['id'], 'u')
    await client.post('/api/calendar/queue', headers=auth(), json={'removed': [public_id]})
    queued = await queue(client)
    assert queued['remove'] == [] and queued['create'] == []


async def test_a_past_booking_is_left_alone(client, database):
    await booked(database, days=-3)
    queued = await queue(client)
    assert queued['create'] == [] and queued['remove'] == []


async def test_an_unknown_id_changes_nothing(client, database):
    response = await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': 'no-such-booking', 'event_id': 'evt-1'}]})
    assert response.status_code == 200 and response.json()['updated'] == 0


@pytest.mark.parametrize('stored,shown', [
    ('木村 圭吾', '(恵)木村様'),          # 半角スペース
    ('木村　圭吾', '(恵)木村様'),          # 全角スペース
    ('木村', '(恵)木村様'),                # 名字のみ
    ('木村圭吾', '(恵)木村圭吾様'),        # 区切り無し: 分けずにそのまま
    ('', '(恵)お客様'),                    # 名前が無い: 「お客様様」にしない
])
async def test_the_title_uses_the_family_name_alone(client, database, stored, shown):
    """フルネームは日毎の表示で長い。区切りが無ければ推測せずそのまま残す。"""
    await booked(database, name=stored)
    assert (await queue(client))['create'][0]['title'] == shown


async def changed(database, original_public_id, days=5):
    """The destination of a change: stored exactly like any other booking."""
    slot = (datetime.now(JST) + timedelta(days=days)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    bid = await database.save_booking('u', 'ebisu', slot.isoformat(), 'provisional', {
        'customer_name': '木村 圭吾',
        'change_from': {'id': original_public_id, 'type': 'db'}})
    row = await database.get_booking(bid, 'u')
    return row['public_id'], slot


async def test_the_destination_of_a_change_is_put_on_the_calendar(client, database):
    original, _ = await booked(database)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': original, 'event_id': 'evt-original'}]})
    moved, slot = await changed(database, original)
    entries = (await queue(client))['create']
    assert [e['id'] for e in entries] == [moved], '変更先がカレンダーに入らない'
    assert entries[0]['title'] == '(恵)木村様'
    assert entries[0]['start'].startswith(slot.strftime('%Y-%m-%dT10:00'))


async def test_the_booking_a_change_replaced_is_left_alone(client, database):
    """The administrator moves or cancels the old entry by hand."""
    original, _ = await booked(database)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': original, 'event_id': 'evt-original'}]})
    moved, _ = await changed(database, original)
    await client.post('/api/calendar/queue', headers=auth(), json={
        'created': [{'id': moved, 'event_id': 'evt-moved'}]})
    assert await database.review_booking(moved, 'confirmed', 'admin-event')
    removals = [r['id'] for r in (await queue(client))['remove']]
    assert original not in removals, '変更前の予定を勝手に消そうとしている'
    assert removals == [moved], '確定後の仮の予定は引き上げる'
