"""Drain durable notifications using LINE retry keys, independently of replies."""
import json
from datetime import datetime, timedelta
from linebot.v3.messaging import PushMessageRequest, TextMessage, FlexMessage, FlexContainer
from booking_rules import JST, as_jst, uncovered_holiday_years
from config import settings
from database import db

def activation_message(name=''):
    """The real welcome, sent once the customer master registration is done.

    Adding the bot as a friend comes first and registration can take a while,
    so the instructions wait until the member can actually use it: at friend
    time they would be telling someone to do something the gatekeeper refuses.
    """
    return (
        '🎉 予約Botの登録が完了しました\n\n'
        + (name + '様、' if name else '')
        + 'お待たせしました。\n'
        'これからこのLINEでご予約いただけます。\n\n'
        '📹 使い方の動画（1分28秒）\n'
        + settings.HOWTO_VIDEO_URL + '\n\n'
        '・日時を1行送るだけで予約できます\n'
        '　（例）12/5 19:00 恵比寿\n'
        '・「予約確認」で今のご予約が見られます\n'
        '・「使い方」と送れば、いつでもこの動画を開けます\n\n'
        '※ Botでの予約は「仮予約」です。\n'
        'スタッフが確認後、確定のご連絡をいたします📩\n\n'
        'まずは「予約する」と送ってみてください😊'
    )


async def warn_missing_holidays(now=None):
    """Tell the administrator before the booking window reaches an unlisted year.

    The outbox key is per year, so this is delivered once however often the
    container restarts. Returns the years it warned about.
    """
    years = uncovered_holiday_years(now)
    if not years or not settings.ADMIN_USER_ID: return years
    for year in years:
        await db.enqueue('holiday-data:' + str(year), settings.ADMIN_USER_ID,
                         f'⚠️ {year}年の祝日が未登録です。\n\n'
                         f'このままだと{year}年の祝日が平日扱いになり、'
                         f'休日の営業時間（9:00〜20:00）ではなく'
                         f'平日の営業時間（8:00〜23:00）で予約を受け付けてしまいます。\n\n'
                         f'config.py の HOLIDAYS に{year}年を追加してください。')
    return years

async def flush_notifications(api,limit=5):
    if api is None: return
    for row in await db.pending_notifications(limit=limit):
        # The calendar is written by gas/calendar-sync.gs now, so a warning that
        # the service account could not write it asks for work already done.
        if row['kind']=='sheet' or row['kind'].startswith('flex:') or row['body'].startswith(('🔔 キャンセル待ち','キャンセル待ち 承諾','キャンセル待ち 辞退','⚠️ カレンダーへの自動登録に失敗しました')):
            await db.discard_notification(row['id'])
            continue
        # LINE retry keys have a finite deduplication window. Do not automatically
        # resend an uncertain delivery after it has expired.
        if datetime.now(JST)-as_jst(datetime.fromisoformat(row['created_at']))>timedelta(hours=23):
            await db.notification_result(row['id'],RuntimeError('Manual delivery review required'),manual=True)
            continue
        try:
            if row['kind']=='card':
                contents=json.loads(row['body'])
                title=contents.get('header',{}).get('contents',[{}])[0].get('text','予約のお知らせ')
                messages=[FlexMessage(alt_text=title,contents=FlexContainer.from_dict(contents))]
            else:
                messages=[TextMessage(text=row['body'][i:i+4500]) for i in range(0,len(row['body']),4500)]
            if len(messages)>5: raise ValueError('Notification too large')
            await api.push_message(PushMessageRequest(to=row['recipient'],messages=messages),x_line_retry_key=row['id'],_request_timeout=20)
        except Exception as exc:
            # 409 with the accepted-request ID means LINE accepted the original.
            if getattr(exc,'status',None)==409 and (getattr(exc,'headers',{}) or {}).get('x-line-accepted-request-id'):
                await db.notification_result(row['id'])
            else: await db.notification_result(row['id'],exc)
        else:
            await db.notification_result(row['id'])
