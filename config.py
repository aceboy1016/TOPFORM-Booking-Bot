"""
TOPFORM LINE Bot - Configuration
公式LINE Bot 設定管理モジュール
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file
env_path = Path(__file__).parent / ".env"
load_dotenv(env_path)


class Settings:
    """Application settings loaded from environment variables."""

    # LINE Messaging API
    LINE_CHANNEL_ACCESS_TOKEN: str = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    LINE_CHANNEL_SECRET: str = os.getenv("LINE_CHANNEL_SECRET", "")
    ADMIN_USER_ID: str = os.getenv("ADMIN_USER_ID", "")

    # Google Calendar API
    GOOGLE_CREDENTIALS_JSON: str = os.getenv("GOOGLE_CREDENTIALS_JSON", "")

    # Server
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"

    # Timezone
    TIMEZONE: str = "Asia/Tokyo"

    # 石原早見表 Web URL (既存の ishihara-booking Vercelサイト)
    HAYAMIHYO_URL: str = os.getenv("HAYAMIHYO_URL", "https://ishihara-booking.vercel.app")
    # 使い方の解説動画。挨拶メッセージ・「使い方」コマンド・お知らせで案内する。
    HOWTO_VIDEO_URL: str = os.getenv("HOWTO_VIDEO_URL", "https://youtube.com/shorts/hfrAOUP4Y6I")

    # Database (予約履歴用)
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", "./topform_line.db")
    DATABASE_BACKEND: str = os.getenv('DATABASE_BACKEND', 'sql')
    FIRESTORE_PROJECT: str = os.getenv('FIRESTORE_PROJECT', '')
    FIRESTORE_PREFIX: str = os.getenv('FIRESTORE_PREFIX', 'topform')
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")
    ADMIN_API_TOKEN: str = os.getenv("ADMIN_API_TOKEN", "")
    CUSTOMER_SHEET_NAME: str = os.getenv("CUSTOMER_SHEET_NAME", "")
    SESSION_TTL_MINUTES: int = 30
    BOOKING_SESSION_TTL_MINUTES: int = 7*24*60
    REQUIRE_PERSISTENT_DB: bool = bool(os.getenv("K_SERVICE"))

    # Google Sheets (顧客マスタ)
    GOOGLE_SHEET_ID: str = os.getenv("GOOGLE_SHEET_ID", "17jOb7Jh8xIlsmG9RJjdc0GUKykBVxEVkxpyw92sWkjk")

    # Business rules (also exported as module-level constants below)
    BOOKING_DEADLINE_HOURS = 12
    URGENT_CONTACT_DEADLINE_HOURS = 3

    @classmethod
    def validate(cls) -> list[str]:
        """Validate required settings and return list of missing ones."""
        missing = []
        if not cls.LINE_CHANNEL_ACCESS_TOKEN:
            missing.append("LINE_CHANNEL_ACCESS_TOKEN")
        if not cls.LINE_CHANNEL_SECRET:
            missing.append("LINE_CHANNEL_SECRET")
        if not cls.GOOGLE_CREDENTIALS_JSON:
            missing.append("GOOGLE_CREDENTIALS_JSON")
        if not cls.ADMIN_USER_ID:
            missing.append("ADMIN_USER_ID")
        if not cls.GOOGLE_SHEET_ID:
            missing.append("GOOGLE_SHEET_ID")
        if cls.DATABASE_BACKEND not in ('sql', 'firestore'):
            missing.append('DATABASE_BACKEND')
        if cls.DATABASE_BACKEND == 'firestore' and not cls.FIRESTORE_PROJECT:
            missing.append('FIRESTORE_PROJECT')
        if cls.REQUIRE_PERSISTENT_DB and cls.DATABASE_BACKEND == 'sql' and not cls.DATABASE_URL.startswith("postgresql+asyncpg://"):
            missing.append("DATABASE_URL (persistent PostgreSQL required in Cloud Run)")
        if cls.REQUIRE_PERSISTENT_DB and len(cls.ADMIN_API_TOKEN) < 32:
            missing.append("ADMIN_API_TOKEN (32+ characters)")
        if cls.REQUIRE_PERSISTENT_DB and not cls.CUSTOMER_SHEET_NAME:
            missing.append("CUSTOMER_SHEET_NAME")
        return missing


# Singleton instance
settings = Settings()


# ============================================================
# Google Calendar IDs (from ishihara-booking)
# ============================================================
CALENDAR_IDS = {
    "ishihara_work": "j.ishihara@topform.jp",
    "ishihara_private": "junnya1995@gmail.com",
    "ebisu": "ebisu@topform.jp",
    "hanzoomon": "light@topform.jp",
}

# ============================================================
# Business rules (module-level constants for import compatibility)
# ============================================================
SESSION_DURATION = 60  # minutes
TRAVEL_TIME = 60  # minutes (恵比寿⇔半蔵門の移動時間)
BOOKING_DEADLINE_HOURS = 12  # 予約変更・キャンセル締切（1回消化）：12時間前
URGENT_CONTACT_DEADLINE_HOURS = 3  # 直前連絡デッドライン（管理者通知）：3時間前
ADVANCE_BOOKING_MONTHS = 2  # 2ヶ月先まで予約可

# Google API (Calendar / Sheets) のHTTPタイムアウト（秒）
# 未設定だと応答が無い場合に無限待機し、ワーカー1個のCloud Runでは
# インスタンス全体が停止してLINEのWebhookも受けられなくなるため必須。
GOOGLE_API_TIMEOUT = 15

# サービスアカウントから直接カレンダーへ書き込むかどうか。
# greenine.co.jp の管理者設定が組織外アカウントへの編集権限を禁じており、
# どのサービスアカウントでも必ず403になるため停止している。代わりに
# gas/calendar-sync.gs が石原さん本人の権限で書き込む（docs/CALENDAR-SYNC.md）。
# 組織の設定が変われば、権限を付けたうえで True に戻すだけでよい。
# 権限の有無は GET /api/calendar/write-check で確認できる。
HOLD_SLOTS_ON_CALENDAR = False

# 祝日データが尽きる何日前から管理者へ知らせるか。
# 受付可能な期間へ未登録の年が入る前に気づけるだけの余裕を取る。
HOLIDAY_DATA_LEAD_DAYS = 90

# 営業時間
BUSINESS_HOURS = {
    "weekday": {"start": 8, "end": 23},  # 最終枠 22:00
    "weekend": {"start": 8, "end": 20},  # 土日。最終枠 19:00
    "holiday": {"start": 9, "end": 20},  # 平日の祝日。最終枠 19:00
}

# 22:00開始の枠（早見表 ishihara-booking の booking-logic.ts と同じルール）
# 恵比寿は常に受けない。半蔵門は下の開始時刻がすべて埋まっている日だけ受ける。
LATE_SLOT_HOUR = 22
LATE_SLOT_PRECEDING_STARTS = [(19, 0), (19, 30), (20, 0), (20, 30), (21, 0), (21, 30)]

# 恵比寿店：Room A, Room B (2部屋)
# 半蔵門店：最大3名同時
STORE_CAPACITY = {
    "ebisu": {"type": "rooms", "rooms": ["A", "B"]},
    "hanzoomon": {"type": "max", "max": 3},
}

# 祝日リスト
HOLIDAYS = {
    2025: [
        "2025-01-01", "2025-01-13", "2025-02-11", "2025-02-23", "2025-02-24",
        "2025-03-20", "2025-04-29", "2025-05-03", "2025-05-04", "2025-05-05",
        "2025-05-06", "2025-07-21", "2025-08-11", "2025-09-15", "2025-09-23",
        "2025-10-13", "2025-11-03", "2025-11-23", "2025-11-24",
    ],
    2026: [
        "2026-01-01", "2026-01-12", "2026-02-11", "2026-02-23",
        "2026-03-20", "2026-04-29", "2026-05-03", "2026-05-04", "2026-05-05",
        "2026-05-06", "2026-07-20", "2026-08-11", "2026-09-21", "2026-09-22",
        "2026-09-23", "2026-10-12", "2026-11-03", "2026-11-23",
    ],
    2027: [
        "2027-01-01", "2027-01-11", "2027-02-11", "2027-02-23",
        "2027-03-21", "2027-03-22", "2027-04-29", "2027-05-03",
        "2027-05-04", "2027-05-05", "2027-07-19", "2027-08-11",
        "2027-09-20", "2027-09-23", "2027-10-11", "2027-11-03", "2027-11-23",
    ],
    # 春分3/20・秋分9/22（閏年）。日曜に当たる祝日が無く振替休日なし。
    # 内閣府の確定版は2027年2月公表。公表後に照合すること。
    2028: [
        "2028-01-01", "2028-01-10", "2028-02-11", "2028-02-23",
        "2028-03-20", "2028-04-29", "2028-05-03", "2028-05-04",
        "2028-05-05", "2028-07-17", "2028-08-11", "2028-09-18",
        "2028-09-22", "2028-10-09", "2028-11-03", "2028-11-23",
    ],
}

# 強制休業日
FORCED_CLOSED_DAYS = ["2026-02-24"]

# ============================================================
# TOPFORM detection patterns (from booking-logic.ts)
# ============================================================
TOPFORM_PATTERNS = [
    r"topform.*石原.*淳哉",
    r"topform.*石原\s*淳哉",
    r"topform.*石原.*淳哉.*hallel",
    r"topform.*石原.*淳",
]

# ============================================================
# 休日判定キーワード (終日イベント)
# ============================================================
BLOCKING_KEYWORDS = ["休日", "休み", "OFF", "off", "祝日"]
UNAVAILABLE_KEYWORD = "予約不可"

# ============================================================
# Bot persona
# ============================================================
BOT_NAME = "TOPFORM予約Bot"
STORE_NAMES = {
    "ebisu": "恵比寿店",
    "hanzoomon": "半蔵門店",
}
