"""A weekday written between the date and the time must not glue them together."""
from datetime import datetime
import pytest
from booking_rules import JST
from date_parser import parse_dates

NOW = JST.localize(datetime(2026, 12, 23, 9))


@pytest.mark.parametrize('text,expected', [
    ('1/2土曜17:00', ['2027-01-02']),
    ('1/2(土)17:00', ['2027-01-02']),
    ('1/3日曜17:00', ['2027-01-03']),
    ('1/3日曜日10時', ['2027-01-03']),
    ('1/5火曜17:00', ['2027-01-05']),
    ('1/5（火）10:00', ['2027-01-05']),
    ('2027/2/1月曜19:30', ['2027-02-01']),
    ('12/27日曜17:00', ['2026-12-27']),
    ('1/5(火)10:00と1/6(水)11:00', ['2027-01-05', '2027-01-06']),
    # Lists and ranges still read through the weekday.
    ('1/5(火),7,9', ['2027-01-05', '2027-01-07', '2027-01-09']),
    ('1/5(火)〜1/7(木)', ['2027-01-05', '2027-01-06', '2027-01-07']),
])
def test_weekday_between_date_and_time(text, expected):
    assert [d.strftime('%Y-%m-%d') for d in parse_dates(text, NOW)] == expected
