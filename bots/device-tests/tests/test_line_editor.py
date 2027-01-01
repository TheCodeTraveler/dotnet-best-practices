from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from typing import Dict, List

from newest_xcode_and_os import line_editor as editor
from newest_xcode_and_os.android_levels import ANDROID_PIN
from newest_xcode_and_os.data_types import SafeChange
from newest_xcode_and_os.markers import PIN_FILES
from newest_xcode_and_os.pinned_versions import read_pinned_versions_from_texts

from .helpers import fixture

SHARED_ENV, DEVICE_TESTS = PIN_FILES


def repo_texts() -> Dict[str, str]:
    return {path: fixture('repo/' + path.rsplit('/', 1)[1]).decode('utf-8') for path in PIN_FILES}


def pinned():
    texts = repo_texts()
    return read_pinned_versions_from_texts(texts[DEVICE_TESTS], texts[SHARED_ENV])


def change(kind: str, file: str, line: int, old=None, new=None, pin='x') -> SafeChange:
    return SafeChange(family='test', kind=kind, file=file, line=line, old=old, new=new, pin=pin, description='', source='test')


def pair_change(new: str = '11.0.101.2 with Xcode 27.3') -> SafeChange:
    return change('set-workload-set-and-xcode', SHARED_ENV, 6, '11.0.101.1 with Xcode 27.2', new,
                  pin='env:DeviceTests_WorkloadSet_Version')


def api_level_change(old: str, new: str, line: int) -> SafeChange:
    return change('replace-api-level', DEVICE_TESTS, line, old, new, pin=ANDROID_PIN)


def label_changes(new: str) -> List[SafeChange]:
    return [change('replace-runner-label', file, line, 'xcode-27', new, pin='apple-label:%s:%s' % (file, job))
            for file, line, job in pinned().apple_label.occurrences]


def changed_line_numbers(before: str, after: str) -> List[int]:
    before_lines, after_lines = before.split('\n'), after.split('\n')
    assert len(before_lines) == len(after_lines), 'the edit added or deleted a line'
    return [number for number, (old, new) in enumerate(zip(before_lines, after_lines), start=1) if old != new]


def git_is_available() -> bool:
    if shutil.which('git') is not None:
        return True
    if os.environ.get('CI'):
        raise AssertionError('git must exist on a CI runner')
    return False


def run_git(folder: str, *arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    environment = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM='1')
    result = subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false',
                             '-c', 'core.autocrlf=false'] + list(arguments), cwd=folder, env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8')
    if check and result.returncode != 0:
        raise AssertionError('git %s failed: %s' % (' '.join(arguments), result.stdout))
    return result


