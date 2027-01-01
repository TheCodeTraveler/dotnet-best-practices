from __future__ import annotations

import json
import re
import unittest

from newest_xcode_and_os import pinned_versions as pv
from newest_xcode_and_os.data_types import PinnedVersions, RunnerLabelOccurrence
from newest_xcode_and_os.errors import PinnedVersionsFormatError
from newest_xcode_and_os.pinned_versions import APPLE_JOBS, LAYER_JOBS

from .helpers import fixture


def repo_texts():
    return (fixture('repo/device-tests.yml').decode('utf-8'), fixture('repo/shared.env').decode('utf-8'))


def read_with(device_tests=None, shared_env=None) -> PinnedVersions:
    original = repo_texts()
    return pv.read_pinned_versions_from_texts(device_tests or original[0], shared_env or original[1])


def replaced_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, '%r appears %d times' % (old, text.count(old))
    return text.replace(old, new)


def with_job_renamed(text: str, job_id: str) -> str:
    """The job is gone from the workflow and from the needs of device_tests."""
    return replaced_once(replaced_once(text, '    %s:\n' % job_id, '    other_%s:\n' % job_id), ' %s' % job_id, ' other_%s' % job_id)


def without_need(text: str, job_id: str) -> str:
    needs = next(line for line in text.split('\n') if line.startswith('        needs: [ device_tests_'))
    return replaced_once(text, needs, re.sub(r' %s,?' % job_id, '', needs).replace(', ]', ' ]'))


def with_line_in_job(text: str, job_id: str, line: str) -> str:
    return replaced_once(text, '    %s:\n' % job_id, '    %s:\n        %s\n' % (job_id, line))


def movable_jobs(pinned: PinnedVersions):
    return sorted(occurrence.job_id for occurrence in pinned.ubuntu_and_windows_label_occurrences if occurrence.is_movable)


class ReadFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pinned = read_with()

    def test_the_newest_android_entry_is_the_one_with_the_highest_level(self) -> None:
        entry = self.pinned.newest_android_entry
        self.assertEqual((entry.level.text, entry.line), ('37.2', 79))

    def test_the_apple_label_is_on_both_apple_jobs(self) -> None:
        self.assertEqual(self.pinned.apple_label.label, 'xcode-27')
        self.assertEqual(self.pinned.apple_label.occurrences, [
            ('.github/workflows/device-tests.yml', 205, 'device_tests_ios'),
            ('.github/workflows/device-tests.yml', 278, 'device_tests_maccatalyst')])

    def test_runner_label_families(self) -> None:
        self.assertEqual(self.pinned.runner_labels, {
            'ubuntu': ['ubuntu-24.04'], 'windows': ['windows-2025'], 'macos': [], 'xcode': ['xcode-27']})

    def test_shared_env_values_and_lines(self) -> None:
        env = self.pinned.shared_env
        self.assertEqual({key: (value.value, value.line) for key, value in env.items()},
                         {'DeviceTests_WorkloadSet_Version': ('11.0.101.1', 6), 'DeviceTests_Xcode_Version': ('27.2', 7)})

    def test_no_job_is_missing_and_ci_judges_every_job(self) -> None:
        self.assertEqual((self.pinned.missing_jobs, self.pinned.not_judged_jobs), ([], {}))

    def test_survives_a_json_round_trip(self) -> None:
        again = PinnedVersions.from_json(self.pinned.to_json())
        self.assertEqual(again.to_json(), self.pinned.to_json())

    def test_carriage_returns_in_shared_env_are_tolerated(self) -> None:
        pinned = read_with(shared_env=repo_texts()[1].replace('\n', '\r\n'))
        self.assertEqual(pinned.shared_env['DeviceTests_Xcode_Version'].value, '27.2')


