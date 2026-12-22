# MY PACEへの「次回のご予約」の提供

MY PACE（お客様用のWebアプリ）のホームに、本人の次の予約を1件だけ表示するための読み取り専用の窓口。

- `POST /api/my-pace/next-booking`、本文は `{"line_user_id": "..."}`。IDはURLに入れない（アクセスログに残るため）。
- 認証は `Authorization: Bearer <MY_PACE_API_TOKEN>`。`ADMIN_API_TOKEN`とは別の値にする。このトークンでは予約の承認や一覧の取得はできない。
- 返すのは、日時・店舗・確定か仮予約か・変更の確認中かだけ。予約ID、カレンダーの件名、部屋、お名前は返さない。
- LINEの予約確認と同じ `booking_view.user_bookings` を使うため、LINEで見える予約と一致する。
- 顧客マスタに無いIDには `registered: false` を返す。カレンダーやマスタを読めないときは503。「予約なし」とは答えない。

## 設定

1. 32文字以上のランダムな値を作り、Cloud Runの環境変数 `MY_PACE_API_TOKEN` に設定する（できればSecret Manager）。
2. 同じ値をMY PACEのVercel（Production）の `BOOKING_API_TOKEN` に、BotのURLを `BOOKING_API_URL` に設定する。

未設定のあいだ、窓口は常に401を返す。止めるときは `MY_PACE_API_TOKEN` を消す。