class EachKindChangesOnlyTheIntendedLinesTests(unittest.TestCase):
    def test_a_pair_change_replaces_the_set_line_and_the_xcode_line(self) -> None:
        # Arrange
        texts = repo_texts()

        # Act
        after = editor.apply_changes(texts[SHARED_ENV], [pair_change()])

        # Assert
        self.assertEqual(changed_line_numbers(texts[SHARED_ENV], after), [6, 7])
        self.assertIn('DeviceTests_WorkloadSet_Version=11.0.101.2\nDeviceTests_Xcode_Version=27.3\n', after)

    def test_a_pair_change_that_keeps_the_xcode_changes_only_the_set_line(self) -> None:
        # Arrange
        texts = repo_texts()

        # Act
        after = editor.apply_changes(texts[SHARED_ENV], [pair_change('11.0.101.2 with Xcode 27.2')])

        # Assert
        self.assertEqual(changed_line_numbers(texts[SHARED_ENV], after), [6])

    def test_a_pair_change_that_keeps_the_set_changes_only_the_xcode_line(self) -> None:
        # Arrange
        texts = repo_texts()

        # Act
        after = editor.apply_changes(texts[SHARED_ENV], [pair_change('11.0.101.1 with Xcode 27.3')])

        # Assert
        self.assertEqual(changed_line_numbers(texts[SHARED_ENV], after), [7])

    def test_the_xcode_line_is_found_by_its_key_wherever_it_is(self) -> None:
        # Arrange
        text = 'DeviceTests_Xcode_Version=27.2\nz\nDeviceTests_WorkloadSet_Version=11.0.101.1\n'
        pair = change('set-workload-set-and-xcode', SHARED_ENV, 3, '11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3',
                      pin='env:DeviceTests_WorkloadSet_Version')

        # Act
        after = editor.apply_changes(text, [pair])

        # Assert
        self.assertEqual(after, 'DeviceTests_Xcode_Version=27.3\nz\nDeviceTests_WorkloadSet_Version=11.0.101.2\n')

    def test_a_pair_change_is_refused_when_either_line_does_not_hold_its_old_value(self) -> None:
        # Arrange
        texts = repo_texts()
        wrong_set = pair_change()
        wrong_set.old = '11.0.101.0 with Xcode 27.2'
        wrong_xcode = pair_change()
        wrong_xcode.old = '11.0.101.1 with Xcode 27.1'

        for bad in [wrong_set, wrong_xcode]:
            with self.subTest(bad.old + ' to ' + bad.new):
                # Act & Assert
                with self.assertRaises(ValueError):
                    editor.apply_changes(texts[SHARED_ENV], [bad])

    def test_the_old_one_value_xcode_kind_is_refused_as_unknown(self) -> None:
        # Arrange
        texts = repo_texts()
        old_kind = change('set-xcode-version', SHARED_ENV, 7, '27.2', '27.3', pin='env:DeviceTests_Xcode_Version')

        # Act & Assert
        with self.assertRaisesRegex(ValueError, "unknown change kind 'set-xcode-version'"):
            editor.apply_changes(texts[SHARED_ENV], [old_kind])

    def test_a_pair_change_is_refused_when_its_new_value_is_not_a_pair(self) -> None:
        # Arrange
        texts = repo_texts()
        not_a_pair = pair_change('27.3')

        # Act & Assert
        with self.assertRaises(ValueError):
            editor.apply_changes(texts[SHARED_ENV], [not_a_pair])

    def test_a_pair_change_is_refused_when_the_xcode_line_is_missing_or_twice(self) -> None:
        # Arrange
        texts = repo_texts()
        missing = texts[SHARED_ENV].replace('DeviceTests_Xcode_Version=27.2\n', '')
        twice = texts[SHARED_ENV] + 'DeviceTests_Xcode_Version=27.2\n'

        for text in [missing, twice]:
            with self.subTest(text[-40:]):
                # Act & Assert
                with self.assertRaises(ValueError):
                    editor.apply_changes(text, [pair_change()])

    def test_two_pair_changes_are_refused_as_a_double_replacement(self) -> None:
        # Arrange
        texts = repo_texts()

        # Act & Assert
        with self.assertRaisesRegex(ValueError, 'line 6 is replaced by two changes'):
            editor.apply_changes(texts[SHARED_ENV], [pair_change(), pair_change('11.0.101.3 with Xcode 27.3')])

    def test_a_pair_change_is_refused_when_another_change_replaces_its_xcode_line_or_its_set_line(self) -> None:
        # Arrange
        texts = repo_texts()

        for line in (6, 7):
            with self.subTest(line):
                # Act & Assert
                with self.assertRaisesRegex(ValueError, 'line %d is replaced by two changes' % line):
                    editor.apply_changes(texts[SHARED_ENV], [pair_change(), change('replace-api-level', SHARED_ENV, line)])

    def test_a_pair_change_of_another_key_is_refused(self) -> None:
        # Arrange
        texts = repo_texts()
        other_key = pair_change()
        other_key.pin = 'env:DeviceTests_Xcode_Version'

        # Act & Assert
        with self.assertRaisesRegex(ValueError, 'is not the workload set key'):
            editor.apply_changes(texts[SHARED_ENV], [other_key])

    def test_api_level_keeps_everything_else_on_the_line(self) -> None:
        texts = repo_texts()
        after = editor.apply_changes(texts[DEVICE_TESTS], [api_level_change('36.1', '36.2', 70)])
        self.assertEqual(changed_line_numbers(texts[DEVICE_TESTS], after), [70])
        self.assertEqual(after.split('\n')[69], " " * 20 + "-   api-level: '36.2'")

    def test_a_line_that_holds_the_planned_level_not_at_all_or_twice_is_a_bug(self) -> None:
        for line in ("-   api-level: '36.1'\n", "-   api-level: '37.2' # was api-level: '37.2'\n"):
            with self.subTest(line):
                with self.assertRaisesRegex(ValueError, 'expected the API level 37.2 once'):
                    editor.apply_changes(line, [api_level_change('37.2', '37.3', 1)])

    def test_runner_label_on_both_apple_lines_leaves_windows_alone(self) -> None:
        texts = repo_texts()
        after = editor.apply_changes_to_texts(texts, label_changes('xcode-28'))
        self.assertEqual(changed_line_numbers(texts[DEVICE_TESTS], after[DEVICE_TESTS]), [205, 278])
        self.assertEqual(after[DEVICE_TESTS].count('windows-2025'), texts[DEVICE_TESTS].count('windows-2025'))
        self.assertEqual(after[SHARED_ENV], texts[SHARED_ENV])

    def test_a_runner_move_changes_only_the_label_token_and_keeps_the_line_ending(self) -> None:
        texts = repo_texts()
        move = change('replace-runner-label', DEVICE_TESTS, 44, 'ubuntu-24.04', 'ubuntu-26.04', pin='runner-label:x:y')
        after = editor.apply_changes(texts[DEVICE_TESTS], [move])
        self.assertEqual(changed_line_numbers(texts[DEVICE_TESTS], after), [44])
        self.assertEqual(after.split('\n')[43], '        runs-on: ubuntu-26.04')
        self.assertEqual(after.replace('ubuntu-26.04', 'ubuntu-24.04', 1), texts[DEVICE_TESTS])
        carriage = texts[DEVICE_TESTS].replace('\n', '\r\n')
        after_carriage = editor.apply_changes(carriage, [move])
        self.assertEqual(after_carriage.split('\n')[43], '        runs-on: ubuntu-26.04\r')
        self.assertEqual(after_carriage.replace('ubuntu-26.04', 'ubuntu-24.04', 1), carriage)

    def test_label_that_only_contains_the_old_one_is_not_replaced(self) -> None:
        text = 'x: [ a, xcode-270, xcode-27.1, xcode-27 ]\n'
        after = editor.apply_changes(text, [change('replace-runner-label', 'f', 1, 'xcode-27', 'xcode-28')])
        self.assertEqual(after, 'x: [ a, xcode-270, xcode-27.1, xcode-28 ]\n')