class JobsThatTheBotLeavesAloneTests(unittest.TestCase):
    def test_without_the_android_job_there_is_no_android_entry_also_after_a_json_round_trip(self) -> None:
        # Act
        pinned = read_with(device_tests=with_job_renamed(repo_texts()[0], 'device_tests_android_runtime'))

        # Assert
        self.assertEqual(pinned.missing_jobs, ['device_tests_android_runtime'])
        self.assertIsNone(pinned.newest_android_entry)
        self.assertEqual(PinnedVersions.from_json(json.loads(json.dumps(pinned.to_json()))), pinned)
        self.assertIsNotNone(pinned.apple_label)

    def test_an_android_job_that_device_tests_does_not_need_is_left_alone(self) -> None:
        # Act
        pinned = read_with(device_tests=without_need(repo_texts()[0], 'device_tests_android_runtime'))

        # Assert
        self.assertEqual(pinned.not_judged_jobs, {'device_tests_android_runtime': "`device_tests` doesn't need it"})
        self.assertIsNone(pinned.newest_android_entry)
        self.assertNotIn('device_tests_android_runtime',
                         [occurrence.job_id for occurrence in pinned.ubuntu_and_windows_label_occurrences if occurrence.is_movable])

    def test_one_missing_apple_job_leaves_the_label_of_the_other(self) -> None:
        # Act
        pinned = read_with(device_tests=with_job_renamed(repo_texts()[0], 'device_tests_ios'))

        # Assert
        self.assertEqual(pinned.missing_jobs, ['device_tests_ios'])
        self.assertEqual([occurrence.job_id for occurrence in pinned.apple_label.occurrences], ['device_tests_maccatalyst'])

    def test_without_both_apple_jobs_there_is_no_apple_label(self) -> None:
        # Arrange
        text = with_job_renamed(with_job_renamed(repo_texts()[0], 'device_tests_ios'), 'device_tests_maccatalyst')

        # Act
        pinned = read_with(device_tests=text)

        # Assert
        self.assertEqual(pinned.missing_jobs, ['device_tests_ios', 'device_tests_maccatalyst'])
        self.assertIsNone(pinned.apple_label)

    def test_one_apple_job_that_device_tests_does_not_need_holds_the_label_of_both(self) -> None:
        # Act
        pinned = read_with(device_tests=without_need(repo_texts()[0], 'device_tests_maccatalyst'))

        # Assert
        self.assertEqual(list(pinned.not_judged_jobs), ['device_tests_maccatalyst'])
        self.assertIsNone(pinned.apple_label)

    def test_a_job_that_can_be_skipped_or_can_hide_its_failure_is_left_alone(self) -> None:
        for line, reason in (("if: github.event_name == 'push'", 'it has an `if`, and `device_tests` passes when a job is skipped'),
                             ('continue-on-error: true', 'its `continue-on-error` hides a failure')):
            for job_id in LAYER_JOBS:
                with self.subTest((line, job_id)):
                    # Arrange
                    text = with_line_in_job(repo_texts()[0], job_id, line)

                    # Act
                    pinned = read_with(device_tests=text)

                    # Assert
                    self.assertEqual(pinned.not_judged_jobs, {job_id: reason})
                    self.assertEqual(pinned.newest_android_entry is None, job_id == 'device_tests_android_runtime')
                    self.assertEqual(pinned.apple_label is None, job_id in APPLE_JOBS)
                    self.assertNotIn(job_id, movable_jobs(pinned))

    def test_an_if_or_a_continue_on_error_of_a_step_does_not_matter(self) -> None:
        # Arrange
        text = replaced_once(repo_texts()[0], '            -   name: Enable KVM\n',
                             '            -   name: Enable KVM\n                if: always()\n                continue-on-error: true\n')

        # Act
        pinned = read_with(device_tests=text)

        # Assert
        self.assertEqual(pinned.not_judged_jobs, {})

    def test_a_job_after_one_whose_failure_device_tests_can_miss_is_left_alone(self) -> None:
        # Arrange
        text = with_line_in_job(repo_texts()[0], 'device_tests_android_runtime', 'needs: device_tests_windows')
        text = with_line_in_job(text, 'device_tests_windows', 'needs: [device_tests_android_build] # the app')

        # Act
        judged = read_with(device_tests=text)
        not_judged = read_with(device_tests=without_need(text, 'device_tests_android_build'))

        # Assert
        self.assertEqual(judged.not_judged_jobs, {})
        self.assertEqual(not_judged.not_judged_jobs, {
            'device_tests_windows': 'it needs the job `device_tests_android_build`, and `device_tests` can miss a failure of that one',
            'device_tests_android_runtime': 'it needs the job `device_tests_windows`, and `device_tests` can miss a failure of that one'})

    def test_a_job_whose_needs_cannot_be_read_is_left_alone(self) -> None:
        for needs in ('needs:\n            - device_tests_android_build', 'needs: [ device_tests_android_build,', "needs: 'device_tests_android_build'"):
            with self.subTest(needs):
                # Act
                pinned = read_with(device_tests=with_line_in_job(repo_texts()[0], 'device_tests_windows', needs))

                # Assert
                self.assertEqual(pinned.not_judged_jobs, {'device_tests_windows': "its `needs` isn't a list on one line"})

    def test_a_job_of_the_repos_own_that_can_be_skipped_is_not_movable(self) -> None:
        # Act
        pinned = read_with(device_tests=with_line_in_job(repo_texts()[0], 'device_tests_android_build', 'if: github.ref_name'))

        # Assert
        self.assertEqual(movable_jobs(pinned), ['device_tests_android_runtime', 'device_tests_windows'])

    def test_without_the_windows_job_the_other_parts_stay(self) -> None:
        # Act
        pinned = read_with(device_tests=with_job_renamed(repo_texts()[0], 'device_tests_windows'))

        # Assert
        self.assertEqual(pinned.missing_jobs, ['device_tests_windows'])
        self.assertIsNotNone(pinned.newest_android_entry)
        self.assertIsNotNone(pinned.apple_label)

    def test_a_job_of_the_layer_written_another_way_is_not_taken_for_a_missing_one(self) -> None:
        for header in ('    device_tests_ios: # the simulator\n', "    'device_tests_ios':\n", '    device_tests_ios: &ios\n'):
            with self.subTest(header):
                # Arrange
                text = replaced_once(repo_texts()[0], '    device_tests_ios:\n', header)

                # Act & Assert
                with self.assertRaisesRegex(PinnedVersionsFormatError, 'header of job device_tests_ios'):
                    read_with(device_tests=text)

    def test_a_runs_on_of_a_layer_job_in_another_shape_is_unreadable(self) -> None:
        for label, job_id in (('ubuntu-24.04', 'device_tests_android_runtime'), ('xcode-27', 'device_tests_ios'),
                              ('windows-2025', 'device_tests_windows')):
            for value in ("'%s'" % label, '"%s"' % label, '%s # why' % label, '[ %s ]' % label, '${{ matrix.os }}'):
                with self.subTest((job_id, value)):
                    # Arrange
                    text = repo_texts()[0]
                    start = text.index('    %s:\n' % job_id)
                    end = text.index('        runs-on: %s\n' % label, start)
                    text = text[:end] + '        runs-on: %s\n' % value + text[end + len('        runs-on: %s\n' % label):]

                    # Act & Assert
                    with self.assertRaisesRegex(PinnedVersionsFormatError, 'plain label'):
                        read_with(device_tests=text)

    def test_the_shape_of_a_job_the_bot_leaves_alone_does_not_matter(self) -> None:
        # Arrange
        text = without_need(repo_texts()[0], 'device_tests_windows')
        text = replaced_once(text, '        runs-on: windows-2025\n', "        runs-on: 'windows-2025'\n")

        # Act
        pinned = read_with(device_tests=text)

        # Assert
        self.assertEqual(list(pinned.not_judged_jobs), ['device_tests_windows'])


