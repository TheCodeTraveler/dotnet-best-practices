from __future__ import annotations

import csv
import os
import unittest
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set

from newest_xcode_and_os import workload_set_choice
from newest_xcode_and_os.version_numbers import numeric_key
from newest_xcode_and_os.workload_set_choice import WorkloadSet

from .helpers import FIXTURES_FOLDER

NOW = datetime(2026, 12, 18, 2, 17, tzinfo=timezone.utc)
LONG_AGO = NOW - timedelta(days=30)


def make_set(version: str, xcode: Optional[str], published: datetime = LONG_AGO, band: str = '11.0.100',
             is_listed: bool = True, maccatalyst_xcode: Optional[str] = 'same') -> WorkloadSet:
    return WorkloadSet(version, band, published, is_listed, xcode, xcode if maccatalyst_xcode == 'same' else maccatalyst_xcode)


def reasons_by_version(skipped: tuple) -> Dict[str, str]:
    return {skip.workload_set.version: skip.reason for skip in skipped}


class CaseTableTests(unittest.TestCase):
    def test_keeps_the_pinned_set_when_its_xcode_is_ga_and_nothing_newer_is_usable(self) -> None:
        # Arrange
        sets = [make_set('11.0.100', '27.1'), make_set('11.0.101', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.1', '27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version, choice.skipped), (workload_set_choice.KEEP, '11.0.101', ()))

    def test_takes_the_newest_usable_set(self) -> None:
        # Arrange
        sets = [make_set('11.0.100', '27.1'), make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.100', {'27.1', '27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.MOVE, '11.0.101.1'))

    def test_keeps_its_set_when_newer_sets_need_an_xcode_that_is_not_ga(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.2'), make_set('11.0.101.2', '27.3')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101.1', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.KEEP, '11.0.101.1'))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101.2': workload_set_choice.SKIP_XCODE_NOT_GA})

    def test_skips_a_set_whose_ios_and_maccatalyst_xcodes_differ_and_notes_it(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.2'), make_set('11.0.101.2', '27.3', maccatalyst_xcode='27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2', '27.3'}, NOW)
        none_usable = workload_set_choice.choose_set(sets, '11.0.101', {'27.3'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.MOVE, '11.0.101.1'))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101.2': workload_set_choice.SKIP_IOS_AND_MACCATALYST_DIFFER})
        self.assertEqual(none_usable.kind, workload_set_choice.NO_USABLE_SET)
        self.assertEqual(reasons_by_version(none_usable.skipped)['11.0.101.2'], workload_set_choice.SKIP_IOS_AND_MACCATALYST_DIFFER)

    def test_skips_a_newer_set_with_an_older_xcode_until_it_is_24_hours_old(self) -> None:
        # Arrange
        just_published = NOW - timedelta(hours=23, minutes=59)
        sets = [make_set('11.0.101', '27.3'), make_set('11.0.101.1', '27.2', published=just_published)]
        ga = {'27.2', '27.3'}

        # Act
        waiting = workload_set_choice.choose_set(sets, '11.0.101', ga, NOW)
        settled = workload_set_choice.choose_set(sets, '11.0.101', ga, NOW + timedelta(minutes=1))

        # Assert
        self.assertEqual((waiting.kind, waiting.chosen.version), (workload_set_choice.KEEP, '11.0.101'))
        self.assertEqual(reasons_by_version(waiting.skipped), {'11.0.101.1': workload_set_choice.SKIP_NEWER_SET_WITH_OLDER_XCODE})
        self.assertEqual((settled.kind, settled.chosen.version), (workload_set_choice.MOVE, '11.0.101.1'))

    def test_the_24_hour_wait_does_not_apply_to_a_newer_set_with_the_same_or_a_newer_xcode(self) -> None:
        # Arrange
        just_published = NOW - timedelta(minutes=5)
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.2', published=just_published),
                make_set('11.0.101.2', '27.3', published=just_published)]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2', '27.3'}, NOW)

        # Assert
        self.assertEqual(choice.chosen.version, '11.0.101.2')

    def test_the_24_hour_wait_counts_from_the_publish_time_of_the_set_not_from_its_version(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.3', published=NOW - timedelta(days=9)),
                make_set('11.0.101.1', '27.2', published=NOW - timedelta(hours=25))]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2', '27.3'}, NOW)

        # Assert
        self.assertEqual(choice.chosen.version, '11.0.101.1')

    def test_when_the_pins_xcode_left_the_image_it_takes_the_newest_usable_set(self) -> None:
        # Arrange
        sets = [make_set('11.0.100', '27.2'), make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.3'),
                make_set('11.0.101.2', '27.3'), make_set('11.0.102', '27.4')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.3', '27.4'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.MOVE, '11.0.102'))

    def test_moves_into_a_newer_band(self) -> None:
        # Arrange
        sets = [make_set('11.0.100', '27.1'), make_set('11.0.101', '27.1'), make_set('11.0.200', '27.2', band='11.0.200')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.MOVE, '11.0.200'))

    def test_returns_the_chosen_sets_own_xcode_for_the_planner_to_pair_with_it(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.chosen.version, choice.chosen.xcode), ('11.0.101.1', '27.2'))

    def test_reports_no_usable_set_when_no_set_from_the_pin_up_has_a_ga_xcode(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', '27.3')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'28.0'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen), (workload_set_choice.NO_USABLE_SET, None))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101': workload_set_choice.SKIP_XCODE_NOT_GA, '11.0.101.1': workload_set_choice.SKIP_XCODE_NOT_GA})

    def test_leaves_the_pin_alone_when_it_is_a_preview_set(self) -> None:
        # Arrange
        sets = [make_set('12.0.100-preview.1.25555.1', '28.0', band='12.0.100'), make_set('12.0.100', '28.0', band='12.0.100')]

        # Act
        choice = workload_set_choice.choose_set(sets, '12.0.100-preview.1.25555.1', {'28.0'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen, choice.left_alone_reason), (workload_set_choice.LEFT_ALONE, None, workload_set_choice.LEFT_ALONE_PIN_IS_NOT_A_GA_SET))

    def test_leaves_the_pin_alone_when_it_is_unreadable_even_if_a_usable_set_is_above_it(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', None, maccatalyst_xcode=None), make_set('11.0.101.1', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen, choice.left_alone_reason), (workload_set_choice.LEFT_ALONE, None, workload_set_choice.LEFT_ALONE_PIN_IS_UNREADABLE))

    def test_leaves_the_pin_alone_when_it_is_not_among_the_sets(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.100', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.left_alone_reason), (workload_set_choice.LEFT_ALONE, workload_set_choice.LEFT_ALONE_PIN_IS_NOT_IN_THE_SETS))


class OtherChoiceTests(unittest.TestCase):
    def test_never_chooses_a_lower_set_even_when_a_lower_set_has_the_better_xcode(self) -> None:
        # Arrange
        sets = [make_set('11.0.100', '27.3'), make_set('11.0.101', '27.1'), make_set('11.0.101.1', '27.1')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101.1', {'27.3'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen), (workload_set_choice.NO_USABLE_SET, None))
        self.assertNotIn('11.0.100', reasons_by_version(choice.skipped))

    def test_compares_set_versions_numerically_not_as_text(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.9', '27.2'), make_set('11.0.101.10', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual(choice.chosen.version, '11.0.101.10')

    def test_skips_an_unreadable_set_and_notes_it(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.1', None, maccatalyst_xcode=None)]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.KEEP, '11.0.101'))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101.1': workload_set_choice.SKIP_UNREADABLE})

    def test_keeps_an_unlisted_pinned_set_but_never_moves_to_another_unlisted_set(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2', is_listed=False), make_set('11.0.101.1', '27.2', is_listed=False)]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.KEEP, '11.0.101'))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101.1': workload_set_choice.SKIP_UNLISTED})

    def test_never_returns_a_preview_set_when_a_ga_pin_has_preview_sets_beside_it(self) -> None:
        # Arrange
        sets = [make_set('11.0.101', '27.2'), make_set('11.0.101.5-preview.1.1', '27.2')]

        # Act
        choice = workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual((choice.kind, choice.chosen.version), (workload_set_choice.KEEP, '11.0.101'))
        self.assertEqual(reasons_by_version(choice.skipped), {'11.0.101.5-preview.1.1': workload_set_choice.SKIP_NOT_A_GA_SET})

    def test_does_not_change_the_sets_it_is_given(self) -> None:
        # Arrange
        sets = [make_set('11.0.101.1', '27.2'), make_set('11.0.101', '27.2')]
        before = list(sets)

        # Act
        workload_set_choice.choose_set(sets, '11.0.101', {'27.2'}, NOW)

        # Assert
        self.assertEqual(sets, before)


def load_net10_sets() -> List[WorkloadSet]:
    path = os.path.join(FIXTURES_FOLDER, 'workload-set-choice', 'net10-sets.tsv')
    with open(path, encoding='utf-8', newline='') as table:
        rows = csv.reader((line for line in table if not line.startswith('#')), delimiter='\t')
        return [WorkloadSet(version, band, datetime.strptime(published, '%Y-%m-%dT%H:%MZ').replace(tzinfo=timezone.utc),
                            is_listed == 'true', ios_xcode, maccatalyst_xcode)
                for version, band, published, is_listed, ios_xcode, maccatalyst_xcode in rows]


def xcode_ga_dates(sets: List[WorkloadSet], days_after_first_set: int) -> Dict[str, datetime]:
    first_needing: Dict[str, datetime] = {}
    for workload_set in sorted(sets, key=lambda candidate: candidate.published):
        first_needing.setdefault(workload_set.xcode, workload_set.published)
    earliest = min(first_needing.values())
    return {xcode: datetime.min.replace(tzinfo=timezone.utc) if published == earliest else published + timedelta(days=days_after_first_set)
            for xcode, published in first_needing.items()}


def xcodes_on_image(ga_dates: Dict[str, datetime], now: datetime, removes_old_majors: bool) -> Set[str]:
    present = {xcode for xcode, ga_date in ga_dates.items() if ga_date <= now}
    if removes_old_majors:
        newest_major = max((int(xcode.split('.')[0]) for xcode in present), default=0)
        present = {xcode for xcode in present if int(xcode.split('.')[0]) == newest_major}
    return present


def nights() -> List[datetime]:
    first = datetime(2025, 11, 11, 2, 17, tzinfo=timezone.utc)
    return [first + timedelta(days=day) for day in range((datetime(2026, 12, 16) - datetime(2025, 11, 11)).days + 1)]


class ReplayOverTheNet10YearTests(unittest.TestCase):
    """Replays the nightly choice over the real .NET 10 workload-set history on synthetic images."""

    def test_replay_input_is_the_checked_in_history(self) -> None:
        # Act
        sets = load_net10_sets()

        # Assert
        self.assertEqual(len(sets), 41)
        self.assertEqual({workload_set.band for workload_set in sets}, {'10.0.100', '10.0.400'})

    def test_choices_hold_every_night_for_each_image_variant(self) -> None:
        # Arrange
        sets = load_net10_sets()
        for days_after_first_set in (0, 7, 30):
            for removes_old_majors in (False, True):
                with self.subTest(days_after_first_set=days_after_first_set, removes_old_majors=removes_old_majors):
                    ga_dates = xcode_ga_dates(sets, days_after_first_set)
                    pin = '10.0.100'

                    for now in nights():
                        visible = [workload_set for workload_set in sets if workload_set.published <= now]
                        if not visible:
                            continue
                        ga = xcodes_on_image(ga_dates, now, removes_old_majors)

                        # Act
                        choice = workload_set_choice.choose_set(visible, pin, ga, now)

                        # Assert
                        night = now.date().isoformat()
                        self.assertNotEqual(choice.kind, workload_set_choice.LEFT_ALONE, night)
                        if choice.kind == workload_set_choice.NO_USABLE_SET:
                            self.assert_nothing_from_the_pin_up_is_usable(visible, pin, ga, now, night)
                            continue
                        self.assertIn(choice.chosen.xcode, ga, night)
                        self.assertGreaterEqual(numeric_key(choice.chosen.version), numeric_key(pin), night)
                        self.assertLessEqual(choice.chosen.published, now)
                        self.assert_no_usable_set_is_newer(visible, choice.chosen, self.xcode_of(sets, pin), ga, now, night)
                        pin = choice.chosen.version

                    self.assertGreater(numeric_key(pin), numeric_key('10.0.100'))

    def test_the_pin_reaches_the_newest_set_when_every_xcode_is_ga(self) -> None:
        # Arrange
        sets = load_net10_sets()
        ga = {workload_set.xcode for workload_set in sets}
        now = datetime(2026, 12, 18, 2, 17, tzinfo=timezone.utc)

        # Act
        choice = workload_set_choice.choose_set(sets, '10.0.100', ga, now)

        # Assert
        self.assertEqual(choice.chosen.version, '10.0.405.2')

    @staticmethod
    def xcode_of(sets: List[WorkloadSet], version: str) -> Optional[str]:
        return next(workload_set.xcode for workload_set in sets if workload_set.version == version)

    def assert_no_usable_set_is_newer(self, visible: List[WorkloadSet], chosen: WorkloadSet, pinned_xcode: Optional[str],
                                      ga: Set[str], now: datetime, night: str) -> None:
        for workload_set in visible:
            if numeric_key(workload_set.version) <= numeric_key(chosen.version) or workload_set.xcode not in ga:
                continue
            is_settling = (numeric_key(workload_set.xcode) < numeric_key(pinned_xcode)
                           and now - workload_set.published < workload_set_choice.NEWEST_SET_WITH_OLDER_XCODE_WAIT)
            self.assertTrue(is_settling, '%s: %s is newer than the choice %s and usable' % (night, workload_set.version, chosen.version))

    def assert_nothing_from_the_pin_up_is_usable(self, visible: List[WorkloadSet], pin: str, ga: Set[str], now: datetime, night: str) -> None:
        pinned_xcode = self.xcode_of(visible, pin)
        for workload_set in visible:
            if numeric_key(workload_set.version) < numeric_key(pin) or workload_set.xcode not in ga:
                continue
            is_settling = (numeric_key(workload_set.xcode) < numeric_key(pinned_xcode)
                           and now - workload_set.published < workload_set_choice.NEWEST_SET_WITH_OLDER_XCODE_WAIT)
            self.assertTrue(is_settling, '%s: %s is usable but nothing was chosen' % (night, workload_set.version))


if __name__ == '__main__':
    unittest.main()