class SeveralChangesTests(unittest.TestCase):
    def test_two_replacements_of_one_line_are_a_bug(self) -> None:
        texts = repo_texts()
        with self.assertRaises(ValueError):
            editor.apply_changes(texts[DEVICE_TESTS], [api_level_change('36.1', '36.2', 70), api_level_change('36.1', '36.3', 70)])

    def test_unknown_kind_and_missing_file(self) -> None:
        with self.assertRaises(ValueError):
            editor.apply_changes('a\n', [change('rename-file', 'f', 1)])
        with self.assertRaises(ValueError):
            editor.apply_changes_to_texts({'a': 'x\n'}, [change('set-workload-set-and-xcode', 'b', 1)])


class BytesStayTests(unittest.TestCase):
    def test_a_missing_final_newline_stays_missing(self) -> None:
        text = 'DeviceTests_WorkloadSet_Version=11.0.101.1\nDeviceTests_Xcode_Version=27.2'
        after = editor.apply_changes(text, [change('set-workload-set-and-xcode', SHARED_ENV, 1, '11.0.101.1 with Xcode 27.2',
                                                   '11.0.101.2 with Xcode 27.3', pin='env:DeviceTests_WorkloadSet_Version')])
        self.assertEqual(after, 'DeviceTests_WorkloadSet_Version=11.0.101.2\nDeviceTests_Xcode_Version=27.3')

    def test_carriage_returns_are_kept_on_changed_lines(self) -> None:
        text = '# note\r\nDeviceTests_WorkloadSet_Version=11.0.101.1\r\nDeviceTests_Xcode_Version=27.2\r\nz\r\n'
        after = editor.apply_changes(text, [
            change('set-workload-set-and-xcode', SHARED_ENV, 2, '11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3',
                   pin='env:DeviceTests_WorkloadSet_Version')])
        self.assertEqual(after, '# note\r\nDeviceTests_WorkloadSet_Version=11.0.101.2\r\n'
                                'DeviceTests_Xcode_Version=27.3\r\nz\r\n')

    def test_non_ascii_comments_survive(self) -> None:
        # Arrange
        text = '# caf\u00e9 \u2603 \u0131\nDeviceTests_WorkloadSet_Version=11.0.101.1\nDeviceTests_Xcode_Version=27.2\n'
        pair = change('set-workload-set-and-xcode', SHARED_ENV, 2, '11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3',
                      pin='env:DeviceTests_WorkloadSet_Version')

        # Act
        after = editor.apply_changes(text, [pair])

        # Assert
        self.assertEqual(after.split('\n')[0], '# caf\u00e9 \u2603 \u0131')


class UnifiedDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        if not git_is_available():
            self.skipTest('git is not installed')
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.texts = repo_texts()

    def write_repo_copy(self, folder: str) -> None:
        for path, text in self.texts.items():
            full = os.path.join(folder, *path.split('/'))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'w', encoding='utf-8', newline='') as file:
                file.write(text)

    def many_changes_patch(self) -> str:
        changes = [pair_change(), api_level_change('37.2', '38.0', 79)] + label_changes('xcode-28')
        after = editor.apply_changes_to_texts(self.texts, changes)
        return ''.join(editor.unified_diff(path, self.texts[path], after[path]) for path in PIN_FILES)

    def test_an_unchanged_file_has_an_empty_patch(self) -> None:
        self.assertEqual(editor.unified_diff(SHARED_ENV, 'a\n', 'a\n'), '')

    def test_patch_passes_git_apply_check_and_reproduces_the_edit(self) -> None:
        patch = self.many_changes_patch()
        self.write_repo_copy(self.folder.name)
        patch_path = os.path.join(self.folder.name, 'changes.patch')
        with open(patch_path, 'w', encoding='utf-8', newline='') as file:
            file.write(patch)
        run_git(self.folder.name, 'apply', '--check', patch_path)
        run_git(self.folder.name, 'apply', patch_path)
        for path in PIN_FILES:
            with open(os.path.join(self.folder.name, *path.split('/')), encoding='utf-8', newline='') as file:
                self.assertEqual(file.read(), editor.apply_changes_to_texts(self.texts, [
                    pair_change(), api_level_change('37.2', '38.0', 79)] + label_changes('xcode-28'))[path])

    def test_index_blob_ids_equal_git_hash_object(self) -> None:
        before = '# café\nA=1\n'
        after = '# café\nA=2\n'
        patch = editor.unified_diff(SHARED_ENV, before, after)
        index_line = [line for line in patch.split('\n') if line.startswith('index ')][0]
        for text, blob in zip((before, after), index_line[len('index '):].split(' ')[0].split('..')):
            path = os.path.join(self.folder.name, 'blob.txt')
            with open(path, 'w', encoding='utf-8', newline='') as file:
                file.write(text)
            self.assertEqual(run_git(self.folder.name, 'hash-object', 'blob.txt').stdout.strip(), blob)

    def test_patch_of_a_file_without_a_final_newline(self) -> None:
        patch = editor.unified_diff(SHARED_ENV, 'a\nb', 'a\nc')
        self.assertIn('\\ No newline at end of file', patch)
        path = os.path.join(self.folder.name, *SHARED_ENV.split('/'))
        os.makedirs(os.path.dirname(path))
        with open(path, 'w', encoding='utf-8', newline='') as file:
            file.write('a\nb')
        patch_path = os.path.join(self.folder.name, 'p.patch')
        with open(patch_path, 'w', encoding='utf-8', newline='') as file:
            file.write(patch)
        run_git(self.folder.name, 'apply', '--check', patch_path)

    def test_three_way_apply_works_after_a_context_line_moved(self) -> None:
        folder = self.folder.name
        run_git(folder, 'init', '-q')
        self.write_repo_copy(folder)
        run_git(folder, 'add', '-A')
        run_git(folder, 'commit', '-q', '-m', 'base')
        after = editor.apply_changes(self.texts[SHARED_ENV], [pair_change()])
        patch_folder = tempfile.TemporaryDirectory()
        self.addCleanup(patch_folder.cleanup)
        patch_path = os.path.join(patch_folder.name, 'pin-line.patch')
        with open(patch_path, 'w', encoding='utf-8', newline='') as file:
            file.write(editor.unified_diff(SHARED_ENV, self.texts[SHARED_ENV], after))

        env_path = os.path.join(folder, *SHARED_ENV.split('/'))
        moved = self.texts[SHARED_ENV].replace('iOS and Mac Catalyst workload', 'iOS or Mac Catalyst workload')
        with open(env_path, 'w', encoding='utf-8', newline='') as file:
            file.write(moved)
        run_git(folder, 'commit', '-q', '-am', 'comment moved on')

        self.assertNotEqual(run_git(folder, 'apply', '--check', patch_path, check=False).returncode, 0)
        run_git(folder, 'apply', '-3', patch_path)
        with open(env_path, encoding='utf-8', newline='') as file:
            result = file.read()
        self.assertIn('iOS or Mac Catalyst workload', result)
        self.assertIn('DeviceTests_Xcode_Version=27.3', result)


if __name__ == '__main__':
    unittest.main()