class ErrorTests(unittest.TestCase):
    def assert_unreadable(self, fragment: str, **texts: str) -> None:
        with self.assertRaises(PinnedVersionsFormatError) as caught:
            read_with(**texts)
        self.assertIn(fragment, str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))

    def test_unquoted_api_level(self) -> None:
        device_tests = replaced_once(repo_texts()[0], "-   api-level: '27'\n", '-   api-level: 27\n')
        self.assert_unreadable('single quotes', device_tests=device_tests)

    def test_include_that_is_an_expression(self) -> None:
        text = repo_texts()[0]
        start = text.index('    device_tests_android_runtime:\n')
        end = text.index('include:\n', start)
        device_tests = text[:end] + "include: ${{ fromJSON('[]') }}\n" + text[end + len('include:\n'):]
        self.assert_unreadable('include', device_tests=device_tests)

    def test_a_repeated_required_shared_env_key_names_both_lines(self) -> None:
        shared_env = repo_texts()[1] + 'DeviceTests_Xcode_Version=26.0\n'
        self.assert_shared_env_error(shared_env, 'DeviceTests_Xcode_Version appears twice', 'line 8', '(also on line 7)')

    def test_apple_label_that_is_not_a_label(self) -> None:
        device_tests = repo_texts()[0].replace('runs-on: xcode-27', 'runs-on: some-box')
        self.assert_unreadable('xcode-NN', device_tests=device_tests)

    def test_apple_jobs_on_two_labels(self) -> None:
        text = repo_texts()[0]
        start = text.index('    device_tests_maccatalyst:\n')
        device_tests = text[:start] + text[start:].replace('runs-on: xcode-27', 'runs-on: xcode-28', 1)
        self.assert_unreadable('one label', device_tests=device_tests)

    def test_two_runs_on_lines_in_an_apple_job(self) -> None:
        text = repo_texts()[0]
        start = text.index('    device_tests_ios:\n')
        line_start = text.index('        runs-on: xcode-27\n', start)
        duplicated = text[:line_start] + '        runs-on: xcode-28\n' + text[line_start:]
        self.assert_unreadable('expected one runs-on line, found 2', device_tests=duplicated)

    def test_the_newest_level_twice_is_unreadable_and_names_both_lines(self) -> None:
        device_tests = replaced_once(repo_texts()[0], "-   api-level: '37.0'\n", "-   api-level: '37.2'\n")
        self.assert_unreadable('line 79: API level 37.2 appears twice (also on line 75)', device_tests=device_tests)

    def test_entries_below_the_newest_are_the_repos_own(self) -> None:
        for old, new in (("-   api-level: '33'\n", "-   api-level: '34'\n"), ("-   api-level: '32'\n", "-   api-level: '36.0'\n")):
            with self.subTest(new):
                # Arrange
                device_tests = replaced_once(repo_texts()[0], old, new)

                # Act
                pinned = read_with(device_tests=device_tests)

                # Assert
                self.assertEqual(pinned.newest_android_entry.line, 79)

    def test_a_dedented_comment_does_not_hide_the_entries_below_it(self) -> None:
        # Arrange
        device_tests = replaced_once(repo_texts()[0], "                    -   api-level: '33'\n",
                                     "# A comment at the start of the line.\n                    -   api-level: '33'\n")

        # Act
        pinned = read_with(device_tests=device_tests)

        # Assert
        self.assertEqual(pinned.newest_android_entry.level.text, '37.2')

    def test_the_newest_entry_may_come_first_and_hold_the_level_after_another_key(self) -> None:
        # Arrange
        device_tests = replaced_once(repo_texts()[0], "-   api-level: '27'\n                        target: default\n",
                                     "-   target: default\n                        api-level: '38'\n")

        # Act
        entry = read_with(device_tests=device_tests).newest_android_entry

        # Assert
        self.assertEqual((entry.level.text, entry.line), ('38', 52))

    def test_keys_of_an_entry_in_any_shape_are_the_repos_own(self) -> None:
        # Arrange
        device_tests = replaced_once(repo_texts()[0], "                        profile: pixel_9_pro\n",
                                     '                        profile: "pixel 9"\n'
                                     '                        script: |\n'
                                     "                            api-level: '99'\n"
                                     '                        tags: [ a, b ]\n')

        # Act
        pinned = read_with(device_tests=device_tests)

        # Assert
        self.assertEqual(pinned.newest_android_entry.level.text, '37.2')

    def test_every_entry_needs_exactly_one_api_level(self) -> None:
        for old, new in (("-   api-level: '29'\n", '-   target: default\n'),
                         ("-   api-level: '29'\n", "-   api-level: '29'\n                        api-level: '39'\n"),
                         ("-   api-level: '29'\n", "-   { api-level: '39' }\n")):
            with self.subTest(new):
                self.assert_unreadable('one api-level', device_tests=replaced_once(repo_texts()[0], old, new))

    def test_a_second_or_an_empty_include_list_is_unreadable(self) -> None:
        for extra, fragment in (('                include:\n                    -   api-level: \'39\'\n', 'found 2'),
                                ('                other:\n', 'no entries')):
            with self.subTest(fragment):
                device_tests = replaced_once(repo_texts()[0], '                include:\n', '                include:\n' + extra)
                self.assert_unreadable(fragment, device_tests=device_tests)

    def test_a_dash_alone_on_its_line_is_unreadable(self) -> None:
        device_tests = replaced_once(repo_texts()[0], "-   api-level: '29'\n", "-\n                        api-level: '39'\n")
        self.assert_unreadable('must start with', device_tests=device_tests)

    def test_a_level_that_is_double_quoted_or_not_a_number_is_unreadable(self) -> None:
        for new in ('"29"', "'CinnamonBun'"):
            with self.subTest(new):
                device_tests = replaced_once(repo_texts()[0], "-   api-level: '29'\n", '-   api-level: %s\n' % new)
                self.assert_unreadable('a number in single quotes', device_tests=device_tests)

    def test_shared_env_without_a_required_key(self) -> None:
        for key in ('DeviceTests_WorkloadSet_Version', 'DeviceTests_Xcode_Version'):
            with self.subTest(key):
                shared_env = '\n'.join(line for line in repo_texts()[1].split('\n') if not line.startswith(key + '='))
                with self.assertRaises(PinnedVersionsFormatError) as caught:
                    read_with(shared_env=shared_env)
                self.assertEqual(str(caught.exception), '.github/workflows/shared.env has no ' + key)

    def test_xcode_version_that_is_not_major_minor(self) -> None:
        shared_env = replaced_once(repo_texts()[1], 'DeviceTests_Xcode_Version=27.2',
                                   'DeviceTests_Xcode_Version=27')
        self.assert_unreadable('must look like', shared_env=shared_env)

    def assert_shared_env_error(self, shared_env: str, *fragments: str) -> None:
        # Act
        with self.assertRaises(PinnedVersionsFormatError) as caught:
            read_with(shared_env=shared_env)

        # Assert
        message = str(caught.exception)
        self.assertIn('.github/workflows/shared.env line ', message)
        for fragment in fragments:
            self.assertIn(fragment, message)

    def test_workload_set_formats_that_are_accepted(self) -> None:
        for text in ['11.0.101.1', '11.0.200', '11.0.100.12', '12.0.100-preview.1.25555.1']:
            with self.subTest(text):
                # Arrange
                shared_env = replaced_once(repo_texts()[1], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                                           'DeviceTests_WorkloadSet_Version=' + text)

                # Act
                pinned = read_with(shared_env=shared_env)

                # Assert
                self.assertEqual(pinned.shared_env['DeviceTests_WorkloadSet_Version'].value, text)

    def test_workload_set_formats_that_are_refused_name_the_line_and_key(self) -> None:
        for text in ['11.0.1xx', '11.0.x', '11.0', '11.0.101.', '11.0.101-beta.1', '\u0661\u0661.0.101.1', '11.0.101.1 ']:
            with self.subTest(repr(text)):
                # Arrange
                shared_env = replaced_once(repo_texts()[1], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                                           'DeviceTests_WorkloadSet_Version=' + text)

                # Act & Assert
                self.assert_shared_env_error(shared_env, 'line 6', 'DeviceTests_WorkloadSet_Version must look like')

