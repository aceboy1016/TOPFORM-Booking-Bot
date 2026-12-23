"""Date parsing without losing month/year or relative-week context."""
import calendar
import re
import unicodedata
from datetime import datetime, timedelta
from booking_rules import JST, as_jst

# Members list days against one month: "11.25.27.30", "11/25,27,30", "25,27,30日".
# Read literally only the first date survives and the rest are silently dropped,
# so each listed day is written out in full before anything else is read.
# A trailing day that leads its own date ("11/25,12/3") is left for the normal
# patterns, and a time ("11/25,14:00") is never taken for a day.
_MORE_DAYS = r'(?:\s*[.,、・/]\s*\d{1,2}日?(?![/月:：\d]))+'
_ISO_LIST = re.compile(r'(?<!\d)(\d{4})[/年-](\d{1,2})[/月-](\d{1,2})日?(' + _MORE_DAYS + r')')
_MONTH_LIST = re.compile(r'(?<![\d/年-])(\d{1,2})[/月.](\d{1,2})日?(' + _MORE_DAYS + r')')
_DAY_LIST = re.compile(r'(?<![\d/月.])(\d{1,2})((?:\s*[.,、・]\s*\d{1,2}(?![/月:：\d]))+)日')


def expand_day_lists(text: str) -> str:
    """Write every day of a list out as its own date.

    "11.25.27.30" is one month's days. A day smaller than the one before it has
    crossed into the next month, so "12.30.1" means 12/30 and 1/1 — not a 12/1
    that already went by, which then rolls a whole year forward.
    """
    def walk(first, rest, month):
        """Pair each day with its month, rolling over when the day drops."""
        days = [int(first)] + [int(day) for day in re.findall(r'\d{1,2}', rest)]
        previous = carried = 0
        for day in days:
            if day < previous: carried += 1
            previous = day
            yield day, (month - 1 + carried) % 12 + 1, carried

    def spell_iso(m):
        year, month = int(m[1]), int(m[2])
        return ' '.join(f'{year + (month - 1 + carried) // 12}/{rolled}/{day}'
                        for day, rolled, carried in walk(m[3], m[4], month))

    def spell_month(m):
        return ' '.join(f'{rolled}/{day}'
                        for day, rolled, _ in walk(m[2], m[3], int(m[1])))

    def spell_day(m):
        # No month is named, so there is nothing to roll; the month is settled
        # further on, against today.
        return ' '.join(day + '日' for day in [m[1]] + re.findall(r'\d{1,2}', m[2]))

    text = _ISO_LIST.sub(spell_iso, text)
    text = _MONTH_LIST.sub(spell_month, text)
    return _DAY_LIST.sub(spell_day, text)


def parse_dates(text: str, now: datetime | None = None) -> list[datetime]:
    now = as_jst(now or datetime.now(JST))
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    text = unicodedata.normalize('NFKC', text)
    # Leave a space where the weekday was: "1/2土曜17:00" must not become 1/21 7:00.
    text = re.sub(r'((?:\d{4}[/年-])?\d{1,2}[/月.-]\d{1,2}日?)\s*(?:[（(]?[月火水木金土日]曜(?:日)?[）)]?|[（(][月火水木金土日][）)])', r'\1 ', text)
    text = expand_day_lists(text)
    dates = set()
    def add(y, m, d):
        try: dates.add(JST.localize(datetime(y, m, d)))
        except ValueError: pass
    # Explicit ISO/year dates take precedence over substrings and weekday labels.
    pattern = r'(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?'
    for m in re.finditer(pattern, text): add(*map(int, m.groups()))
    rest = re.sub(pattern, '', text)
    for word, delta in [('明後日',2),('あさって',2),('明日',1),('今日',0)]:
        if word in rest: dates.add(today + timedelta(days=delta)); rest = rest.replace(word,'')
    weekdays = {'月':0,'火':1,'水':2,'木':3,'金':4,'土':5,'日':6}
    wd_pattern = r'(再来週|来週|今週)?\s*の?\s*([月火水木金土日])曜(?:日)?'
    month_match = re.search(r'(?<!\d)(\d{1,2})月', rest)
    month_context = int(month_match[1]) if month_match else None
    if month_context and not 1 <= month_context <= 12: return sorted(dates)
    year_context = now.year + int(bool(month_context and month_context < now.month))
    for m in re.finditer(wd_pattern, rest):
        week, wd = m.groups(); target = weekdays[wd]
        if month_context and not week:
            for day in range(1,calendar.monthrange(year_context,month_context)[1]+1):
                candidate = JST.localize(datetime(year_context,month_context,day))
                if candidate >= today and candidate.weekday()==target: dates.add(candidate)
        elif week:
            offset = {'今週':0,'来週':7,'再来週':14}[week]
            dates.add(today + timedelta(days=-today.weekday()+target+offset))
        else: dates.add(today + timedelta(days=(target-today.weekday())%7))
    rest = re.sub(wd_pattern,'',rest)
    md_pattern = r'(?<!\d)(\d{1,2})[/月.](\d{1,2})日?'
    spans=[]
    for m in re.finditer(md_pattern,rest):
        month,day=map(int,m.groups()); year=now.year
        try:
            if datetime(year,month,day).date()<today.date(): year+=1
            add(year,month,day); spans.append(m.span())
        except ValueError: pass
    rest=re.sub(md_pattern,'',rest)
    for m in re.finditer(r'(?<!\d)(\d{1,2})日',rest):
        day=int(m[1]); month=month_context or now.month; year=year_context if month_context else now.year
        if not month_context and day<now.day:
            month+=1
            if month==13: year+=1;month=1
        add(year,month,day)
    if month_context and not dates:
        for day in range(1,calendar.monthrange(year_context,month_context)[1]+1):
            candidate=JST.localize(datetime(year_context,month_context,day))
            if candidate>=today: dates.add(candidate)
    # Bare periods are ranges; a qualified weekday keeps its single-day meaning.
    if not dates:
        period=re.search(r'(再来週|来週|今週|今月|来月|週末)', text)
        if period:
            word=period[1]
            if word in ('今月','来月'):
                year,month=now.year,now.month+(word=='来月')
                if month==13: year,month=year+1,1
                first=today if word=='今月' else JST.localize(datetime(year,month,1))
                last=JST.localize(datetime(year,month,calendar.monthrange(year,month)[1]))
            else:
                offset={'今週':0,'来週':7,'再来週':14,'週末':0}[word]
                first=today+timedelta(days=-today.weekday()+offset+(5 if word=='週末' else 0))
                last=today+timedelta(days=-today.weekday()+offset+6)
                first=max(first,today)
            for i in range(max(0,(last-first).days+1)): dates.add(first+timedelta(days=i))
    ordered=sorted(dates)
    if len(ordered)==2 and re.search(r'(?:日|\d)\s*(?:から|〜|~|～)\s*(?:\d)',text):
        first,last=ordered
        if (last-first).days<=62:
            ordered=[first+timedelta(days=i) for i in range((last-first).days+1)]
    return ordered
