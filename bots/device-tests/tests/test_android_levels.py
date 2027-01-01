from __future__ import annotations

import json
import unittest
from typing import Any, Dict, Iterable, Optional

from newest_xcode_and_os import android_levels
from newest_xcode_and_os.android_levels import (
    ANDROID_PIN, PLATFORMS_URL, SYSTEM_IMAGES_URL, parse_platforms, parse_system_images, plan_android_changes,
    read_android_index)
from newest_xcode_and_os.data_types import AndroidEntry, AppleLabel, FamilyPlan, PinnedVersions, SafeChange
from newest_xcode_and_os.errors import AndroidIndexFormatError
from newest_xcode_and_os.pinned_versions import read_pinned_versions_from_texts
from newest_xcode_and_os.version_numbers import parse_android_level

from .helpers import (FakeDownloader, fixture, platform_entry, platforms_index, system_image_entry, system_images_index)

DEVICE_TESTS = '.github/workflows/device-tests.yml'
SYSTEM_IMAGES_FIXTURE = 'android/google_apis-sys-img2-4-2026-12-18.xml'
PLATFORMS_FIXTURE = 'android/repository2-3-2026-12-18.xml'

# Levels of Google's index on 2026-12-18. 37.1 is missing: Google has only a 16 KB image of it.
TODAY_RELEASED = {'35', '36', '36.1', '37.0', '37.2'}


def pinned_versions(newest: Optional[str], line: int = 79) -> PinnedVersions:
    entry = None if newest is None else AndroidEntry(parse_android_level(newest), line)
    return PinnedVersions(
        shared_env={}, missing_jobs=[], not_judged_jobs={}, newest_android_entry=entry,
        apple_label=AppleLabel(label='xcode-27', occurrences=[]), runner_labels={})


def android_json(levels: Iterable[str], without_platform: Iterable[str] = (), without_image: Iterable[str] = ()) -> Dict[str, Any]:
    return {'status': 'ok', 'images': sorted(set(levels) - set(without_image)),
            'platforms': sorted(set(levels) - set(without_platform))}


def plan_with(*new_levels: str, newest: str = '37.2', without_platform: Iterable[str] = (),
              without_image: Iterable[str] = ()) -> FamilyPlan:
    return plan_android_changes(
        pinned_versions(newest), android_json(TODAY_RELEASED | set(new_levels), without_platform, without_image))


def move(old: str, new: str, line: int = 79) -> SafeChange:
    return SafeChange(family='android', kind='replace-api-level', file=DEVICE_TESTS, line=line, old=old, new=new,
                      pin=ANDROID_PIN, description='Move the newest Android from API %s to %s' % (old, new),
                      source='android-system-images')


def read_index(system_images: bytes, platforms: bytes) -> Dict[str, Any]:
    return read_android_index(FakeDownloader({SYSTEM_IMAGES_URL: system_images, PLATFORMS_URL: platforms}))