DEVICE_TESTS_PATH = pv.DEVICE_TESTS_FILE
TODAYS_MOVABLE_LINES = [
    RunnerLabelOccurrence(DEVICE_TESTS_PATH, 44, 'device_tests_android_runtime', 'ubuntu-24.04', True),
    RunnerLabelOccurrence(DEVICE_TESTS_PATH, 197, 'device_tests_android_build', 'ubuntu-24.04', True),
    RunnerLabelOccurrence(DEVICE_TESTS_PATH, 351, 'device_tests_windows', 'windows-2025', True)]
A_BUILD_JOB_RUNS_ON = '        name: Build the Android Device Test App\n        runs-on: ubuntu-24.04\n'


def occurrences_of(pinned: PinnedVersions):
    return pinned.ubuntu_and_windows_label_occurrences


def with_the_build_job_on(value: str) -> str:
    return replaced_once(repo_texts()[0], A_BUILD_JOB_RUNS_ON, A_BUILD_JOB_RUNS_ON.replace('ubuntu-24.04', value))


class RunnerLabelOccurrenceTests(unittest.TestCase):
    def test_the_fixture_has_exactly_three_movable_occurrences(self) -> None:
        self.assertEqual(occurrences_of(read_with()), TODAYS_MOVABLE_LINES)

    def test_a_trailing_comment_makes_a_line_unmovable_but_still_an_occurrence(self) -> None:
        self.assertEqual(occurrences_of(read_with(device_tests=with_the_build_job_on('ubuntu-24.04 # why')))[1],
                         RunnerLabelOccurrence(DEVICE_TESTS_PATH, 197, 'device_tests_android_build', 'ubuntu-24.04', False))

    def test_a_quoted_label_is_unmovable(self) -> None:
        self.assertFalse(occurrences_of(read_with(device_tests=with_the_build_job_on("'ubuntu-24.04'")))[1].is_movable)

    def test_a_job_that_device_tests_does_not_need_is_unmovable(self) -> None:
        text = without_need(repo_texts()[0], 'device_tests_android_build')
        movable = [occurrence.job_id for occurrence in occurrences_of(read_with(device_tests=text)) if occurrence.is_movable]
        self.assertEqual(movable, ['device_tests_android_runtime', 'device_tests_windows'])
        self.assertEqual(len(occurrences_of(read_with(device_tests=text))), 3)

    def test_values_that_are_not_labels_are_no_occurrences(self) -> None:
        text = with_the_build_job_on('${{ matrix.os }}\n        # runs-on: ubuntu-24.04')
        text += '\n    extra:\n        runs-on: ubuntu-latest\n'
        text += '    extra2:\n        runs-on: ubuntu-24.04-arm\n    extra3:\n        runs-on: windows-2025-vs2026\n    extra4:\n        runs-on: windows-11-arm\n'
        self.assertEqual([occurrence.label for occurrence in occurrences_of(read_with(device_tests=text))],
                         ['ubuntu-24.04', 'windows-2025'])

    def test_a_key_under_on_is_never_a_job(self) -> None:
        text = replaced_once(repo_texts()[0], '    pull_request:\n', '    pull_request:\n        runs-on: ubuntu-22.04\n')
        first = occurrences_of(read_with(device_tests=text))[0]
        self.assertEqual((first.label, first.job_id, first.is_movable), ('ubuntu-22.04', '', False))

    def test_a_top_level_key_after_the_jobs_clears_the_job_id(self) -> None:
        text = repo_texts()[0] + '\nother:\n    inner:\n        runs-on: ubuntu-22.04\n'
        last = occurrences_of(read_with(device_tests=text))[-1]
        self.assertEqual((last.label, last.job_id, last.is_movable), ('ubuntu-22.04', '', False))

    def test_a_job_header_with_a_comment_ends_the_job_above_it(self) -> None:
        text = replaced_once(repo_texts()[0], '    device_tests_windows:\n',
                             '    extra_job: # not needed by device_tests\n        runs-on: ubuntu-24.04\n    device_tests_windows:\n')
        extra = [occurrence for occurrence in occurrences_of(read_with(device_tests=text)) if occurrence.label == 'ubuntu-24.04'][-1]
        self.assertEqual((extra.job_id, extra.is_movable), ('', False))
        self.assertEqual(sorted(pv.read_movable_runs_on_lines(text)), [44, 197, 353])

    def test_a_runs_on_line_nested_deeper_than_the_job_level_is_unmovable(self) -> None:
        text = with_the_build_job_on('${{ matrix.runner }}\n        strategy:\n            runs-on: ubuntu-24.04')
        nested = occurrences_of(read_with(device_tests=text))[1]
        self.assertEqual((nested.job_id, nested.label, nested.is_movable), ('device_tests_android_build', 'ubuntu-24.04', False))

    def test_a_needs_line_nested_deeper_than_the_job_level_is_ignored(self) -> None:
        text = repo_texts()[0]
        needs = [line for line in text.split('\n') if line.startswith('        needs: [ device_tests_')][0]
        nested = text.replace(needs, needs + '\n            needs: [ nope ]')
        self.assertEqual(pv.read_jobs_that_device_tests_needs(pv.split_into_lines(nested)),
                         pv.read_jobs_that_device_tests_needs(pv.split_into_lines(text)))

    def test_a_label_before_jobs_has_no_job_id(self) -> None:
        text = 'runs-on: ubuntu-22.04\n' + repo_texts()[0]
        first = occurrences_of(read_with(device_tests=text))[0]
        self.assertEqual((first.job_id, first.is_movable), ('', False))

    def test_the_read_movable_lines_are_the_three_fixture_lines(self) -> None:
        self.assertEqual(sorted(pv.read_movable_runs_on_lines(repo_texts()[0])), [44, 197, 351])

    def test_the_json_round_trip_keeps_the_occurrences_and_an_old_file_has_none(self) -> None:
        pinned = read_with()
        self.assertEqual(PinnedVersions.from_json(pinned.to_json()).ubuntu_and_windows_label_occurrences, TODAYS_MOVABLE_LINES)
        old = pinned.to_json()
        del old['ubuntu_and_windows_label_occurrences']
        self.assertEqual(PinnedVersions.from_json(old).ubuntu_and_windows_label_occurrences, [])

    def assert_unreadable(self, fragment: str, device_tests: str) -> None:
        with self.assertRaises(PinnedVersionsFormatError) as caught:
            read_with(device_tests=device_tests)
        self.assertIn(fragment, str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))

    def test_a_workflow_with_no_device_tests_job_is_unreadable(self) -> None:
        self.assert_unreadable("no job 'device_tests'", replaced_once(repo_texts()[0], '    device_tests:\n', '    device_tests_x:\n'))

    def test_zero_or_two_needs_lines_are_unreadable(self) -> None:
        text = repo_texts()[0]
        needs = [line for line in text.split('\n') if line.startswith('        needs: [ device_tests_')][0]
        self.assert_unreadable('expected one needs', text.replace(needs, '        needs: device_tests_android_build'))
        self.assert_unreadable('found 2', text.replace(needs, needs + '\n' + needs))

    def test_a_needed_job_that_does_not_exist_is_unreadable(self) -> None:
        self.assert_unreadable("no job 'nope'", replaced_once(repo_texts()[0], 'device_tests_maccatalyst, device_tests_windows ]',
                                                              'device_tests_maccatalyst, nope, device_tests_windows ]'))

    def test_a_needs_entry_that_is_not_a_job_id_is_unreadable(self) -> None:
        self.assert_unreadable('is not a job id', replaced_once(repo_texts()[0], 'device_tests_maccatalyst, device_tests_windows ]',
                                                                'device_tests_maccatalyst, a/b, device_tests_windows ]'))

    def test_two_movable_runs_on_lines_in_one_needed_job_are_unreadable(self) -> None:
        text = with_the_build_job_on('ubuntu-24.04\n        runs-on: ubuntu-24.04')
        self.assert_unreadable('at most one runs-on line', text)


