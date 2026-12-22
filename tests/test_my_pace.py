from datetime import datetime, timedelta
from unittest.mock import AsyncMock
import httpx
import pytest
import main
from booking_rules import JST
from calendar_service import Booking, BookingData, CalendarUnavailable
from config import settings

URL='/api/my-pace/next-booking'
AUTH={'Authorization':'Bearer '+'m'*40}
NAME='架空 みなみ'

def slot(days,hour=10):
    return (datetime.now(JST)+timedelta(days=days)).replace(hour=hour,minute=0,second=0,microsecond=0)

def event(ident,start,title=NAME+'様',customer_id='',source='work',store='ebisu'):
    return Booking(ident,start,start+timedelta(hours=1),store,title,customer_id=customer_id,source=source)

@pytest.fixture
async def client(database,monkeypatch):
    monkeypatch.setattr(settings,'MY_PACE_API_TOKEN','m'*40)
    people={'u':{'name':NAME,'line_id':'u'},'twin':{'name':NAME,'line_id':'twin','ambiguous_name':True}}
    monkeypatch.setattr(main.sheets_service,'get_customer_by_line_id',people.get)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://test') as c: yield c

def calendar(monkeypatch,*events):
    monkeypatch.setattr(main.line_service,'_get_bookings',AsyncMock(return_value=BookingData([],[],list(events))))

async def ask(client,uid='u'):
    response=await client.post(URL,json={'line_user_id':uid},headers=AUTH)
    assert response.status_code==200
    return response.json()

async def test_needs_its_own_token(client,monkeypatch):
    body={'line_user_id':'u'}
    assert (await client.post(URL,json=body)).status_code==401
    assert (await client.post(URL,json=body,headers={'Authorization':'Bearer '+settings.ADMIN_API_TOKEN})).status_code==401
    assert (await client.get('/api/bookings/u',headers=AUTH)).status_code==401
    monkeypatch.setattr(settings,'MY_PACE_API_TOKEN','')
    assert (await client.post(URL,json=body,headers={'Authorization':'Bearer '})).status_code==401

async def test_earliest_future_booking_without_extra_details(client,monkeypatch):
    near=slot(2)
    calendar(monkeypatch,event('later',slot(9)),event('past',slot(-1)),event('near',near,store='hanzoomon'),
             event('private',slot(1),source='private'),event('other',slot(1),title='別人 花子様'))
    assert await ask(client)=={'registered':True,'booking':{
        'start':near.isoformat(),'store':'hanzoomon','status':'confirmed','changing':False}}

async def test_other_members_event_is_never_shown(client,monkeypatch):
    calendar(monkeypatch,event('tagged',slot(1),customer_id='someone-else'))
    assert (await ask(client))['booking'] is None

async def test_shared_name_is_not_guessed(client,monkeypatch):
    calendar(monkeypatch,event('a',slot(1)))
    assert (await ask(client,'twin'))['booking'] is None

async def test_unregistered_member(client,monkeypatch):
    calendar(monkeypatch,event('a',slot(1)))
    assert await ask(client,'stranger')=={'registered':False,'booking':None}

async def test_provisional_request(client,database,monkeypatch):
    calendar(monkeypatch)
    await database.save_booking('u','ebisu',slot(3).isoformat(),'provisional',{'customer_name':NAME})
    assert (await ask(client))['booking']['status']=='provisional'

async def test_pending_change_keeps_the_original(client,database,monkeypatch):
    original=slot(2)
    calendar(monkeypatch,event('orig',original))
    await database.save_booking('u','ebisu',slot(4).isoformat(),'provisional',{
        'customer_name':NAME,'change_from':{'id':'orig','type':'cal','dt':original.isoformat(),'store':'ebisu'}})
    assert (await ask(client))['booking']=={'start':original.isoformat(),'store':'ebisu','status':'confirmed','changing':True}

async def test_calendar_failure_is_not_no_booking(client,monkeypatch):
    monkeypatch.setattr(main.line_service,'_get_bookings',AsyncMock(side_effect=CalendarUnavailable('down')))
    assert (await client.post(URL,json={'line_user_id':'u'},headers=AUTH)).status_code==503
