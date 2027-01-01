from __future__ import annotations

import unittest
from typing import Dict, List, Optional

from newest_xcode_and_os import change_validator as validator
from newest_xcode_and_os import line_editor as editor
from newest_xcode_and_os.data_types import SafeChange
from newest_xcode_and_os.markers import PIN_FILES
from newest_xcode_and_os.runner_labels import make_runner_label_pin

from .test_pinned_versions import replaced_once, with_line_in_job, without_need
from .test_line_editor import api_level_change, change, label_changes, repo_texts, pair_change

SHARED_ENV, DEVICE_TESTS = PIN_FILES


def problems_after(changes, path: str) -> List[str]:
    texts = repo_texts()
    head = editor.apply_changes_to_texts(texts, changes)
    return validator.validate_file_change(path, texts[path], head[path])


def runner_moves():
    places = {44: ('device_tests_android_runtime', 'ubuntu-24.04', 'ubuntu-26.04'),
              197: ('device_tests_android_build', 'ubuntu-24.04', 'ubuntu-26.04'),
              351: ('device_tests_windows', 'windows-2025', 'windows-2028')}
    return [change('replace-runner-label', DEVICE_TESTS, line, old, new, pin=make_runner_label_pin(DEVICE_TESTS, job))
            for line, (job, old, new) in places.items()]


def problems_of_edited_text(path: str, edited: str) -> List[str]:
    return validator.validate_file_change(path, repo_texts()[path], edited)


class AcceptedEditsTests(unittest.TestCase):
    def test_nothing_changed(self) -> None:
        for path in PIN_FILES:
            self.assertEqual(problems_after([], path), [])

    def test_a_pair_change(self) -> None:
        # Act
        problems = problems_after([pair_change()], SHARED_ENV)

        # Assert
        self.assertEqual(problems, [])

    def test_a_move_to_the_next_sdk_band(self) -> None:
        # Act
        problems = problems_after([pair_change('11.0.200 with Xcode 27.3')], SHARED_ENV)

        # Assert
        self.assertEqual(problems, [])

    def test_a_set_that_moves_while_the_xcode_stays_or_the_xcode_goes_down(self) -> None:
        for new in ['11.0.101.2 with Xcode 27.2', '11.0.101.2 with Xcode 27.1']:
            with self.subTest(new):
                # Act
                problems = problems_after([pair_change(new)], SHARED_ENV)

                # Assert
                self.assertEqual(problems, [])

    def test_the_newest_level_rises_within_its_major_and_to_a_new_one(self) -> None:
        for new in ('37.3', '38.0', '39'):
            with self.subTest(new):
                # Act
                problems = problems_after([api_level_change('37.2', new, 79)], DEVICE_TESTS)

                # Assert
                self.assertEqual(problems, [])

    def test_a_comment_and_the_spacing_on_the_line_of_the_newest_level_stay(self) -> None:
        for line in ("-   api-level: '37.2' # Android 17\n", "-   api-level:   '37.2'\n"):
            with self.subTest(line):
                # Arrange
                texts = repo_texts()
                texts[DEVICE_TESTS] = replaced_once(texts[DEVICE_TESTS], "-   api-level: '37.2'\n", line)

                # Act
                head = editor.apply_changes_to_texts(texts, [api_level_change('37.2', '37.3', 79)])
                problems = validator.validate_changes(texts, head)

                # Assert
                self.assertEqual(problems, [])
                self.assertEqual(head[DEVICE_TESTS], replaced_once(texts[DEVICE_TESTS], "'37.2'", "'37.3'"))

    def test_every_editor_output_with_many_changes_passes_the_whole_set_check(self) -> None:
        texts = repo_texts()
        changes = runner_moves() + [pair_change(), api_level_change('37.2', '38.0', 79)]
        self.assertEqual(validator.validate_changes(texts, editor.apply_changes_to_texts(texts, changes)), [])

    def test_each_runner_label_move_alone_and_all_together(self) -> None:
        moves = runner_moves()
        for move in moves:
            with self.subTest(move.line):
                self.assertEqual(problems_after([move], DEVICE_TESTS), [])
        self.assertEqual(problems_after(moves, DEVICE_TESTS), [])

    def test_a_carriage_return_base_with_carriage_return_moves(self) -> None:
        base = repo_texts()[DEVICE_TESTS].replace('\n', '\r\n')
        head = base.replace('runs-on: ubuntu-24.04\r\n', 'runs-on: ubuntu-26.04\r\n')
        self.assertEqual(validator.validate_file_change(DEVICE_TESTS, base, head), [])

    def test_carriage_returns_throughout_are_allowed_when_the_base_has_them(self) -> None:
        base = repo_texts()[SHARED_ENV].replace('\n', '\r\n')
        head = base.replace('DeviceTests_Xcode_Version=27.2', 'DeviceTests_Xcode_Version=27.3')
        self.assertEqual(validator.validate_file_change(SHARED_ENV, base, head), [])


class WithoutAnAndroidJobTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = replaced_once(repo_texts()[DEVICE_TESTS], '    device_tests_android_runtime:\n', '    other_android:\n')
        self.base = replaced_once(self.base, ' device_tests_android_runtime,', ' other_android,')

    def test_a_windows_label_move_is_still_accepted(self) -> None:
        # Act
        problems = validator.validate_file_change(DEVICE_TESTS, self.base, self.base.replace('windows-2025', 'windows-2028'))

        # Assert
        self.assertEqual(problems, [])

    def test_the_android_levels_of_a_job_that_the_bot_leaves_alone_cannot_change(self) -> None:
        # Arrange
        head = replaced_once(self.base, "-   api-level: '37.2'\n", "-   api-level: '37.3'\n")

        # Act
        problems = validator.validate_file_change(DEVICE_TESTS, self.base, head)

        # Assert
        self.assertTrue(any('api-level line' in problem for problem in problems), problems)


class WithoutAnAppleJobThatCiJudgesTests(unittest.TestCase):
    def test_a_workload_set_with_its_xcode_cannot_change(self) -> None:
        text = repo_texts()[DEVICE_TESTS]
        for device_tests, reason in ((without_need(text, 'device_tests_maccatalyst'), 'judge the Apple jobs'),
                                     (with_line_in_job(text, 'device_tests_ios', 'if: github.ref_name'), 'judge the Apple jobs'),
                                     ('', "can't be read")):
            with self.subTest(reason):
                # Arrange
                base = {SHARED_ENV: repo_texts()[SHARED_ENV], DEVICE_TESTS: device_tests}
                head = editor.apply_changes_to_texts(base, [pair_change()])

                # Act
                problems = validator.validate_changes(base, head)

                # Assert
                self.assertIn('shared.env', problems[-1])
                self.assertIn(reason, problems[-1])


