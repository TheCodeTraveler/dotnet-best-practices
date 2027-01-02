"""The layer's own files as they are now. The bot and the layer come from the same commit, so a change of either one that the
other can't follow fails here."""
from __future__ import annotations

import os
import re
import unittest
from typing import Any, Dict, List, NamedTuple

from newest_xcode_and_os.change_validator import validate_changes
from newest_xcode_and_os.line_editor import apply_changes_to_texts
from newest_xcode_and_os.markers import PIN_FILES
from newest_xcode_and_os.pinned_versions import (
    ANDROID_CHECK_NAME, ANDROID_JOB, APPLE_JOBS, DEVICE_TESTS_FILE, IOS_JOB, LAYER_JOBS, MAC_CATALYST_JOB, MOVABLE_RUNS_ON_LINE,
    REQUIRED_CHECK_NAME, REQUIRED_DEVICE_TESTS_JOB, REQUIRED_ENV_KEYS, SHARED_ENV_FILE, WINDOWS_JOB, WORKLOAD_SET_KEY, XCODE_VERSION_KEY,
    find_job_block, parse_ubuntu_or_windows_label, read_device_test_jobs, read_jobs_that_device_tests_needs,
    read_pinned_versions_from_texts, split_into_lines)

from .test_android_levels import android_json
from .test_change_plan import Night
from .test_xcode_changes import app, required_xcode, workload_set

LAYER_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
                            'layers', 'device-tests')
WORKLOAD_SET_VALUE = '${{ env.%s }}' % WORKLOAD_SET_KEY
XCODE_VALUE = '${{ env.%s }}' % XCODE_VERSION_KEY


def read_layer_file(path: str) -> str:
    with open(os.path.join(LAYER_FOLDER, *path.split('/')), encoding='utf-8', newline='') as file:
        return file.read()


def read_texts_of_the_layer() -> Dict[str, str]:
    return {path: read_layer_file(path) for path in PIN_FILES}


def read_pinned(texts: Dict[str, str]) -> Any:
    return read_pinned_versions_from_texts(texts[DEVICE_TESTS_FILE], texts[SHARED_ENV_FILE])


def movable_labels(pinned: Any) -> Dict[str, str]:
    return {occurrence.job_id: occurrence.label for occurrence in pinned.ubuntu_and_windows_label_occurrences
            if occurrence.is_movable}


class LayerFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.texts = read_texts_of_the_layer()
        self.lines = split_into_lines(self.texts[DEVICE_TESTS_FILE])

    def block_of(self, job_id: str) -> List[str]:
        first, last = find_job_block(self.lines, job_id)
        return self.lines[first - 1:last]

    def test_every_part_of_the_bot_is_on_and_finds_the_four_jobs_of_the_layer(self) -> None:
        # Act
        jobs = read_device_test_jobs(self.lines)
        pinned = read_pinned(self.texts)

        # Assert
        self.assertEqual((jobs.missing, jobs.not_judged), ([], {}))
        self.assertIsNotNone(pinned.newest_android_entry)
        self.assertEqual([occurrence.job_id for occurrence in pinned.apple_label.occurrences], list(APPLE_JOBS))
        self.assertEqual(sorted(movable_labels(pinned)), sorted([ANDROID_JOB, WINDOWS_JOB]))

    def test_every_job_is_needed_by_device_tests_and_the_bot_can_move_its_runner(self) -> None:
        # Arrange
        job_ids = [match.group(1) for match in (re.match(r'^    ([^ #][^:]*):', line)
                                                for line in self.lines[self.lines.index('jobs:'):]) if match]

        # Act
        needed = read_jobs_that_device_tests_needs(self.lines)

        # Assert
        self.assertEqual(sorted(job_ids), sorted(list(LAYER_JOBS) + [REQUIRED_DEVICE_TESTS_JOB]))
        self.assertEqual(sorted(needed), sorted(LAYER_JOBS))
        for job_id in needed:
            with self.subTest(job_id):
                runs_on = [line for line in self.block_of(job_id) if line.startswith('        runs-on:')]
                self.assertEqual(len(runs_on), 1, runs_on)
                label = MOVABLE_RUNS_ON_LINE.fullmatch(runs_on[0]).group('label')
                is_apple = re.fullmatch(r'(?:xcode|macos)-\d+', label) is not None
                self.assertTrue(is_apple == (job_id in APPLE_JOBS), label)
                self.assertTrue(is_apple or parse_ubuntu_or_windows_label(label) is not None, label)

    def test_the_job_device_tests_has_the_name_of_the_check_that_the_bot_names_and_always_runs(self) -> None:
        # Act
        block = self.block_of(REQUIRED_DEVICE_TESTS_JOB)

        # Assert
        self.assertIn('        name: %s' % REQUIRED_CHECK_NAME, block)
        # Without it the job is skipped when a test job fails, and GitHub counts a skipped required check as passed.
        self.assertIn('        if: ${{ always() }}', block)

    def test_the_android_job_has_the_name_of_the_check_that_a_move_of_the_level_renames(self) -> None:
        # Act
        block = self.block_of(ANDROID_JOB)

        # Assert
        self.assertIn('        name: %s' % (ANDROID_CHECK_NAME % '${{ matrix.api-level }}'), block)

    def test_shared_env_holds_every_value_that_the_workflow_uses_and_no_other(self) -> None:
        # Act
        used = set(re.findall(r'\benv\.(DeviceTests_\w+)', self.texts[DEVICE_TESTS_FILE]))
        defined = set(re.findall(r'^(\w+)=', self.texts[SHARED_ENV_FILE], re.M))

        # Assert
        self.assertEqual(used, set(REQUIRED_ENV_KEYS))
        self.assertEqual(defined, set(REQUIRED_ENV_KEYS))

    def test_every_job_installs_the_pinned_workload_set_and_every_apple_job_selects_the_pinned_xcode(self) -> None:
        for job_id in LAYER_JOBS:
            with self.subTest(job_id):
                # Arrange
                block = self.block_of(job_id)

                # Act
                installs = [line.strip() for line in block if 'dotnet workload install' in line]
                xcode_steps = [line for line in block if 'setup-xcode@' in line]
                xcode_versions = [line.strip() for line in block if line.strip().startswith('xcode-version:')]

                # Assert
                self.assertTrue(installs)
                for install in installs:
                    self.assertTrue(install.endswith(' --version ' + WORKLOAD_SET_VALUE), install)
                expected = 1 if job_id in APPLE_JOBS else 0
                self.assertEqual(len(xcode_steps), expected)
                self.assertEqual(xcode_versions, ['xcode-version: ' + XCODE_VALUE] * expected)

    def test_the_bot_edits_only_files_that_the_layer_has(self) -> None:
        self.assertEqual(PIN_FILES, ('.github/workflows/shared.env', '.github/workflows/device-tests.yml'))
        for path in PIN_FILES:
            self.assertTrue(os.path.isfile(os.path.join(LAYER_FOLDER, *path.split('/'))), path)


class NewerVersions(NamedTuple):
    night: Night
    workload_set: str
    xcode: str
    android_level: str
    labels: Dict[str, str]
    apple_label: str


def write_layer_texts(night: Night, texts: Dict[str, str]) -> None:
    for path, text in texts.items():
        night.write_repo_file(path.rsplit('/', 1)[1], text.encode('utf-8'))


def night_with_a_newer_version_of_each_kind(test: unittest.TestCase, texts: Dict[str, str]) -> NewerVersions:
    """The newer versions are made from the layer's own, so that a test doesn't age when the layer moves on."""
    layer = read_pinned(read_texts_of_the_layer())
    old_set = layer.shared_env[WORKLOAD_SET_KEY].value
    old_xcode = layer.shared_env[XCODE_VERSION_KEY].value
    numbers = old_set.split('.')
    new_set = '.'.join(numbers[:3] + [str(int(numbers[3]) + 1 if len(numbers) > 3 else 1)])
    new_xcode = '%s.%d' % (old_xcode.split('.')[0], int(old_xcode.split('.')[1]) + 1)
    old_level = layer.newest_android_entry.level
    new_level = '%d.%d' % (old_level.major, old_level.minor + 1)
    labels = movable_labels(layer)
    new_ubuntu = 'ubuntu-%d.04' % (parse_ubuntu_or_windows_label(labels[ANDROID_JOB]).number[0] + 2)
    new_windows = 'windows-%d' % (parse_ubuntu_or_windows_label(labels[WINDOWS_JOB]).number[0] + 3)
    apple_label = layer.apple_label.label

    def row(label: str, arch: str) -> Dict[str, Any]:
        return {'name': label, 'arch': arch, 'labels': [label], 'badges': [], 'rollout_state_key': None}

    night = Night(
        test,
        android=android_json({old_level.text, new_level}),
        required=required_xcode([workload_set(old_set, old_xcode), workload_set(new_set, new_xcode)]),
        images={'status': 'ok', 'rows': [row(apple_label, 'arm64'), row(new_ubuntu, 'x64'), row(new_windows, 'x64')],
                'rollout_states': {'the-image': {'deployed_build': '1.2', 'message': 'Deployed', 'deploying_to': None}},
                'rollout_states_error': None},
        software_lists={apple_label: {
            'status': 'ok', 'label': apple_label, 'image': {'name': 'the-image', 'version': '1.2.3'},
            'xcode_apps': [app('Xcode_%s.app' % version, version) for version in (old_xcode, new_xcode)]}})
    write_layer_texts(night, texts)
    return NewerVersions(night, new_set, new_xcode, new_level, {ANDROID_JOB: new_ubuntu, WINDOWS_JOB: new_windows}, apple_label)


