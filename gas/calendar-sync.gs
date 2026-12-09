/**
 * TOPFORM 予約Bot → Googleカレンダー 同期スクリプト
 *
 * なぜ必要か:
 *   予約Botのサービスアカウントは j.ishihara@topform.jp のカレンダーに
 *   書き込めない。greenine.co.jp の管理者設定で、組織外アカウントへの
 *   編集権限の付与が禁止されているため（サービスアカウントは常に組織外扱い）。
 *   このスクリプトは石原さん本人の権限で動くので、その制限を受けない。
 *
 * 何をするか:
 *   5分おきにBotへ問い合わせ、カレンダーに無い仮予約を作成し、
 *   仮予約でなくなったもの（確定・取消・見送り）を削除する。
 *   やった結果はBotへ報告するので、同じ予約を二度書くことはない。
 *
 * 設定は docs/CALENDAR-SYNC.md を参照。
 */

// 予約BotのURL。書き換える必要はない。
const BASE_URL = 'https://topform-booking-bot-wepdztdgra-an.a.run.app';

// 書き込み先。石原さんの業務カレンダー。
const CALENDAR_ID = 'j.ishihara@topform.jp';


/** 5分おきに呼ばれる本体。 */
function syncCalendar() {
  const token = PropertiesService.getScriptProperties().getProperty('ADMIN_API_TOKEN');
  if (!token) throw new Error('スクリプトプロパティ ADMIN_API_TOKEN が未設定です');
  const headers = { Authorization: 'Bearer ' + token };

  const response = UrlFetchApp.fetch(BASE_URL + '/api/calendar/queue',
    { headers: headers, muteHttpExceptions: true });
  if (response.getResponseCode() !== 200) {
    throw new Error('一覧の取得に失敗 (' + response.getResponseCode() + '): '
      + response.getContentText());
  }
  const queue = JSON.parse(response.getContentText());

  const calendar = CalendarApp.getCalendarById(CALENDAR_ID);
  if (!calendar) throw new Error('カレンダーを開けません: ' + CALENDAR_ID);

  const created = [];
  (queue.create || []).forEach(function (item) {
    const start = new Date(item.start);
    const end = new Date(item.end);
    // 報告が届かないまま再実行された場合に備え、現物を見てから作る。
    if (findTagged(calendar, start, end, item.id)) return;
    const event = calendar.createEvent(item.title, start, end,
      { description: tagFor(item.id) });
    created.push({ id: item.id, event_id: event.getId() });
  });

  const removed = [];
  (queue.remove || []).forEach(function (item) {
    try {
      const event = item.event_id ? calendar.getEventById(item.event_id) : null;
      if (event) event.deleteEvent();   // 手で消された後なら null。報告してよい。
      removed.push(item.id);
    } catch (error) {
      console.error('削除に失敗 ' + item.id + ': ' + error);
    }
  });

  if (created.length || removed.length) {
    const report = UrlFetchApp.fetch(BASE_URL + '/api/calendar/queue', {
      method: 'post',
      contentType: 'application/json',
      headers: headers,
      payload: JSON.stringify({ created: created, removed: removed }),
      muteHttpExceptions: true
    });
    if (report.getResponseCode() !== 200) {
      throw new Error('報告に失敗 (' + report.getResponseCode() + '): '
        + report.getContentText());
    }
  }
  console.log('作成 ' + created.length + ' 件 / 削除 ' + removed.length + ' 件');
}


/** 予約IDを予定の説明欄に残しておき、二重作成の判定に使う。 */
function tagFor(id) {
  return 'LINE仮予約 #' + id;
}

function findTagged(calendar, start, end, id) {
  const marker = tagFor(id);
  return calendar.getEvents(start, end).some(function (event) {
    return (event.getDescription() || '').indexOf(marker) >= 0;
  });
}


/** 最初に一度だけ実行する。5分おきのトリガーを張り直す。 */
function installTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === 'syncCalendar') ScriptApp.deleteTrigger(trigger);
  });
  ScriptApp.newTrigger('syncCalendar').timeBased().everyMinutes(5).create();
  console.log('5分おきのトリガーを設定しました');
}


/** 接続と権限の確認。予定は作らない。 */
function checkSetup() {
  const token = PropertiesService.getScriptProperties().getProperty('ADMIN_API_TOKEN');
  console.log('ADMIN_API_TOKEN: ' + (token ? '設定済み' : '未設定'));
  const calendar = CalendarApp.getCalendarById(CALENDAR_ID);
  console.log('カレンダー: ' + (calendar ? calendar.getName() : '開けません'));
  const response = UrlFetchApp.fetch(BASE_URL + '/api/calendar/queue',
    { headers: { Authorization: 'Bearer ' + token }, muteHttpExceptions: true });
  console.log('Bot接続: ' + response.getResponseCode() + ' ' + response.getContentText());
}
