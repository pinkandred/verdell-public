"""Reading time in Chris's words, deterministically and in local time."""

from datetime import datetime

from verdell.history.events import clean
from verdell.history.when import read, when

NOW = datetime(2026, 9, 26, 15, 30).timestamp()  # a Saturday afternoon


def day(ts):
    return datetime.fromtimestamp(ts).strftime("%a %d %H:%M")


def test_yesterday_is_the_whole_day_and_its_end_is_the_point():
    w = read("What changed with player movement yesterday?", NOW)
    assert w.label == "yesterday" and day(w.since) == "Fri 25 00:00" and day(w.point) == "Fri 25 23:59"
    assert w.matched == "yesterday"


def test_since_yesterday_runs_to_now():
    w = read("What happened since yesterday?", NOW)
    assert w.label == "since yesterday" and day(w.since) == "Fri 25 00:00" and w.until == NOW


def test_last_weekday_and_dates():
    assert day(read("What was true last Tuesday?", NOW).point) == "Tue 22 23:59"
    assert day(read("what was current last saturday", NOW).since) == "Sat 19 00:00"  # "last" never means today
    assert day(read("the project on 2026-09-20", NOW).since) == "Sun 20 00:00"
    assert day(read("as of 21 September", NOW).since) == "Mon 21 00:00"
    assert day(read("3 days ago", NOW).since) == "Wed 23 00:00"


def test_no_time_words_means_no_window():
    assert read("Why does Show Me run off-screen?", NOW) is None
    assert read("What may have changed with the jump?", NOW) is None


def test_human_times_and_approximation():
    assert when(NOW - 60, NOW).startswith("today ")
    assert when(NOW - 86400, NOW).startswith("yesterday ")
    assert when(NOW - 86400, NOW, approximate=True).startswith("about yesterday")


def test_summaries_never_carry_workstation_paths():
    assert clean("Changed /home/user/Projects/platformer/scripts/player.gd") == "Changed player.gd"
    assert clean("Kept res://assets/verdell/hero_v3 as is") == "Kept res://assets/verdell/hero_v3 as is"
    assert clean("see scripts/player.gd") == "see scripts/player.gd"
