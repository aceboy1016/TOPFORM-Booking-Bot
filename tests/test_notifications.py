import json
from datetime import datetime,timedelta
from unittest.mock import AsyncMock
from sqlalchemy import update
from database import outbox
from notifications import flush_notifications
from booking_rules import JST
from tests.storage_helpers import patch_rows

async def test_retry_uses_same_key(database):
    await database.enqueue('key','user','message')
    api=AsyncMock();api.push_message.side_effect=RuntimeError('temporary')
    await flush_notifications(api)
    key=api.push_message.call_args.kwargs['x_line_retry_key']
    await patch_rows(database,outbox,{'lease_until':None})
    api.push_message.side_effect=None
    await flush_notifications(api)
    assert api.push_message.call_args.kwargs['x_line_retry_key']==key
    assert await database.notification_backlog()==[]

async def test_old_uncertain_delivery_requires_manual_review(database):
    await database.enqueue('key','user','message')
    await patch_rows(database,outbox,{'created_at':(datetime.now(JST)-timedelta(days=2)).isoformat()})
    api=AsyncMock();await flush_notifications(api)
    assert api.push_message.await_count==0
    assert (await database.notification_backlog())[0]['state']=='review'

async def test_retired_waitlist_offer_is_discarded_without_projection(database):
    await database.save_waitlist_offer('id','user',{}, {'type':'bubble','body':{'type':'box','layout':'vertical','contents':[{'type':'text','text':'test'}]}})
    api=AsyncMock();await flush_notifications(api)
    rows=await database.notification_backlog()
    assert rows==[]
    api.push_message.assert_not_awaited()

async def test_stale_offer_projection_does_not_overwrite_response(database,monkeypatch):
    import notifications
    await database.save_waitlist_offer('id','user',{}, {})
    await database.respond_waitlist('id','user','accepted','notice')
    await database.enqueue('sheet-offer:id','sheets',json.dumps({'id':'id','status':'通知済み'}),'sheet')
    calls=[]
    async def google_call(fn,*args): calls.append(args)
    monkeypatch.setattr('async_services.google_call',google_call)
    await patch_rows(database,outbox,{'state':'sent'},'kind','sheet',negate=True)
    await flush_notifications(AsyncMock())
    assert ('id','通知済み') not in calls
    assert calls==[]


async def test_leftover_calendar_warnings_are_never_delivered(database):
    """gas/calendar-sync.gs writes the calendar now, so the old warning that the
    service account could not write it asks for work that is already done."""
    await database.enqueue('hold-failed:x','admin',
        '⚠️ カレンダーへの自動登録に失敗しました。\n\n👤 架空太郎 様\n📅 12/20（土）10:00')
    api=AsyncMock();await flush_notifications(api)
    assert api.push_message.await_count==0, '止めたはずの失敗通知が送られている'
    assert await database.notification_backlog()==[]