class AppleLabelMoveTests(unittest.TestCase):
    PAIR_FOR_XCODE_28 = '11.0.102 with Xcode 28.0'

    def problems_of_a_move(self, changes: List[SafeChange], base: Optional[Dict[str, str]] = None) -> List[str]:
        base = base or repo_texts()
        return validator.validate_changes(base, editor.apply_changes_to_texts(base, changes))

    def texts_on_label(self, label: str) -> Dict[str, str]:
        texts = repo_texts()
        texts[DEVICE_TESTS] = texts[DEVICE_TESTS].replace('runs-on: xcode-27', 'runs-on: ' + label)
        return texts

    def test_both_labels_with_the_pair_of_the_new_xcode(self) -> None:
        # Act
        problems = self.problems_of_a_move([pair_change(self.PAIR_FOR_XCODE_28)] + label_changes('xcode-28'))

        # Assert
        self.assertEqual(problems, [])

    def test_a_macos_label_moves_to_the_xcode_label_with_the_pair(self) -> None:
        # Arrange
        moves = [change('replace-runner-label', DEVICE_TESTS, line, 'macos-26', 'xcode-27') for line in (205, 278)]

        # Act
        problems = self.problems_of_a_move([pair_change()] + moves, self.texts_on_label('macos-26'))

        # Assert
        self.assertEqual(problems, [])

    def test_the_labels_without_the_pair(self) -> None:
        # Act
        problems = self.problems_of_a_move(label_changes('xcode-28'))

        # Assert
        self.assertEqual(problems, ['.github/workflows/device-tests.yml line 1: the Apple jobs may move to xcode-28 only '
                                    'together with the workload set and Xcode'])

    def test_the_labels_with_a_pair_of_another_xcode_major(self) -> None:
        for pair, xcode in (('11.0.101.2 with Xcode 27.3', '27.3'), ('11.0.102 with Xcode 29.0', '29.0')):
            with self.subTest(xcode):
                # Act
                problems = self.problems_of_a_move([pair_change(pair)] + label_changes('xcode-28'))

                # Assert
                self.assertEqual(len(problems), 1, problems)
                self.assertIn('the Apple jobs may not move to xcode-28 with Xcode ' + xcode, problems[0])

    def test_one_apple_job_without_the_other(self) -> None:
        for move in label_changes('xcode-28'):
            with self.subTest(move.line):
                # Act
                problems = self.problems_of_a_move([pair_change(self.PAIR_FOR_XCODE_28), move])

                # Assert
                self.assertEqual(len(problems), 1, problems)
                self.assertIn('all use one label', problems[0])

    def test_a_label_that_is_not_a_newer_xcode_label(self) -> None:
        for label in ('xcode-26', 'xcode-027', 'macos-28', 'xcode-28-arm64', 'ubuntu-26.04', 'xcode-latest'):
            with self.subTest(label):
                # Act
                problems = self.problems_of_a_move([pair_change(self.PAIR_FOR_XCODE_28)] + label_changes(label))

                # Assert
                self.assertTrue(any('an Apple label may only move to a newer xcode-NN label' in problem
                                    for problem in problems), problems)

    def test_anything_else_on_an_apple_runs_on_line(self) -> None:
        for line in ("        runs-on: 'xcode-28'", '        runs-on: xcode-28 # new', '          runs-on: xcode-28'):
            with self.subTest(line):
                # Arrange
                lines = repo_texts()[DEVICE_TESTS].split('\n')
                lines[204] = line

                # Act
                problems = problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines))

                # Assert
                self.assertTrue(any('may change only its label' in problem for problem in problems), problems)

    def test_the_labels_of_jobs_that_ci_does_not_judge(self) -> None:
        # Arrange
        base = repo_texts()
        base[DEVICE_TESTS] = without_need(base[DEVICE_TESTS], 'device_tests_maccatalyst')

        # Act
        problems = self.problems_of_a_move(label_changes('xcode-28'), base)

        # Assert
        self.assertTrue(any('line 205: only the api-level line' in problem for problem in problems), problems)