class ParseUbuntuOrWindowsLabelTests(unittest.TestCase):
    def test_labels_parse_to_a_family_and_a_number(self) -> None:
        self.assertEqual(pv.parse_ubuntu_or_windows_label('ubuntu-26.04'), ('ubuntu', (26, 4)))
        self.assertEqual(pv.parse_ubuntu_or_windows_label('windows-2025'), ('windows', (2025,)))

    def test_everything_else_is_none(self) -> None:
        for label in ('ubuntu-26.04-arm', 'ubuntu-latest', 'windows-11-arm', 'xcode-27', 'macos-15', 'ubuntu-\u0662\u0666.04',
                      'windows-\uff12\uff10\uff12\uff15', 'windows-2025-vs2026', ''):
            with self.subTest(label):
                self.assertIsNone(pv.parse_ubuntu_or_windows_label(label))

    def test_only_a_rise_within_a_family_is_newer(self) -> None:
        self.assertTrue(pv.is_a_newer_label_of_the_same_family('ubuntu-24.04', 'ubuntu-26.04'))
        self.assertTrue(pv.is_a_newer_label_of_the_same_family('windows-2025', 'windows-2028'))
        for old, new in (('ubuntu-26.04', 'ubuntu-26.4'), ('ubuntu-26.04', 'ubuntu-26.04'), ('ubuntu-26.04', 'ubuntu-24.04'),
                         ('ubuntu-24.04', 'windows-2028'), ('ubuntu-24.04', 'ubuntu-26.04-arm'), ('xcode-27', 'xcode-28'),
                         ('macos-15', 'macos-26'), ('ubuntu-24.04', 'ubuntu-latest')):
            with self.subTest((old, new)):
                self.assertFalse(pv.is_a_newer_label_of_the_same_family(old, new))


class HelperTests(unittest.TestCase):
    def test_job_block_ends_before_the_next_jobs_comments(self) -> None:
        lines = ['jobs:', '    # about a', '    a:', '        x: 1', '', '    # about b', '    b:', '        y: 2']
        self.assertEqual(pv.find_job_block(lines, 'a'), (3, 4))
        self.assertEqual(pv.find_job_block(lines, 'b'), (7, 8))

    def test_split_into_lines_matches_line_feed_numbering(self) -> None:
        self.assertEqual(pv.split_into_lines('a\r\nb\n'), ['a', 'b'])
        self.assertEqual(pv.split_into_lines('a b\nc'), ['a b', 'c'])


if __name__ == '__main__':
    unittest.main()