class ParsingTests(unittest.TestCase):
    def test_the_captured_index_gives_the_released_google_apis_levels(self) -> None:
        # Act
        levels = parse_system_images(fixture(SYSTEM_IMAGES_FIXTURE))

        # Assert
        self.assertEqual(levels, {'28', '29', '30', '31', '32', '33', '34', '35', '36', '36.1', '37.0', '37.2'})

    def test_blank_and_missing_codenames_are_released_and_any_other_codename_is_a_preview(self) -> None:
        # Arrange
        index = system_images_index(
            system_image_entry('system-images;android-38.0;google_apis;x86_64', '38.0', codename=''),
            system_image_entry('system-images;android-38.1;google_apis;x86_64', '38.1', codename='  '),
            system_image_entry('system-images;android-38.2;google_apis;x86_64', '38.2'),
            system_image_entry('system-images;android-38.3;google_apis;x86_64', '38.3', codename='CANARY'))

        # Act
        levels = parse_system_images(index)

        # Assert
        self.assertEqual({level for level in levels if level.startswith('38')}, {'38.0', '38.1', '38.2'})

    def test_paths_that_name_more_than_a_level_other_architectures_and_obsolete_images_are_left_out(self) -> None:
        for path, obsolete in (('system-images;android-38.0-beta1;google_apis;x86_64', False),
                               ('system-images;android-38-ext19;google_apis;x86_64', False),
                               ('system-images;android-CANARY;google_apis;x86_64', False),
                               ('system-images;android-38.0;google_apis;arm64-v8a', False),
                               ('system-images;android-38.0;google_apis_playstore;x86_64', False),
                               ('system-images;android-38.0;google_apis;x86_64', True)):
            with self.subTest(path, obsolete=obsolete):
                # Act
                levels = parse_system_images(system_images_index(system_image_entry(path, '38.0', obsolete=obsolete)))

                # Assert
                self.assertEqual(levels, parse_system_images(fixture(SYSTEM_IMAGES_FIXTURE)))

    def test_the_level_comes_from_the_path_not_the_api_level_element(self) -> None:
        # Arrange
        index = system_images_index(system_image_entry('system-images;android-38;google_apis;x86_64', '99.9'))

        # Act
        levels = parse_system_images(index)

        # Assert
        self.assertIn('38', levels)
        self.assertNotIn('99.9', levels)

    def test_a_wrong_root_is_a_format_error(self) -> None:
        with self.assertRaisesRegex(AndroidIndexFormatError, 'starts with'):
            parse_system_images(fixture(PLATFORMS_FIXTURE))
        with self.assertRaisesRegex(AndroidIndexFormatError, 'starts with'):
            parse_platforms(fixture(SYSTEM_IMAGES_FIXTURE))

    def test_an_index_without_packages_is_a_format_error(self) -> None:
        with self.assertRaisesRegex(AndroidIndexFormatError, 'no remotePackage'):
            parse_system_images(b'<sdk-sys-img></sdk-sys-img>')

    def test_bad_xml_is_a_format_error(self) -> None:
        with self.assertRaisesRegex(AndroidIndexFormatError, 'not valid XML'):
            parse_system_images(b'<sdk-sys-img>')

    def test_platforms_accept_an_empty_codename_and_reject_previews_and_obsolete_packages(self) -> None:
        # Arrange
        xml = (b'<sdk-repository>'
               b'<remotePackage path="platforms;android-37.0"><type-details><codename></codename></type-details></remotePackage>'
               b'<remotePackage path="platforms;android-38.0"><type-details><codename>Baklava</codename></type-details></remotePackage>'
               b'<remotePackage obsolete="true" path="platforms;android-36"><type-details/></remotePackage>'
               b'<remotePackage path="platforms;android-36-ext19"><type-details/></remotePackage>'
               b'</sdk-repository>')

        # Act & Assert
        self.assertEqual(parse_platforms(xml), {'37.0'})

    def test_read_android_index_gives_the_json_the_planner_reads(self) -> None:
        # Arrange
        downloader = FakeDownloader({SYSTEM_IMAGES_URL: fixture(SYSTEM_IMAGES_FIXTURE), PLATFORMS_URL: fixture(PLATFORMS_FIXTURE)})

        # Act
        data = read_android_index(downloader)

        # Assert
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['images'], sorted(parse_system_images(fixture(SYSTEM_IMAGES_FIXTURE))))
        self.assertEqual(data['platforms'], sorted(parse_platforms(fixture(PLATFORMS_FIXTURE))))
        self.assertLessEqual(set(data['images']), set(data['platforms']))
        self.assertEqual(downloader.urls_requested(), [SYSTEM_IMAGES_URL, PLATFORMS_URL])
        json.dumps(data)


