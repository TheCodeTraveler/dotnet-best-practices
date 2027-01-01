from __future__ import annotations

import unittest
from typing import List
from unittest import mock

from newest_xcode_and_os import change_validator as validator
from newest_xcode_and_os import line_editor as editor
from newest_xcode_and_os.markers import PIN_FILES
from newest_xcode_and_os.runner_labels import make_runner_label_pin

from .test_pinned_versions import replaced_once, with_line_in_job, without_need
from .test_line_editor import (api_level_change, change, insert_android_leg, label_changes, lines_without, pinned,
                               remove_android_leg, repo_texts, pair_change)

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

    def test_a_level_that_rises(self) -> None:
        self.assertEqual(problems_after([api_level_change('36.1', '36.2', 70)], DEVICE_TESTS), [])

    def test_two_adjacent_levels_that_rise(self) -> None:
        changes = [api_level_change('29', '29.1', 62), api_level_change('30', '30.1', 63)]
        self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_a_new_four_kb_leg_and_a_new_sixteen_kb_leg(self) -> None:
        for changes in ([insert_android_leg('38.0', 'google_apis', 81)],
                        [insert_android_leg('38.1', 'google_apis_ps16k', 81)],
                        [insert_android_leg('38.0', 'google_apis', 81), insert_android_leg('38.1', 'google_apis_ps16k', 81)],
                        [insert_android_leg('39.0', 'google_apis', 81), insert_android_leg('38.0', 'google_apis', 81)]):
            with self.subTest([c.inserted_lines for c in changes]):
                self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_a_level_that_rises_next_to_an_inserted_leg(self) -> None:
        changes = [api_level_change('36.1', '36.2', 70), insert_android_leg('36.3', 'google_apis_ps16k', 70)]
        self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_a_one_line_entry_that_rises(self) -> None:
        texts = repo_texts()
        edited = replaced_once(texts[DEVICE_TESTS], "-   api-level: '35'\n", "-   api-level: '35.1'\n")
        self.assertEqual(problems_of_edited_text(DEVICE_TESTS, edited), [])

    def test_a_rising_level_and_an_inserted_leg_in_one_edit(self) -> None:
        changes = [api_level_change('37.2', '37.3', 79), insert_android_leg('38.0', 'google_apis', 81)]
        self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_a_sixteen_kb_leg_removed_while_the_four_kb_leg_takes_its_level(self) -> None:
        changes = [api_level_change('37.0', '37.2', 75), remove_android_leg('37.2', 79)]
        self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_a_removal_with_a_replacement_above_it_and_an_insert_of_a_new_major(self) -> None:
        texts = repo_texts()
        changes = [api_level_change('36.1', '36.2', 70), api_level_change('37.0', '37.3', 75), remove_android_leg('37.2', 79),
                   insert_android_leg('38.0', 'google_apis', 81)]
        self.assertEqual(validator.validate_changes(texts, editor.apply_changes_to_texts(texts, changes)), [])

    def test_a_removal_after_the_four_kb_leg_took_a_newer_level(self) -> None:
        changes = [api_level_change('37.0', '37.3', 75), remove_android_leg('37.2', 79)]
        self.assertEqual(problems_after(changes, DEVICE_TESTS), [])

    def test_every_editor_output_with_many_changes_passes_the_whole_set_check(self) -> None:
        texts = repo_texts()
        changes = [pair_change(), api_level_change('36.1', '36.2', 70),
                   insert_android_leg('38.0', 'google_apis', 81)]
        self.assertEqual(validator.validate_changes(texts, editor.apply_changes_to_texts(texts, changes)), [])

    def test_each_runner_label_move_alone_and_all_together(self) -> None:
        moves = runner_moves()
        for move in moves:
            with self.subTest(move.line):
                self.assertEqual(problems_after([move], DEVICE_TESTS), [])
        self.assertEqual(problems_after(moves, DEVICE_TESTS), [])

    def test_runner_label_moves_together_with_an_api_level_rise_and_an_inserted_leg(self) -> None:
        texts = repo_texts()
        changes = runner_moves() + [api_level_change('37.2', '37.3', 79), insert_android_leg('38.0', 'google_apis', 81)]
        self.assertEqual(validator.validate_changes(texts, editor.apply_changes_to_texts(texts, changes)), [])

    def test_a_busy_night_of_twelve_blocks_stays_under_the_cap_of_sixteen(self) -> None:
        texts = repo_texts()
        changes = runner_moves() + [pair_change(),
                                    api_level_change('27', '27.1', 51), api_level_change('28', '28.1', 60),
                                    api_level_change('29', '29.1', 62), api_level_change('32', '32.1', 65),
                                    api_level_change('34', '34.1', 67), api_level_change('36.1', '36.2', 70),
                                    api_level_change('37.0', '37.1', 75), api_level_change('37.2', '37.3', 79)]
        self.assertEqual(validator.validate_changes(texts, editor.apply_changes_to_texts(texts, changes)), [])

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
        head = replaced_once(self.base, "-   api-level: '36.1'\n", "-   api-level: '36.2'\n")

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

    def test_an_unquoted_level(self) -> None:
        self.assert_rejected(self.edit_device_tests("-   api-level: '36.1'\n", '-   api-level: 36.2\n'), 'single quotes')

    def test_a_changed_emulator_features_value(self) -> None:
        lines = repo_texts()[DEVICE_TESTS].split('\n')
        number = next(index for index, line in enumerate(lines[50:], start=50) if 'emulator-features:' in line)
        lines[number] = lines[number].replace('-HardwareDecoder', '-GLDMA').replace('-GLDMA,-YUVCache', '-GLDMA')
        lines[number] += ',-Extra'
        self.assert_rejected(problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines)), 'api-level line')

    def test_an_inserted_ram_size_line(self) -> None:
        texts = repo_texts()
        lines = texts[DEVICE_TESTS].split('\n')
        lines.insert(70, ' ' * 24 + 'ram-size: 2048M')
        self.assert_rejected(problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines)), 'new Android leg')

    def test_a_deleted_line(self) -> None:
        lines = repo_texts()[DEVICE_TESTS].split('\n')
        del lines[67]
        self.assert_rejected(problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines)), 'deleted')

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

    def test_any_label_edit(self) -> None:
        texts = repo_texts()
        after = editor.apply_changes_to_texts(texts, label_changes('xcode-28'))
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], after[DEVICE_TESTS]))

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

    def test_an_apple_label_cannot_move_through_the_runner_label_path(self) -> None:
        for number in (205, 278):
            with self.subTest(number):
                self.assert_rejected(self.edit_line(number, '        runs-on: xcode-28'), 'api-level line')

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
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, base, base + '# x\n'), "can't be read")

    def test_too_many_blocks(self) -> None:
        lines = repo_texts()[DEVICE_TESTS].split('\n')
        for number in range(1, 341, 20):
            lines[number] += ' x'
        self.assert_rejected(problems_of_edited_text(DEVICE_TESTS, '\n'.join(lines)), 'changed blocks')

    def test_blocks_are_counted_across_files(self) -> None:
        texts = repo_texts()
        changes = [pair_change(), api_level_change('29', '29.1', 62),
                   api_level_change('27', '27.1', 51), api_level_change('28', '28.1', 60), api_level_change('36.1', '36.2', 70)]
        head = editor.apply_changes_to_texts(texts, changes)
        self.assertEqual(validator.validate_changes(texts, head), [])
        with mock.patch.object(validator, 'MAX_CHANGED_BLOCKS', 4):
            self.assert_rejected(validator.validate_changes(texts, head), 'in total')

    def test_an_introduced_carriage_return(self) -> None:
        texts = repo_texts()
        edited = replaced_once(texts[SHARED_ENV], 'DeviceTests_Xcode_Version=27.2\n',
                               'DeviceTests_Xcode_Version=27.3\r\n')
        self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited), 'line ending')

    def test_a_removed_final_newline(self) -> None:
        edited = repo_texts()[SHARED_ENV].rstrip('\n')
        self.assert_rejected(problems_of_edited_text(SHARED_ENV, edited))

    def test_a_lower_or_equal_level(self) -> None:
        for new in ('36.0', '35'):
            with self.subTest(new):
                self.assert_rejected(self.edit_device_tests("-   api-level: '36.1'\n", "-   api-level: '%s'\n" % new), 'may only rise')

    def test_a_level_that_moves_to_another_major(self) -> None:
        self.assert_rejected(self.edit_device_tests("-   api-level: '36.1'\n", "-   api-level: '38.0'\n"), 'another major')
        self.assert_rejected(self.edit_device_tests("-   api-level: '35'\n", "-   api-level: '36'\n"), 'another major')

    def test_a_removed_sixteen_kb_leg_whose_major_has_no_four_kb_leg_at_or_above_it(self) -> None:
        self.assert_rejected(problems_after([remove_android_leg('37.2', 79)], DEVICE_TESTS), 'keeps a 4 KB leg')
        self.assert_rejected(problems_after([api_level_change('37.0', '37.1', 75), remove_android_leg('37.2', 79)], DEVICE_TESTS),
                             'keeps a 4 KB leg')

    def test_a_removed_sixteen_kb_leg_that_comes_back_in_the_same_major(self) -> None:
        # Arrange
        changes = [api_level_change('37.0', '37.2', 75), remove_android_leg('37.2', 79),
                   insert_android_leg('37.3', 'google_apis_ps16k', 81)]

        # Act
        problems = problems_after(changes, DEVICE_TESTS)

        # Assert
        self.assert_rejected(problems, 'may not come back')

    def test_a_level_moved_onto_the_level_of_a_sixteen_kb_leg_that_stays(self) -> None:
        self.assert_rejected(problems_after([api_level_change('37.0', '37.2', 75)], DEVICE_TESTS), 'no longer be read')

    def test_a_removed_four_kb_leg(self) -> None:
        texts = repo_texts()
        head = '\n'.join(lines_without(texts[DEVICE_TESTS], 72, 76))
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], head), 'deleted')

    def test_a_deleted_comment_line_of_another_leg(self) -> None:
        texts = repo_texts()
        lines = texts[DEVICE_TESTS].split('\n')
        head = '\n'.join(lines[:76] + lines[77:])
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], head), 'deleted')

    def test_a_removal_that_leaves_the_comment_lines_behind(self) -> None:
        texts = repo_texts()
        head = '\n'.join(lines_without(texts[DEVICE_TESTS], 79, 81))
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], head))

    def test_a_removal_that_takes_a_line_of_another_entry_too(self) -> None:
        texts = repo_texts()
        head = '\n'.join(lines_without(texts[DEVICE_TESTS], 77, 82))
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], head))

    def test_a_removal_that_leaves_part_of_the_entry_behind(self) -> None:
        texts = repo_texts()
        head = '\n'.join(lines_without(texts[DEVICE_TESTS], 77, 80))
        self.assert_rejected(validator.validate_file_change(DEVICE_TESTS, texts[DEVICE_TESTS], head))

    def test_a_removal_outside_the_device_tests_file(self) -> None:
        texts = repo_texts()
        lines = texts[SHARED_ENV].split('\n')
        self.assert_rejected(validator.validate_file_change(SHARED_ENV, texts[SHARED_ENV], '\n'.join(lines[:3] + lines[4:])))

    def test_two_legs_of_one_major_and_target(self) -> None:
        self.assert_rejected(problems_after([insert_android_leg('37.1', 'google_apis', 81)], DEVICE_TESTS), 'target')

    def test_an_insert_outside_the_android_list(self) -> None:
        change_outside = change('insert-android-leg', DEVICE_TESTS, 100,
                                inserted=editor.android_leg_lines(pinned().android_dash_prefix, '38.0', 'google_apis'))
        self.assert_rejected(problems_after([change_outside], DEVICE_TESTS), 'right after the last line of an existing leg')

    def test_an_insert_inside_an_existing_leg_would_move_its_later_keys_to_the_new_leg(self) -> None:
        for level, target, after_line in (('31', 'google_apis', 60), ('38.0', 'google_apis', 80), ('26', 'google_apis', 51)):
            with self.subTest(level=level, after_line=after_line):
                problems = problems_after([insert_android_leg(level, target, after_line)], DEVICE_TESTS)
                self.assert_rejected(problems, 'right after the last line of an existing leg')

    def test_a_carriage_return_added_to_one_line_of_a_file_that_already_mixes_endings(self) -> None:
        base = repo_texts()[SHARED_ENV]
        first, rest = base.split('\n', 1)
        mixed = first + '\r\n' + rest
        head = replaced_once(mixed, 'DeviceTests_Xcode_Version=27.2\n', 'DeviceTests_Xcode_Version=27.3\r\n')
        self.assert_rejected(validator.validate_file_change(SHARED_ENV, mixed, head), 'line ending')
        same_ending = replaced_once(mixed, 'DeviceTests_Xcode_Version=27.2\n', 'DeviceTests_Xcode_Version=27.3\n')
        self.assertEqual(validator.validate_file_change(SHARED_ENV, mixed, same_ending), [])

    def test_an_insert_with_another_dash_prefix(self) -> None:
        change_wrong = change('insert-android-leg', DEVICE_TESTS, 81,
                              inserted=editor.android_leg_lines('                -   ', '38.0', 'google_apis'))
        self.assert_rejected(problems_after([change_wrong], DEVICE_TESTS), 'dash prefix')

    def test_an_inserted_leg_at_a_level_that_is_already_there(self) -> None:
        # Act
        problems = problems_after([insert_android_leg('36.1', 'google_apis', 81)], DEVICE_TESTS)

        # Assert
        self.assert_rejected(problems, 'appears twice')

    def test_a_file_added_or_removed(self) -> None:
        texts = repo_texts()
        self.assert_rejected(validator.validate_changes(texts, {SHARED_ENV: texts[SHARED_ENV]}), 'added or removed')


if __name__ == '__main__':
    unittest.main()