def night_with_a_newer_xcode_image(test: unittest.TestCase, texts: Dict[str, str]) -> NewerVersions:
    layer = read_pinned(read_texts_of_the_layer())
    old_set = layer.shared_env[WORKLOAD_SET_KEY].value
    old_xcode = layer.shared_env[XCODE_VERSION_KEY].value
    old_label = layer.apple_label.label
    major_of_the_label = int(old_label.rsplit('-', 1)[1])
    new_label = 'xcode-%d' % (major_of_the_label + 1)
    new_xcode = '%d.0' % (major_of_the_label + 1)
    numbers = old_set.split('.')
    new_set = '.'.join(numbers[:2] + [str(int(numbers[2]) + 1)])

    def software_list(label: str, version: str) -> Dict[str, Any]:
        return {'status': 'ok', 'label': label, 'image': {'name': label, 'version': '1.2.3'},
                'xcode_apps': [app('Xcode_%s.app' % version, version)]}

    labels = (old_label, new_label)
    current_labels = sorted(movable_labels(layer).values())
    night = Night(
        test,
        required=required_xcode([workload_set(old_set, old_xcode), workload_set(new_set, new_xcode)]),
        images={'status': 'ok', 'rollout_states_error': None,
                'rows': [{'name': label, 'arch': 'arm64', 'labels': [label], 'badges': [], 'rollout_state_key': label}
                         for label in labels]
                + [{'name': label, 'arch': 'x64', 'labels': [label], 'badges': [], 'rollout_state_key': None}
                   for label in current_labels],
                'rollout_states': {label: {'deployed_build': '1.2', 'message': 'Deployed', 'deploying_to': None}
                                   for label in labels}},
        software_lists={old_label: software_list(old_label, old_xcode), new_label: software_list(new_label, new_xcode)},
        labels_to_inspect=list(labels))
    write_layer_texts(night, texts)
    return NewerVersions(night, new_set, new_xcode, layer.newest_android_entry.level.text, movable_labels(layer), new_label)


def read_texts_with_an_if_on_a_job(job_id: str, condition: str) -> Dict[str, str]:
    """An `if` above `name`, where step 4 of the test app's readme in the layer puts it."""
    texts = read_texts_of_the_layer()
    header = '    %s:\n' % job_id
    assert header in texts[DEVICE_TESTS_FILE], job_id
    texts[DEVICE_TESTS_FILE] = texts[DEVICE_TESTS_FILE].replace(header, '%s        if: %s\n' % (header, condition))
    return texts