class PlanTests(unittest.TestCase):
    def test_nothing_newer_changes_nothing_and_reports_nothing(self) -> None:
        plan = plan_with()
        self.assertEqual((plan.safe_changes, plan.things_to_check, plan.source_problems, plan.notes), ([], [], [], []))

    def test_a_new_minor_moves_the_newest_entry(self) -> None:
        # Act
        plan = plan_with('37.3')

        # Assert
        self.assertEqual(plan.safe_changes, [move('37.2', '37.3')])
        self.assertEqual((plan.things_to_check, plan.source_problems, plan.notes), ([], [], []))

    def test_a_new_major_moves_the_newest_entry(self) -> None:
        self.assertEqual(plan_with('38.0').safe_changes, [move('37.2', '38.0')])

    def test_the_newest_of_several_new_levels_is_taken(self) -> None:
        self.assertEqual(plan_with('37.3', '39', '38.0').safe_changes, [move('37.2', '39')])

    def test_a_level_without_its_platforms_package_waits_and_says_so(self) -> None:
        # Act
        plan = plan_with('38.0', without_platform=['38.0'])

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.notes, ['Android 38.0 waits for its platforms package.'])
        self.assertEqual(plan.source_problems, [])

    def test_the_newest_level_that_can_boot_is_taken_while_a_newer_one_waits(self) -> None:
        # Act
        plan = plan_with('37.3', '38.0', without_platform=['38.0'])

        # Assert
        self.assertEqual(plan.safe_changes, [move('37.2', '37.3')])
        self.assertEqual(plan.notes, ['Android 38.0 waits for its platforms package.'])

    def test_a_level_without_its_image_waits_and_says_so(self) -> None:
        # Act
        plan = plan_with('37.3', '38.0', without_image=['38.0'])

        # Assert
        self.assertEqual(plan.safe_changes, [move('37.2', '37.3')])
        self.assertEqual(plan.notes, ['Android 38.0 waits for its `google_apis` image for x86_64.'])
        self.assertEqual(plan.source_problems, [])

    def test_a_level_below_the_newest_entry_is_never_mentioned(self) -> None:
        for missing in ({'without_platform': ['37.1']}, {'without_image': ['37.1']}):
            with self.subTest(missing):
                plan = plan_with('37.1', **missing)
                self.assertEqual((plan.safe_changes, plan.notes), ([], []))

    def test_a_missing_platforms_package_of_the_level_in_use_is_not_mentioned(self) -> None:
        plan = plan_with(without_platform=['37.2'])
        self.assertEqual((plan.safe_changes, plan.notes, plan.source_problems), ([], [], []))

    def test_a_platform_package_with_another_spelling_of_the_level_is_not_its_package(self) -> None:
        # Arrange
        data = {'status': 'ok', 'images': ['37.2', '38'], 'platforms': ['37.2', '38.0']}

        # Act
        plan = plan_android_changes(pinned_versions('37.2'), data)

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(len(plan.notes), 1)

    def test_one_level_spelled_two_ways_gives_the_dotted_text_whatever_the_order(self) -> None:
        for levels in (['37.2', '38', '38.0'], ['38.0', '38', '37.2']):
            with self.subTest(levels):
                # Arrange
                data = {'status': 'ok', 'images': levels, 'platforms': levels}

                # Act
                plan = plan_android_changes(pinned_versions('37.2'), data)

                # Assert
                self.assertEqual([change.new for change in plan.safe_changes], ['38.0'])

    def test_an_entry_written_without_a_minor_is_not_moved_to_the_same_level(self) -> None:
        self.assertEqual(plan_with('38.0', newest='38').safe_changes, [])

    def test_a_truncated_index_is_a_source_problem_and_changes_nothing(self) -> None:
        # Act
        plan = plan_with(newest='38.0')

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual([problem.key for problem in plan.source_problems], ['source:android-system-images'])
        self.assertIn('truncated or frozen', plan.source_problems[0].message)
        self.assertIn('37.2', plan.source_problems[0].message)

    def test_an_index_without_released_images_is_a_source_problem(self) -> None:
        plan = plan_android_changes(pinned_versions('37.2'), android_json([]))
        self.assertIn('no released', plan.source_problems[0].message)

    def test_an_index_that_could_not_be_read_is_a_source_problem_with_its_message(self) -> None:
        plan = plan_android_changes(pinned_versions('37.2'), {'status': 'error', 'error': 'HTTP 503'})
        self.assertEqual(plan.source_problems[0].message, 'HTTP 503')

    def test_without_an_android_entry_nothing_is_planned_and_a_broken_index_is_no_problem(self) -> None:
        plan = plan_android_changes(pinned_versions(None), {'status': 'error', 'error': 'HTTP 503'})
        self.assertEqual((plan.safe_changes, plan.source_problems), ([], []))


class FromTheIndexToTheChangeTests(unittest.TestCase):
    """The layer's emulator step boots google_apis only, and the bot moves only the entry with the newest level."""

    def plan_of(self, system_images: bytes, platforms: bytes) -> FamilyPlan:
        texts = [fixture('repo/' + name).decode('utf-8') for name in ('device-tests.yml', 'shared.env')]
        return plan_android_changes(read_pinned_versions_from_texts(*texts), read_index(system_images, platforms))

    def test_the_older_entries_of_a_repo_are_left_alone(self) -> None:
        # Arrange
        system_images = system_images_index(system_image_entry('system-images;android-37.3;google_apis;x86_64', '37.3'))

        # Act
        plan = self.plan_of(system_images, platforms_index(platform_entry('37.3')))

        # Assert
        self.assertEqual(plan.safe_changes, [move('37.2', '37.3')])

    def test_a_preview_is_not_taken(self) -> None:
        for path, codename in (('system-images;android-38.0;google_apis;x86_64', 'Baklava'),
                               ('system-images;android-38.0-beta1;google_apis;x86_64', None)):
            with self.subTest(path):
                # Act
                plan = self.plan_of(system_images_index(system_image_entry(path, '38.0', codename=codename)),
                                    platforms_index(platform_entry('38.0')))

                # Assert
                self.assertEqual((plan.safe_changes, plan.source_problems), ([], []))

    def test_a_level_that_has_only_a_16_kb_image_waits(self) -> None:
        # Arrange
        system_images = system_images_index(
            system_image_entry('system-images;android-38.0;google_apis_ps16k;x86_64', '38.0'))

        # Act
        plan = self.plan_of(system_images, platforms_index(platform_entry('38.0')))

        # Assert
        self.assertEqual((plan.safe_changes, plan.source_problems), ([], []))
        self.assertEqual(plan.notes, ['Android 38.0 waits for its `google_apis` image for x86_64.'])

    def test_a_level_without_a_platform_package_waits(self) -> None:
        # Arrange
        system_images = system_images_index(system_image_entry('system-images;android-38.0;google_apis;x86_64', '38.0'))

        # Act
        plan = self.plan_of(system_images, platforms_index())

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.notes, ['Android 38.0 waits for its platforms package.'])


class SourceStaysAsciiTests(unittest.TestCase):
    def test_module_has_no_locale_dependence(self) -> None:
        with open(android_levels.__file__, encoding='utf-8') as file:
            source = file.read()
        self.assertTrue(source.isascii())
        for forbidden in ('.upper()', 'casefold', 'locale.'):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