class RejectedEditsTests(unittest.TestCase):
    def assert_rejected(self, problems: List[str], fragment: str = '') -> None:
        self.assertTrue(problems, 'the edit was accepted')
        self.assertTrue(any(fragment in problem for problem in problems), problems)

    def edit_device_tests(self, old: str, new: str) -> List[str]:
        return problems_of_edited_text(DEVICE_TESTS, replaced_once(repo_texts()[DEVICE_TESTS], old, new))

    def test_a_changed_comment(self) -> None:
        self.assert_rejected(self.edit_line(50, '                    # Another comment.'), 'api-level line')

    def test_a_level_in_another_job(self) -> None:
        self.assert_rejected(self.edit_device_tests("api-level: ${{ matrix.api-level }}", "api-level: '38'"), 'api-level line')

    def test_another_shared_env_key(self) -> None:
        # Arrange
        base = repo_texts()[SHARED_ENV] + 'DeviceTests_Channel=11.0\n'

        # Act
        problems = validator.validate_file_change(SHARED_ENV, base, base.replace('Channel=11.0', 'Channel=12.0'))

        # Assert
        self.assert_rejected(problems, 'only a workload set or Xcode value may change in shared.env (a workload set is like 11.0.100 or 11.0.101.1; an Xcode is X.Y)')
        self.assertFalse(any('preview' in problem for problem in problems), problems)

    def test_an_unquoted_or_double_quoted_newest_level(self) -> None:
        for new in ('37.3', '"37.3"'):
            with self.subTest(new):
                self.assert_rejected(self.edit_device_tests("-   api-level: '37.2'\n", '-   api-level: %s\n' % new), 'single quotes')

    def test_another_indent_or_comment_on_the_line_of_the_newest_level(self) -> None:
        for line in ("                        -   api-level: '37.3'", "                    -   api-level: '37.3' # why"):
            with self.subTest(line):
                self.assert_rejected(self.edit_line(79, line), 'may change only its level')

    def test_a_changed_emulator_features_value(self) -> None:
        lines = repo_texts()[DEVICE_TESTS].split('\n')
        number = next(index for index, line in enumerate(lines[50:], start=50) if 'emulator-features:' in line)
        lines[number] = lines[number].replace('-HardwareDecoder', '-GLDMA').replace('-GLDMA,-YUVCache', '-GLDMA')
        lines[number] += ',-Extra'
        self.assert_rejected(problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines)), 'api-level line')

    def test_an_added_line(self) -> None:
        for number, line in ((81, "                    -   api-level: '38.0'"), (81, '                        ram-size: 2048M'),
                             (40, '    # A comment.')):
            with self.subTest(line):
                # Arrange
                lines = repo_texts()[DEVICE_TESTS].split('\n')
                lines.insert(number, line)

                # Act
                problems = problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines))

                # Assert
                self.assert_rejected(problems, 'a line was added')

    def test_a_deleted_line(self) -> None:
        # An older entry, the newest entry, a key of an entry and a comment.
        for number in (68, 79, 80, 78):
            with self.subTest(number):
                # Arrange
                lines = repo_texts()[DEVICE_TESTS].split('\n')
                del lines[number - 1]

                # Act
                problems = problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines))

                # Assert
                self.assert_rejected(problems, 'a line was deleted')

    def test_an_added_or_deleted_line_of_shared_env(self) -> None:
        texts = repo_texts()
        for edited, word in ((texts[SHARED_ENV] + 'DeviceTests_Channel=11.0\n', 'added'),
                             (texts[SHARED_ENV].split('\n', 1)[1], 'deleted')):
            with self.subTest(word):
                self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited), 'a line was ' + word)

    def test_a_workload_set_that_does_not_rise(self) -> None:
        for edited_value in ['11.0.101', '11.0.100']:
            with self.subTest(edited_value):
                # Arrange
                edited = replaced_once(repo_texts()[SHARED_ENV], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                                       'DeviceTests_WorkloadSet_Version=' + edited_value)

                # Act
                problems = problems_of_edited_text(SHARED_ENV, edited)

                # Assert
                self.assert_rejected(problems, 'may only rise')

    def test_a_workload_set_of_another_dotnet_major_or_minor(self) -> None:
        for edited_value in ['12.0.100', '11.1.200']:
            with self.subTest(edited_value):
                # Arrange
                edited = replaced_once(repo_texts()[SHARED_ENV], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                                       'DeviceTests_WorkloadSet_Version=' + edited_value)

                # Act
                problems = problems_of_edited_text(SHARED_ENV, edited)

                # Assert
                self.assert_rejected(problems, 'major.minor')

    def test_a_change_to_or_from_a_preview_workload_set(self) -> None:
        # Arrange
        base = replaced_once(repo_texts()[SHARED_ENV], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                             'DeviceTests_WorkloadSet_Version=11.0.101-preview.1.25555.1')
        ga = repo_texts()[SHARED_ENV]
        for name, before, after in [('to a preview', ga, base), ('from a preview', base, ga)]:
            with self.subTest(name):
                # Act
                problems = validator.validate_file_change(SHARED_ENV, before, after)

                # Assert
                self.assert_rejected(problems, 'a preview workload set is never changed')

    def test_a_workload_set_value_with_a_non_ascii_digit(self) -> None:
        # Arrange
        edited = replaced_once(repo_texts()[SHARED_ENV], 'DeviceTests_WorkloadSet_Version=11.0.101.1',
                               'DeviceTests_WorkloadSet_Version=11.0.101.\u0662')

        # Act
        problems = problems_of_edited_text(SHARED_ENV, edited)

        # Assert
        self.assert_rejected(problems, 'only a workload set or Xcode value')

    def test_an_xcode_value_that_is_not_major_minor(self) -> None:
        edited = replaced_once(repo_texts()[SHARED_ENV], 'DeviceTests_Xcode_Version=27.2',
                               'DeviceTests_Xcode_Version=27')
        self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited), 'Xcode')

    def test_a_file_outside_the_list(self) -> None:
        self.assert_rejected(validator.validate_file_change('.github/workflows/other.yml', 'a\n', 'b\n'), 'not one of the files')

    def edit_line(self, number: int, new_text: str, path: str = DEVICE_TESTS) -> List[str]:
        lines = repo_texts()[path].split('\n')
        lines[number - 1] = new_text
        return problems_of_edited_text(path, '\n'.join(lines))

    def test_a_runner_label_move_to_another_family(self) -> None:
        self.assert_rejected(self.edit_line(44, '        runs-on: windows-2028'), 'another family')

    def test_an_equal_and_a_lower_runner_label(self) -> None:
        for label in ('ubuntu-22.04', 'ubuntu-24.4'):
            with self.subTest(label):
                self.assert_rejected(self.edit_line(44, '        runs-on: ' + label), 'only move to a newer one')

    def test_runner_labels_that_are_not_versions(self) -> None:
        for label in ('ubuntu-latest', 'ubuntu-26.04-arm', 'xcode-27', '${{ matrix.os }}', 'ubuntu-\u0662\u0666.04'):
            with self.subTest(label):
                self.assert_rejected(self.edit_line(44, '        runs-on: ' + label))
        self.assert_rejected(self.edit_line(351, '        runs-on: windows-2025-vs2026'))

    def test_an_added_quote_comment_or_indent_on_a_runner_label(self) -> None:
        for text in ("        runs-on: 'ubuntu-26.04'", '        runs-on: ubuntu-26.04 # new', '          runs-on: ubuntu-26.04',
                     '        runs-on:  ubuntu-26.04', '        runs-on: ubuntu-26.04 '):
            with self.subTest(text):
                self.assert_rejected(self.edit_line(44, text), 'may change only its label')

    def test_a_label_of_a_job_whose_header_has_a_comment_cannot_move(self) -> None:
        base = replaced_once(repo_texts()[DEVICE_TESTS], '    device_tests_windows:\n',
                             '    extra_job: # not needed by device_tests\n        runs-on: ubuntu-24.04\n    device_tests_windows:\n')
        lines = base.split('\n')
        number = lines.index('    extra_job: # not needed by device_tests') + 2
        lines[number - 1] = '        runs-on: ubuntu-26.04'
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, '\n'.join(lines)), 'api-level line')

    def test_the_device_tests_aggregators_own_runs_on_cannot_move(self) -> None:
        self.assert_rejected(self.edit_line(419, '        runs-on: ubuntu-26.04'), 'api-level line')

    def test_a_comment_that_holds_a_label_cannot_move(self) -> None:
        lines = repo_texts()[DEVICE_TESTS].split('\n')
        lines.insert(43, '        # runs-on: ubuntu-24.04')
        base = '\n'.join(lines)
        lines[43] = '        # runs-on: ubuntu-26.04'
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, '\n'.join(lines)), 'api-level line')

    def test_a_job_taken_out_of_needs_in_the_base_cannot_move(self) -> None:
        base = replaced_once(repo_texts()[DEVICE_TESTS], 'device_tests_android_build, ', '')
        lines = base.split('\n')
        lines[196] = '        runs-on: ubuntu-26.04'
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, '\n'.join(lines)), 'api-level line')

    def test_a_head_that_adds_a_job_to_needs_and_moves_it_gains_nothing(self) -> None:
        base = replaced_once(repo_texts()[DEVICE_TESTS], 'device_tests_android_build, ', '')
        head = replaced_once(base, '[ device_tests_android_runtime', '[ device_tests_android_build, device_tests_android_runtime')
        lines = head.split('\n')
        lines[196] = '        runs-on: ubuntu-26.04'
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, '\n'.join(lines)))

    def test_a_needs_edit_alone_is_rejected(self) -> None:
        self.assert_rejected(self.edit_device_tests('device_tests_android_build, ', ''))

    def test_a_base_with_no_needs_line_cannot_be_read(self) -> None:
        base = replaced_once(repo_texts()[DEVICE_TESTS], '        needs: [ device_tests_', '        needs_x: [ device_tests_')
        head = replaced_once(base, "'37.2'", "'37.3'")
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, head), "can't be read")

    def test_an_introduced_carriage_return(self) -> None:
        texts = repo_texts()
        edited = replaced_once(texts[SHARED_ENV], 'DeviceTests_Xcode_Version=27.2\n',
                               'DeviceTests_Xcode_Version=27.3\r\n')
        self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited), 'line ending')

    def test_a_removed_final_newline(self) -> None:
        edited = repo_texts()[SHARED_ENV].rstrip('\n')
        self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited), 'a line was deleted')

    def test_a_lower_or_equal_newest_level(self) -> None:
        for new in ('37.1', '36.0', '37.02'):
            with self.subTest(new):
                self.assert_rejected(self.edit_device_tests("-   api-level: '37.2'\n", "-   api-level: '%s'\n" % new), 'may only rise')

    def test_a_second_changed_entry(self) -> None:
        for old, new, line in (('36.1', '36.2', 70), ('37.0', '37.1', 75), ('27', '38', 51)):
            with self.subTest(old):
                # Act
                alone = problems_after([api_level_change(old, new, line)], DEVICE_TESTS)
                with_the_newest = problems_after([api_level_change(old, new, line), api_level_change('37.2', '37.3', 79)],
                                                 DEVICE_TESTS)

                # Assert
                for problems in (alone, with_the_newest):
                    self.assertEqual(len(problems), 1, problems)
                    self.assertIn('line %d: only the api-level line of the newest Android' % line, problems[0])

    def test_a_carriage_return_added_to_one_line_of_a_file_that_already_mixes_endings(self) -> None:
        base = repo_texts()[SHARED_ENV]
        first, rest = base.split('\n', 1)
        mixed = first + '\r\n' + rest
        head = replaced_once(mixed, 'DeviceTests_Xcode_Version=27.2\n', 'DeviceTests_Xcode_Version=27.3\r\n')
        self.assert_rejected(validator.validate_file_change(SHARED_ENV, mixed, head), 'line ending')
        same_ending = replaced_once(mixed, 'DeviceTests_Xcode_Version=27.2\n', 'DeviceTests_Xcode_Version=27.3\n')
        self.assertEqual(validator.validate_file_change(SHARED_ENV, mixed, same_ending), [])

    def test_a_file_added_or_removed(self) -> None:
        texts = repo_texts()
        self.assert_rejected(validator.validate_changes(texts, {SHARED_ENV: texts[SHARED_ENV]}), 'added or removed')


if __name__ == '__main__':
    unittest.main()
