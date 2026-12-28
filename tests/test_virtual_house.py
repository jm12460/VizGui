"""Random evenings in the simulated house (virtual_house.py): hundreds of
people's choices, held against the rules in house_rules.py.

A failure prints the seed and the shortest list of actions that still breaks
the same rule. Look at more evenings than the few run here with

    VIZGUI_HOUSE_EVENINGS=500 VIZGUI_HOUSE_FROM=1000 python -m pytest tests/test_virtual_house.py
"""
import functools
import itertools
import os
import random

import pytest
from PySide6.QtWidgets import QApplication

from virtual_house import House

EVENINGS = int(os.environ.get("VIZGUI_HOUSE_EVENINGS", "12"))
FIRST = int(os.environ.get("VIZGUI_HOUSE_FROM", "0"))
ACTIONS = 40
TRIES = int(os.environ.get("VIZGUI_HOUSE_TRIES", "80"))     # to shorten a failure


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def houses(tmp_path):
    """Makes houses, one at a time; each starts empty."""
    count, opened = itertools.count(), []

    def new(seed=0, **options):
        while opened:
            opened.pop().close()
        folder = tmp_path / str(next(count))
        folder.mkdir()
        opened.append(House(folder, seed, **options))
        return opened[-1]
    yield new
    while opened:
        opened.pop().close()


class Person:
    """Decides what happens next, from what the windows show."""
    def __init__(self, seed, trouble=True, people=1):
        self.r, self.who, self.trouble = random.Random(seed), 0, trouble
        self.people = people

    def pause(self):
        """Mostly a moment, sometimes a while."""
        kind = self.r.random()
        low, high = ((0.2, 2) if kind < 0.3 else (3, 12) if kind < 0.55 else
                     (20, 90) if kind < 0.85 else (100, 900))
        return ("wait", round(self.r.uniform(low, high), 1))

    def next(self, house):
        r = self.r
        if r.random() < 0.15:
            self.who = r.randrange(3)
        who, offer = self.who, house.computers[self.who].offer
        if offer is not None and r.random() < 0.7:
            return ("banner", who, "continue" if r.random() < 0.75 else "dismiss")
        if house.computers[who].in_use.asking and r.random() < 0.8:
            return ("in_use", who, r.choice((None, 0, 1, 2, 3)))
        choices = [(5, ("play", who, r.randrange(8), r.random() < 0.2)),
                   (5, ("pick", who, r.randrange(4))),
                   (7, ("button", who, r.choice(("playpause", "playpause", "stop", "next",
                                                 "prev", "rewind", "forward")))),
                   (2, ("jump", who, round(r.choice((r.random(), r.uniform(0.9, 0.99))), 3))),
                   (1, ("by_hand", r.randrange(5), r.choice(("pause", "stop", "close"))))]
        if self.people > 1:
            choices += [(1.5, ("person", who)), (0.3, ("keep", who))]
        if self.trouble:
            choices += [(0.6, ("tv_drops_out", r.randrange(2), round(r.uniform(3, 60) ** 1.4))),
                        (0.3, ("offline", who, round(r.uniform(3, 90)))),
                        (0.3, ("restart",)),
                        (0.2, ("someone_else_casts", r.randrange(2)))]
        return r.choices([c for _, c in choices], [w for w, _ in choices])[0]


def evening(house, seed, actions=ACTIONS, trouble=True):
    """Live through one, up to the first broken rule. -> what was done"""
    person, done = Person(seed, trouble, len(house.people)), []
    while len(done) < 2 * actions and not house.broken:
        for action in (person.next(house), person.pause()):
            done.append(action)
            house.do(action)
            if house.broken:
                break
    return done


def replay(house, actions):
    for action in actions:
        house.do(action)
        if house.broken:
            break
    return house.broken[0][0] if house.broken else None


def shorten(new_house, seed, actions, rule, tries=TRIES):
    """The shortest list found that still breaks ``rule``."""
    size = max(1, len(actions) // 2)
    while size and tries:
        i, shorter = 0, False
        while i < len(actions) and tries:
            tries -= 1
            fewer = actions[:i] + actions[i + size:]
            if replay(new_house(seed), fewer) == rule:
                actions, shorter = fewer, True
            else:
                i += size
        size = size if shorter and size == 1 else size // 2
    return actions


def report(new_house, seed, actions, rule):
    actions = shorten(new_house, seed, actions, rule)
    house = new_house(seed)
    replay(house, actions)
    lines = "\n".join(house.trace[-40:])
    return f"seed {seed}: {house.broken[0]}\n\nactions = {actions}\n\n{lines}"


@pytest.mark.parametrize("on_windows", [False, True], ids=["server", "windows desktop"])
@pytest.mark.parametrize("seed", range(FIRST, FIRST + EVENINGS))
def test_an_evening(houses, seed, on_windows):
    houses = functools.partial(houses, on_windows=on_windows)
    house = houses(seed)
    actions = evening(house, seed)
    if house.broken:
        pytest.fail(report(houses, seed, actions, house.broken[0][0]), pytrace=False)


@pytest.mark.parametrize("private", [False, True], ids=["open", "private"])
@pytest.mark.parametrize("seed", range(FIRST, FIRST + EVENINGS))
def test_an_evening_with_two_people(houses, seed, private):
    """Each with a history of their own, changing places at the same computers.
    ``private``: the VLC on the server is only for one of them."""
    houses = functools.partial(houses, people=2, private=private)
    house = houses(seed)
    actions = evening(house, seed)
    if house.broken:
        pytest.fail(report(houses, seed, actions, house.broken[0][0]), pytrace=False)