class MadeUpBumpOfTheLayerTests(unittest.TestCase):
    def test_a_bump_of_each_kind_is_planned_applied_validated_and_read_back(self) -> None:
        # Arrange
        texts = read_texts_of_the_layer()
        newer = night_with_a_newer_version_of_each_kind(self, texts)

        # Act
        plan = newer.night.plan()
        head = apply_changes_to_texts(texts, plan.safe_changes)
        problems = validate_changes(texts, head)
        after = read_pinned(head)

        # Assert
        self.assertEqual((plan.source_problems, plan.things_to_check), ([], []))
        self.assertEqual(sorted(change.kind for change in plan.safe_changes),
                         ['replace-api-level', 'replace-runner-label', 'replace-runner-label', 'set-workload-set-and-xcode'])
        self.assertEqual(problems, [])
        self.assertEqual((after.shared_env[WORKLOAD_SET_KEY].value, after.shared_env[XCODE_VERSION_KEY].value),
                         (newer.workload_set, newer.xcode))
        self.assertEqual(after.newest_android_entry.level.text, newer.android_level)
        self.assertEqual(movable_labels(after), newer.labels)

    def test_a_newer_xcode_image_moves_both_apple_jobs_of_the_layer_with_the_pair(self) -> None:
        # Arrange
        texts = read_texts_of_the_layer()
        newer = night_with_a_newer_xcode_image(self, texts)

        # Act
        plan = newer.night.plan()
        head = apply_changes_to_texts(texts, plan.safe_changes)
        problems = validate_changes(texts, head)
        after = read_pinned(head)

        # Assert
        self.assertEqual((plan.source_problems, plan.things_to_check, problems), ([], [], []))
        self.assertEqual(after.apple_label.label, newer.apple_label)
        self.assertEqual((after.shared_env[WORKLOAD_SET_KEY].value, after.shared_env[XCODE_VERSION_KEY].value),
                         (newer.workload_set, newer.xcode))


class PlatformsThatARepoTurnsOffTests(unittest.TestCase):
    def test_without_mac_catalyst_the_other_versions_move_and_the_issue_says_nothing(self) -> None:
        for condition in ('false', '${{ false }}', 'false # no Mac Catalyst'):
            with self.subTest(condition):
                # Arrange
                texts = read_texts_with_an_if_on_a_job(MAC_CATALYST_JOB, condition)
                newer = night_with_a_newer_version_of_each_kind(self, texts)

                # Act
                plan = newer.night.plan()
                head = apply_changes_to_texts(texts, plan.safe_changes)
                problems = validate_changes(texts, head)

                # Assert
                self.assertEqual((plan.source_problems, plan.things_to_check, problems), ([], [], []))
                self.assertEqual(sorted(change.kind for change in plan.safe_changes),
                                 ['replace-api-level', 'replace-runner-label', 'replace-runner-label', 'set-workload-set-and-xcode'])

    def test_without_mac_catalyst_a_newer_xcode_image_moves_ios_alone(self) -> None:
        # Arrange
        texts = read_texts_with_an_if_on_a_job(MAC_CATALYST_JOB, 'false')
        newer = night_with_a_newer_xcode_image(self, texts)

        # Act
        plan = newer.night.plan()
        head = apply_changes_to_texts(texts, plan.safe_changes)
        problems = validate_changes(texts, head)

        # Assert
        self.assertEqual((plan.source_problems, plan.things_to_check, problems), ([], [], []))
        self.assertEqual([change.pin.rsplit(':', 1)[1] for change in plan.safe_changes if change.kind == 'replace-runner-label'],
                         [IOS_JOB])
        self.assertEqual(read_pinned(head).apple_label.label, newer.apple_label)

    def test_without_windows_its_label_stays_and_the_issue_says_nothing(self) -> None:
        # Arrange
        texts = read_texts_with_an_if_on_a_job(WINDOWS_JOB, 'false')
        newer = night_with_a_newer_version_of_each_kind(self, texts)

        # Act
        plan = newer.night.plan()

        # Assert
        self.assertEqual((plan.source_problems, plan.things_to_check), ([], []))
        self.assertEqual([change.new for change in plan.safe_changes if change.kind == 'replace-runner-label'],
                         [newer.labels[ANDROID_JOB]])
        self.assertIn('No Windows runner label updates: the workflow has no job device_tests_windows that runs.', plan.notes)

    def test_a_job_with_any_other_if_is_still_not_judged(self) -> None:
        for condition in ("github.event_name == 'push'", '${{ false || true }}', '${{ vars.RUN_MAC_CATALYST }}', 'true'):
            with self.subTest(condition):
                # Arrange
                newer = night_with_a_newer_version_of_each_kind(
                    self, read_texts_with_an_if_on_a_job(MAC_CATALYST_JOB, condition))

                # Act
                plan = newer.night.plan()

                # Assert
                self.assertEqual([thing.key for thing in plan.things_to_check], ['job-not-judged:device_tests_maccatalyst'])
                self.assertNotIn('set-workload-set-and-xcode', [change.kind for change in plan.safe_changes])


if __name__ == '__main__':
    unittest.main()
