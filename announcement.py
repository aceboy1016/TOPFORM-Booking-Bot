"""Announcements broadcast once to every friend of the account.

Sending rides on the five-minute notification job, so an announcement goes out
within a few minutes of its time without any new infrastructure. The outbox is
not used: it drains five messages per run, which would trickle one announcement
out over hours.

An announcement must never go out twice. A claim keeps two instances from
dispatching the same one, and the LINE retry key makes a repeated delivery of
the same broadcast a no-op on LINE's side.
"""
import logging
import uuid
from datetime import datetime, timedelta

from linebot.v3.messaging import BroadcastRequest, TextMessage

from booking_rules import JST
from config import settings
from database import db

logger = logging.getLogger(__name__)

# Fixed, so every attempt at one announcement carries the same retry key.
NAMESPACE = uuid.UUID('6f1d1f4c-27a8-4d0e-9a3b-6c2f0d8e4a71')


def announcements():
    """Every announcement this build knows about, in time order.

    Built fresh rather than held as a constant so the video link follows
    settings instead of whatever was set when the module was imported.
    """
    return [
        {
            'id': 'howto-video-202612',
            'send_at': datetime(2026, 12, 2, 12, 0, tzinfo=JST),
            'body': (
                '📹 予約Botの使い方を動画にしました\n\n'
                'いつもご利用ありがとうございます。\n'
                '「どう使えばいいか分かりにくい」というお声をいただいていたので、'
                '使い方を1本の動画にまとめました。\n\n'
                '▼ 使い方（1分28秒）\n'
                + settings.HOWTO_VIDEO_URL + '\n\n'
                '動画でわかること\n'
                '・日時を1行送るだけで予約できます\n'
                '　（例）12/5 19:00 恵比寿\n'
                '・「予約確認」で今のご予約が見られます\n'
                '・変更も「◯日を◯日に変更したい」と文章のままでOK\n\n'
                'このトークにそのまま送ってみてください😊'
            ),
        },
    ]


def key_for(ident):
    return 'announce:' + ident


def retry_key(ident):
    return str(uuid.uuid5(NAMESPACE, ident))


def _transient(exc):
    """Whether a later attempt could still succeed."""
    status = getattr(exc, 'status', None)
    return status is None or status == 429 or status >= 500


async def dispatch(api, now=None):
    """Broadcast every announcement that is due. Returns the ids sent."""
    if api is None: return []
    now = now or datetime.now(JST)
    sent = []
    for ann in announcements():
        if now < ann['send_at']: continue
        key = key_for(ann['id'])
        if await db.is_done(key): continue
        owner = await db.claim(key, ttl=600)
        if not owner: continue
        # A day late is no longer the announcement that was planned, and a
        # month's message quota does not come back within the retry window.
        if now - ann['send_at'] > timedelta(hours=24):
            await db.release(key, owner, done=True)
            await _warn_admin(ann, RuntimeError('24時間以内に送信できませんでした'), False)
            continue
        try:
            await api.broadcast(
                BroadcastRequest(messages=[TextMessage(text=ann['body'])]),
                x_line_retry_key=retry_key(ann['id']))
        except Exception as exc:
            logger.exception('Announcement %s failed to broadcast', ann['id'])
            retryable = _transient(exc)
            # A rejected announcement is closed rather than retried forever.
            await db.release(key, owner, done=not retryable)
            await _warn_admin(ann, exc, retryable)
        else:
            await db.release(key, owner, done=True)
            sent.append(ann['id'])
            logger.info('Announcement %s broadcast to all friends', ann['id'])
    return sent


async def _warn_admin(ann, exc, retryable):
    """A failed announcement is invisible otherwise: nobody is waiting for it."""
    if not settings.ADMIN_USER_ID: return
    try:
        await db.enqueue(
            'announce-failed:' + ann['id'] + (':retry' if retryable else ''),
            settings.ADMIN_USER_ID,
            '⚠️ お知らせの一斉送信に失敗しました。\n\n'
            '📢 ' + ann['id'] + '\n'
            '理由: ' + str(exc)[:200] + '\n\n'
            + ('数分後に自動で再試行します。' if retryable
               else 'このお知らせは送信されません。内容をご確認ください。'))
    except Exception:
        logger.exception('Could not warn the administrator about %s', ann['id'])
