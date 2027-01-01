from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

from newest_xcode_and_os import bump_pull_request, change_plan, markers, pull_request_text, runner_labels
from newest_xcode_and_os.android_levels import ANDROID_PIN
from newest_xcode_and_os.change_plan import (
    CLOSE, LEAVE_ALONE, NOTHING, OPEN_OR_UPDATE, Plan, build_plan, compute_change_list_key, write_plan_files)
from newest_xcode_and_os.change_validator import validate_changes
from newest_xcode_and_os.data_types import SafeChange
from newest_xcode_and_os.line_editor import apply_changes_to_texts

from .helpers import fixture
from .test_android_levels import TODAY_RELEASED, android_json
from .test_xcode_changes import (NOW, branch_rules, listing, listings, required_xcode, required_xcode_with_a_set_for_xcode_28,
                                 rollout_state, runner_images, with_ga_xcode, xcode_28_listing)

BASE = 'main'
BASE_SHA = '0123456789abcdef0123456789abcdef01234567'
BOT_BRANCH = 'automation/newest-xcode-and-os/main'
RUN_URL = 'https://github.com/octo-org/my-app/actions/runs/42'
BANNED_JARGON_WORD = 'fl' + 'ag'
RUNNER_PIN_PREFIX = 'runner-label:.github/workflows/device-tests.yml:'
UBUNTU_JOBS = ('device_tests_android_runtime', 'device_tests_android_build')
GIT_IS_MISSING = shutil.which('git') is None and not os.environ.get('CI')
NO_PULL_REQUEST: Dict[str, Any] = {'status': 'ok', 'open': None, 'rejected': [], 'things_to_check': []}


def open_pull_request(change_list: List[Dict[str, Any]], number: int = 5, person_commits: Optional[list] = None,
                      **extra: Any) -> Dict[str, Any]:
    state = copy.deepcopy(NO_PULL_REQUEST)
    state['open'] = {'number': number, 'author': 'a-maintainer', 'head_sha': 'f' * 40, 'change_list': change_list,
                     'person_commits': person_commits or [], 'checks_failed': False}
    state.update(extra)
    return state


def listed_change(family: str, kind: str, file: str, pin: str, old: Optional[str], new: str) -> Dict[str, Any]:
    return {'family': family, 'kind': kind, 'file': file, 'pin': pin, 'old': old or '', 'new': new}


ANDROID_37_3_IN_THE_PULL_REQUEST = listed_change(
    'android', 'replace-api-level', '.github/workflows/device-tests.yml', ANDROID_PIN, '37.2', '37.3')
SET_PIN = 'env:DeviceTests_WorkloadSet_Version'
PAIR_BEFORE = '11.0.101.1 with Xcode 27.2'
PAIR_AFTER = '11.0.101.2 with Xcode 27.3'
XCODE_27_3_IN_THE_PULL_REQUEST = listed_change(
    'xcode', 'set-workload-set-and-xcode', '.github/workflows/shared.env', SET_PIN, PAIR_BEFORE, PAIR_AFTER)

def android_with_37_3() -> Dict[str, Any]:
    return android_json(TODAY_RELEASED | {'37.3'})


def readme_rows_with_xcode_28() -> List[Dict[str, Any]]:
    rows = [row.to_json() for row in runner_labels.parse_runner_images_readme(
        fixture('runners/README-0e63d4f9d.md').decode('utf-8'))]
    rows.insert(0, {'name': 'Xcode 28', 'arch': 'arm64', 'labels': ['xcode-28'], 'badges': [],
                    'rollout_state_key': 'xcode-28-arm64'})
    return rows


def todays_runner_images(with_xcode_28: bool = False, with_ubuntu_26_04: bool = True) -> Dict[str, Any]:
    rows = [row.to_json() for row in runner_labels.parse_runner_images_readme(
        fixture('runners/README-0e63d4f9d.md').decode('utf-8'))]
    states = runner_images(with_xcode_28=with_xcode_28)['rollout_states']
    if with_xcode_28:
        rows = readme_rows_with_xcode_28()
    if not with_ubuntu_26_04:
        rows = [row for row in rows if not row['name'].startswith('Ubuntu 26.04')]
    return {'status': 'ok', 'rows': rows, 'rollout_states': states, 'rollout_states_error': None}


def read_file(path: str) -> str:
    with open(path, 'r', encoding='utf-8', newline='') as file:
        return file.read()


def write_json(folder: str, name: str, data: Any) -> None:
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), 'w', encoding='utf-8') as file:
        json.dump(data, file)


class Night:
    """One night's inputs on disk, the way the earlier jobs leave them; every argument replaces today's value.

    The default README has no Ubuntu 26.04 rows, so tests of the other families see no runner label move.
    """

    def __init__(self, test: unittest.TestCase, android: Optional[Dict[str, Any]] = None,
                 required: Optional[Dict[str, Any]] = None, images: Optional[Dict[str, Any]] = None,
                 rules: Optional[Dict[str, Any]] = None, software_lists: Optional[Dict[str, Any]] = None,
                 labels_to_inspect: Optional[List[str]] = None) -> None:
        self.folder = tempfile.mkdtemp()
        test.addCleanup(shutil.rmtree, self.folder, True)
        self.latest = os.path.join(self.folder, 'latest-versions')
        self.software = os.path.join(self.folder, 'macos-runner-images')
        self.repo = os.path.join(self.folder, 'repo')
        self.out = os.path.join(self.folder, 'plan')
        write_json(self.latest, 'android.json', android or android_json(TODAY_RELEASED))
        write_json(self.latest, 'required-xcode.json', required or required_xcode())
        write_json(self.latest, 'runner-images.json', images or todays_runner_images(with_ubuntu_26_04=False))
        write_json(self.latest, 'branch-rules.json', rules or branch_rules())
        labels = labels_to_inspect if labels_to_inspect is not None else ['xcode-27']
        write_json(self.latest, 'macos-labels-to-inspect.json', {'status': 'ok', 'labels': labels})
        for label, software_list in (software_lists or listings()).items():
            write_json(self.software, label + '.json', software_list)
        for name in ('device-tests.yml', 'shared.env'):
            self.write_repo_file(name, fixture('repo/' + name))

    def write_repo_file(self, name: str, content: bytes) -> None:
        path = os.path.join(self.repo, '.github', 'workflows', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as file:
            file.write(content)

    def plan(self, bump_state: Optional[Dict[str, Any]] = None, reopen_rejected: bool = False) -> Plan:
        return build_plan(self.latest, self.software, self.repo, bump_state or NO_PULL_REQUEST, BASE, BASE_SHA, BOT_BRANCH,
                          reopen_rejected, RUN_URL, NOW)

    def edit_device_tests(self, old: str, new: str) -> None:
        text = read_file(os.path.join(self.repo, '.github', 'workflows', 'device-tests.yml'))
        assert old in text, old
        self.write_repo_file('device-tests.yml', text.replace(old, new).encode('utf-8'))

    def base_texts(self) -> Dict[str, str]:
        return {path: read_file(os.path.join(self.repo, *path.split('/'))) for path in markers.PIN_FILES}

    def git_apply_check(self, patch_path: str) -> subprocess.CompletedProcess:
        return subprocess.run(['git', 'apply', '--check', patch_path], cwd=self.repo, encoding='utf-8',
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def keys(items: List[Any]) -> List[str]:
    return [item.key for item in items]


def pairs(plan: Plan) -> List[Any]:
    return [(change.pin, change.old, change.new) for change in plan.safe_changes]


class TodayTests(unittest.TestCase):
    def test_today_moves_the_android_emulator_jobs_to_ubuntu_26_04_and_asks_nobody(self) -> None:
        plan = Night(self, images=todays_runner_images()).plan()
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(pairs(plan), [(RUNNER_PIN_PREFIX + job, 'ubuntu-24.04', 'ubuntu-26.04') for job in UBUNTU_JOBS])
        self.assertEqual(plan.things_to_check, [])
        self.assertEqual(plan.source_problems, [])
        self.assertTrue(plan.change_list_key)
        self.assertEqual({name: state['state'] for name, state in plan.families.items()},
                         {'android': 'planned', 'xcode': 'planned', 'runner-labels': 'planned'})
        self.assertEqual(plan.title, '%s: ubuntu-26.04 runners' % pull_request_text.OPERATING_SYSTEMS_TITLE_START)
        for job in UBUNTU_JOBS:
            self.assertIn('- Runner of job %s (device-tests.yml): ubuntu-24.04 -> ubuntu-26.04' % job, plan.commit_message)

    def test_a_night_without_ubuntu_26_04_changes_nothing(self) -> None:
        plan = Night(self).plan()
        self.assertEqual(plan.pull_request_action, NOTHING)
        self.assertEqual(plan.families['runner-labels']['state'], 'planned')
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.things_to_check, [])
        self.assertEqual(plan.change_list_key, '')
        self.assertIsNone(plan.open_pull_request)
        self.assertEqual(plan.title, pull_request_text.TITLE_START)

    def test_the_moves_write_a_patch_that_applies_and_validates(self) -> None:
        night = Night(self, images=todays_runner_images())
        plan = night.plan()
        write_plan_files(plan, night.repo, night.out)
        patch_path = os.path.join(night.out, 'changes.patch')
        if not GIT_IS_MISSING:
            result = night.git_apply_check(patch_path)
            self.assertEqual(result.returncode, 0, result.stderr)
        head = apply_changes_to_texts(night.base_texts(), plan.safe_changes)
        self.assertEqual(validate_changes(night.base_texts(), head), [])
        self.assertEqual(read_file(patch_path).count('\n+        runs-on: ubuntu-26.04'), 2)

    def test_every_item_key_is_a_valid_marker_key(self) -> None:
        plan = Night(self).plan()
        for key in keys(plan.things_to_check):
            markers.item_marker(key)

    def test_the_plan_round_trips_through_json(self) -> None:
        night = Night(self, android=android_with_37_3())
        plan = night.plan(open_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))
        self.assertEqual(Plan.from_json(json.loads(json.dumps(plan.to_json()))), plan)


class AndroidChangeTests(unittest.TestCase):
    def test_a_newer_level_becomes_a_patch_that_applies_and_validates(self) -> None:
        night = Night(self, android=android_with_37_3())
        plan = night.plan()
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(pairs(plan), [(ANDROID_PIN, '37.2', '37.3')])
        self.assertEqual(plan.source_problems, [])

        outputs = write_plan_files(plan, night.repo, night.out)
        self.assertEqual(outputs, {'has-source-problems': 'false', 'pull-request-action': OPEN_OR_UPDATE,
                                   'change-list-key': plan.change_list_key})
        patch_path = os.path.join(night.out, 'changes.patch')
        patch = read_file(patch_path)
        self.assertIn("-                    -   api-level: '37.2'", patch)
        if not GIT_IS_MISSING:
            result = night.git_apply_check(patch_path)
            self.assertEqual(result.returncode, 0, result.stderr)
        head_texts = apply_changes_to_texts(night.base_texts(), plan.safe_changes)
        self.assertEqual(validate_changes(night.base_texts(), head_texts), [])

    def test_the_pull_request_files_carry_the_change_list_title_and_trailer(self) -> None:
        night = Night(self, android=android_with_37_3())
        plan = night.plan()
        write_plan_files(plan, night.repo, night.out)
        body = read_file(os.path.join(night.out, 'pull-request-body.md'))
        self.assertTrue(body.startswith(markers.PULL_REQUEST_MARKER + '\n'))
        self.assertEqual([(entry['pin'], entry['old'], entry['new']) for entry in markers.read_change_list(body)],
                         [(ANDROID_PIN, '37.2', '37.3')])
        self.assertEqual(read_file(os.path.join(night.out, 'title.txt')),
                         'Update CI to the latest operating systems: Android API 37.3')
        commit_message = read_file(os.path.join(night.out, 'commit-message.txt'))
        self.assertTrue(commit_message.endswith('\n\n' + markers.COMMIT_TRAILER))
        self.assertTrue(commit_message.startswith(pull_request_text.OPERATING_SYSTEMS_TITLE_START + '\n\n'))
        self.assertIn('- Android API level (device-tests.yml): 37.2 -> 37.3', commit_message)
        self.assertIn('Android API level', read_file(os.path.join(night.out, 'summary.md')))

    def test_the_change_list_key_is_stable_across_two_runs_and_follows_the_changes(self) -> None:
        first = Night(self, android=android_with_37_3()).plan()
        second = Night(self, android=android_with_37_3()).plan()
        other = Night(self, android=android_json(TODAY_RELEASED | {'38.0'})).plan()
        self.assertRegex(first.change_list_key, r'^[0-9a-f]{12}$')
        self.assertEqual(first.change_list_key, second.change_list_key)
        self.assertNotEqual(first.change_list_key, other.change_list_key)
        self.assertEqual(compute_change_list_key([]), '')

    def test_the_change_list_key_does_not_depend_on_the_order_of_the_changes(self) -> None:
        plan = Night(self, android=android_with_37_3(), images=todays_runner_images()).plan()
        self.assertEqual(len(plan.safe_changes), 3)
        self.assertEqual(compute_change_list_key(plan.safe_changes), compute_change_list_key(plan.safe_changes[::-1]))


BROKEN_README = {'status': 'error', 'error': 'the table moved', 'rows': [], 'rollout_states': {}, 'rollout_states_error': None}
BROKEN_RULES = {'status': 'error', 'error': 'no access', 'required_checks': []}


def xcode_27_rolling_out_with_xcode_27_3() -> Dict[str, Any]:
    return listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261119'), '27.3')})


class BadNightTests(unittest.TestCase):
    def unreadable_sources(self) -> Dict[str, Dict[str, Any]]:
        return {
            'source:android-system-images': {'android': {'status': 'error', 'error': 'gone'}},
            'source:runner-images-readme': {'images': BROKEN_README},
            'source:branch-rules': {'rules': BROKEN_RULES},
            'source:workload-sets': {'required': {'status': 'error', 'error': 'gone'}},
            'source:macos-runner-image:xcode-27': {'software_lists': {'macos-26': listing('macos-26')}},
        }

    def test_an_open_pull_request_stays_as_it_is_when_a_source_cannot_be_read(self) -> None:
        for key, inputs in self.unreadable_sources().items():
            with self.subTest(key):
                # Arrange
                night = Night(self, **dict({'android': android_with_37_3()}, **inputs))

                # Act
                plan = night.plan(open_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))

                # Assert
                self.assertIn(key, keys(plan.source_problems))
                self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
                self.assertEqual(plan.safe_changes, [])
                self.assertEqual(plan.open_pull_request, 5)
                self.assertTrue(any(note.startswith('The open pull request #5 stays as it is tonight: could not read ')
                                    for note in plan.notes), plan.notes)

    def test_without_an_open_pull_request_the_parts_that_could_be_read_go_on(self) -> None:
        ubuntu_moves = [(RUNNER_PIN_PREFIX + job, 'ubuntu-24.04', 'ubuntu-26.04') for job in UBUNTU_JOBS]
        android_move = (ANDROID_PIN, '37.2', '37.3')
        expected = {
            'source:android-system-images': ubuntu_moves,
            'source:runner-images-readme': [android_move],
            'source:branch-rules': [android_move] + ubuntu_moves,
            'source:workload-sets': [android_move] + ubuntu_moves,
            'source:macos-runner-image:xcode-27': [android_move] + ubuntu_moves,
        }
        for key, inputs in self.unreadable_sources().items():
            with self.subTest(key):
                # Arrange
                night = Night(self, **dict({'android': android_with_37_3(), 'images': todays_runner_images()}, **inputs))

                # Act
                plan = night.plan()

                # Assert
                self.assertIn(key, keys(plan.source_problems))
                self.assertEqual(pairs(plan), expected[key])
                self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)

    def test_a_bad_night_does_not_close_a_pull_request_for_which_nothing_was_found(self) -> None:
        # Arrange
        night = Night(self, android={'status': 'error', 'error': 'gone'})

        # Act
        plan = night.plan(open_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))

        # Assert
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)

    def test_an_image_that_is_still_rolling_out_leaves_the_open_pull_request_as_it_is(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3(), software_lists=xcode_27_rolling_out_with_xcode_27_3())

        # Act
        plan = night.plan(open_pull_request([XCODE_27_3_IN_THE_PULL_REQUEST]))

        # Assert
        self.assertEqual(plan.families['xcode']['state'], 'deferred')
        self.assertEqual((plan.pull_request_action, plan.safe_changes, plan.source_problems), (LEAVE_ALONE, [], []))
        self.assertIn('The open pull request #5 stays as it is tonight: rollout of `xcode-27-arm64` in progress; Xcode change '
                      'waits.', plan.notes)
        self.assertTrue(any('pushed nothing' in note and 'Android' in note for note in plan.notes), plan.notes)

    def test_an_image_that_is_still_rolling_out_does_not_hold_back_the_other_parts_without_a_pull_request(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3(), software_lists=xcode_27_rolling_out_with_xcode_27_3())

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(pairs(plan), [(ANDROID_PIN, '37.2', '37.3')])
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)

    def test_a_pull_request_read_problem_leaves_the_pull_request_alone(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3())
        state = {'status': 'error', 'error': 'two open bump PRs: #3 and #4; close one', 'open': None, 'rejected': [],
                 'things_to_check': []}

        # Act
        plan = night.plan(state)

        # Assert
        self.assertEqual(keys(plan.source_problems), ['source:bump-pull-request'])
        self.assertEqual((plan.pull_request_action, plan.safe_changes), (LEAVE_ALONE, []))


class PlanningTests(unittest.TestCase):
    def test_a_set_only_move_goes_into_the_pull_request(self) -> None:
        # Arrange
        shared_env = fixture('repo/shared.env').decode('utf-8').replace(
            'DeviceTests_WorkloadSet_Version=11.0.101.1', 'DeviceTests_WorkloadSet_Version=11.0.101')
        night = Night(self)
        night.write_repo_file('shared.env', shared_env.encode('utf-8'))

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.families['xcode']['state'], 'planned')
        self.assertEqual(pairs(plan), [(SET_PIN, '11.0.101 with Xcode 27.2', '11.0.101.1 with Xcode 27.2')])

    def test_the_body_of_a_real_xcode_bump_names_the_set_the_xcode_version_and_the_image_build(self) -> None:
        ready_build = with_ga_xcode(listing('xcode-27-20261104'), '27.3')
        night = Night(self, software_lists=listings(**{'xcode-27': ready_build}))
        plan = night.plan()
        self.assertIn((SET_PIN, PAIR_BEFORE, PAIR_AFTER), pairs(plan))
        body = pull_request_text.render_pull_request_body(plan)
        row = [line for line in body.split('\n') if 'Xcode 27.3 GA on' in line][0]
        self.assertRegex(row, r'workload set `[0-9.]+`; Xcode 27\.3 GA on `xcode-27` `[0-9.]+`')

    def test_unreadable_pinned_versions_leave_the_pull_request_alone_and_run_no_planner(self) -> None:
        night = Night(self, android=android_with_37_3())
        night.write_repo_file('device-tests.yml', b'name: nothing here\n')
        plan = night.plan(open_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))
        self.assertEqual(keys(plan.source_problems), ['source:pinned-versions'])
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.things_to_check, [])

    def test_a_validator_failure_on_the_bots_own_change_drops_every_change_and_leaves_the_pull_request_alone(self) -> None:
        night = Night(self, android=android_with_37_3())
        with mock.patch.object(change_plan, 'validate_changes', return_value=['a line it should not have touched']):
            plan = night.plan(open_pull_request([]))
        self.assertEqual(keys(plan.source_problems), ['source:change-validator'])
        self.assertIn('a line it should not have touched', plan.source_problems[0].message)
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)

    def test_a_validator_failure_is_not_called_a_source_that_could_not_be_read(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3())

        # Act
        with mock.patch.object(change_plan, 'validate_changes', return_value=['no']):
            plan = night.plan(open_pull_request([]))

        # Assert
        self.assertEqual([note for note in plan.notes if 'could not read' in note], [])

    def test_a_change_that_does_not_apply_is_a_validator_problem_not_a_crash(self) -> None:
        night = Night(self, android=android_with_37_3())
        with mock.patch.object(change_plan, 'apply_changes_to_texts', side_effect=ValueError('line 9 changed')):
            plan = night.plan()
        self.assertEqual(keys(plan.source_problems), ['source:change-validator'])
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)


def runner_move_in_the_pull_request(job: str, old: str = 'ubuntu-24.04', new: str = 'ubuntu-26.04') -> Dict[str, Any]:
    return listed_change('runner-labels', 'replace-runner-label', '.github/workflows/device-tests.yml', RUNNER_PIN_PREFIX + job,
                         old, new)


def ubuntu_moves_in_the_pull_request() -> List[Dict[str, Any]]:
    return [runner_move_in_the_pull_request(job) for job in UBUNTU_JOBS]


def todays_images_with(extra_rows: Optional[List[Dict[str, Any]]] = None, ubuntu_24_04_badges: Optional[List[str]] = None,
                       with_ubuntu_26_04: bool = True) -> Dict[str, Any]:
    images = todays_runner_images(with_ubuntu_26_04=with_ubuntu_26_04)
    for row in images['rows']:
        if row['name'] == 'Ubuntu 24.04' and ubuntu_24_04_badges is not None:
            row['badges'] = ubuntu_24_04_badges
    images['rows'] = images['rows'] + (extra_rows or [])
    return images


def github_hosted_row(name: str, label: str, badges: Optional[List[str]] = None) -> Dict[str, Any]:
    return {'name': name, 'arch': 'x64', 'labels': [label], 'badges': badges or [], 'rollout_state_key': None}


class RunnerLabelMoveTests(unittest.TestCase):

    def test_rejected_moves_leave_one_note_each_and_no_item(self) -> None:
        state = copy.deepcopy(NO_PULL_REQUEST)
        state['rejected'] = [{'pin': RUNNER_PIN_PREFIX + job, 'new': 'ubuntu-26.04', 'pull_request': 9} for job in UBUNTU_JOBS]
        plan = Night(self, images=todays_runner_images()).plan(state)
        self.assertEqual(plan.safe_changes, [])
        left_out = [note for note in plan.notes if note.startswith('Left out')]
        self.assertEqual(len(left_out), 2, plan.notes)
        self.assertIn('Move the job device_tests_android_runtime from ubuntu-24.04 to ubuntu-26.04', left_out[0])
        self.assertIn('#9', left_out[0])
        self.assertEqual(plan.things_to_check, [])

    def test_a_rejected_move_of_a_deprecated_label_keeps_the_item_with_the_reason(self) -> None:
        state = copy.deepcopy(NO_PULL_REQUEST)
        state['rejected'] = [{'pin': RUNNER_PIN_PREFIX + job, 'new': 'ubuntu-26.04', 'pull_request': 9} for job in UBUNTU_JOBS]
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan(state)
        self.assertEqual(keys(plan.things_to_check), ['runner-label-deprecated:ubuntu-24.04'])
        self.assertIn("isn't moving the jobs to", plan.things_to_check[0].text)
        self.assertIn('`reopen-rejected`', plan.things_to_check[0].text)

    def test_a_planned_move_of_a_deprecated_label_leaves_no_item(self) -> None:
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan()
        self.assertEqual(len(plan.safe_changes), 2)
        self.assertEqual(plan.things_to_check, [])

    def test_a_held_move_that_no_longer_moves_the_current_label_does_not_fix_the_deprecated_item(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        stale = [runner_move_in_the_pull_request(job, old='ubuntu-22.04', new='ubuntu-24.04') for job in UBUNTU_JOBS]
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan(
            open_pull_request(stale, person_commits=[person_commit]))
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertIn('runner-label-deprecated:ubuntu-24.04', keys(plan.things_to_check))

    def test_the_moves_and_an_android_rise_share_one_pull_request_and_one_title(self) -> None:
        plan = Night(self, android=android_with_37_3(), images=todays_runner_images()).plan()
        self.assertEqual(len(plan.safe_changes), 3)
        self.assertEqual(plan.title, '%s: Android API 37.3, ubuntu-26.04 runners' % pull_request_text.OPERATING_SYSTEMS_TITLE_START)
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)

    def test_a_pull_request_with_a_person_commit_lists_the_moves_as_not_pushed_and_keeps_the_deprecated_item(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        state = open_pull_request([], person_commits=[person_commit])
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan(state)
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(plan.safe_changes, [])
        self.assertTrue(any('pushed nothing' in note and 'Move the job device_tests_android_runtime' in note for note in plan.notes),
                        plan.notes)
        self.assertEqual(keys(plan.things_to_check), ['runner-label-deprecated:ubuntu-24.04'])

    def test_a_person_commit_on_a_pull_request_that_holds_the_moves_adds_no_deprecated_item(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        state = open_pull_request(ubuntu_moves_in_the_pull_request(), person_commits=[person_commit])
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan(state)
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(keys(plan.things_to_check), [])

    def test_a_held_move_off_a_deprecated_label_adds_no_item_even_when_tonights_target_is_newer(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        state = open_pull_request(ubuntu_moves_in_the_pull_request(), person_commits=[person_commit])
        images = todays_images_with([github_hosted_row('Ubuntu 28.04', 'ubuntu-28.04')], ubuntu_24_04_badges=['deprecated'])
        plan = Night(self, images=images).plan(state)
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(keys(plan.things_to_check), [])

    def test_a_pull_request_with_failed_checks_keeps_its_moves_and_shows_only_the_failed_checks_item(self) -> None:
        state = open_pull_request(ubuntu_moves_in_the_pull_request())
        state['open']['checks_failed'] = True
        state['things_to_check'] = [{'key': 'pull-request-checks-failed:5', 'text': 'checks failed'}]
        plan = Night(self, images=todays_images_with(ubuntu_24_04_badges=['deprecated'])).plan(state)
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(len(plan.safe_changes), 2)
        self.assertEqual(keys(plan.things_to_check), ['pull-request-checks-failed:5'])

    def test_a_newer_ga_ubuntu_moves_the_plan_past_what_the_open_pull_request_holds(self) -> None:
        images = todays_images_with([github_hosted_row('Ubuntu 28.04', 'ubuntu-28.04')])
        plan = Night(self, images=images).plan(open_pull_request(ubuntu_moves_in_the_pull_request()))
        self.assertEqual({new for _, _, new in pairs(plan)}, {'ubuntu-28.04'})
        self.assertEqual(len(plan.safe_changes), 2)

    def test_a_ga_windows_server_2028_moves_the_windows_job(self) -> None:
        images = todays_images_with([github_hosted_row('Windows Server 2028', 'windows-2028')])
        plan = Night(self, images=images).plan()
        self.assertIn((RUNNER_PIN_PREFIX + 'device_tests_windows', 'windows-2025', 'windows-2028'), pairs(plan))
        self.assertEqual(plan.things_to_check, [])

    def test_a_beta_ubuntu_above_the_ga_one_moves_to_the_ga_one_and_adds_a_note(self) -> None:
        images = todays_images_with([github_hosted_row('Ubuntu 28.04', 'ubuntu-28.04', ['beta'])])
        plan = Night(self, images=images).plan()
        self.assertEqual({new for _, _, new in pairs(plan)}, {'ubuntu-26.04'})
        self.assertTrue(any('`ubuntu-28.04` (`beta`)' in note for note in plan.notes), plan.notes)


class ClosedPullRequestTests(unittest.TestCase):
    IOS_PIN = 'apple-label:.github/workflows/device-tests.yml:device_tests_ios'
    CATALYST_PIN = 'apple-label:.github/workflows/device-tests.yml:device_tests_maccatalyst'
    PAIR_FOR_XCODE_28 = '11.0.102 with Xcode 28.0'

    def closed(self, *pin_and_new: Any) -> Dict[str, Any]:
        state = copy.deepcopy(NO_PULL_REQUEST)
        state['rejected'] = [{'pin': pin, 'new': new, 'pull_request': 7} for pin, new in pin_and_new]
        return state

    def closed_label_move(self) -> Dict[str, Any]:
        return self.closed((SET_PIN, self.PAIR_FOR_XCODE_28), (self.IOS_PIN, 'xcode-28'), (self.CATALYST_PIN, 'xcode-28'))

    def test_a_change_of_each_part_that_a_person_closed_is_left_out_with_a_note_naming_the_pull_request(self) -> None:
        parts = {
            'android': (dict(android=android_with_37_3()), [(ANDROID_PIN, '37.3')]),
            'xcode': (dict(software_lists=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')})),
                      [(SET_PIN, PAIR_AFTER)]),
            'images': (dict(images=todays_runner_images()), [(RUNNER_PIN_PREFIX + job, 'ubuntu-26.04') for job in UBUNTU_JOBS]),
        }
        for part, (inputs, closed) in parts.items():
            with self.subTest(part):
                # Arrange
                night = Night(self, **inputs)
                self.assertEqual([(change.pin, change.new) for change in night.plan().safe_changes], closed)

                # Act
                plan = night.plan(self.closed(*closed))

                # Assert
                self.assertEqual((plan.safe_changes, plan.pull_request_action), ([], NOTHING))
                left_out = [note for note in plan.notes if note.startswith('Left out')]
                self.assertEqual(len(left_out), len(closed), plan.notes)
                self.assertTrue(all('#7' in note and '`reopen-rejected`' in note for note in left_out), left_out)

    def test_a_newer_version_than_the_closed_one_comes_back(self) -> None:
        parts = {
            'android': (dict(android=android_json(TODAY_RELEASED | {'38.0'})), [(ANDROID_PIN, '37.3')]),
            'xcode': (dict(software_lists=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')})),
                      [(SET_PIN, '11.0.101.2 with Xcode 27.4')]),
            'images': (dict(images=todays_images_with([github_hosted_row('Ubuntu 28.04', 'ubuntu-28.04')])),
                       [(RUNNER_PIN_PREFIX + job, 'ubuntu-26.04') for job in UBUNTU_JOBS]),
        }
        for part, (inputs, closed) in parts.items():
            with self.subTest(part):
                # Act
                plan = Night(self, **inputs).plan(self.closed(*closed))

                # Assert
                self.assertTrue(plan.safe_changes)
                self.assertEqual([note for note in plan.notes if note.startswith('Left out')], [])

    def test_each_runner_move_stands_on_its_own(self) -> None:
        # Arrange
        build_job, runtime_job = UBUNTU_JOBS[1], UBUNTU_JOBS[0]

        # Act
        plan = Night(self, images=todays_runner_images()).plan(self.closed((RUNNER_PIN_PREFIX + build_job, 'ubuntu-26.04')))

        # Assert
        self.assertEqual([change.pin for change in plan.safe_changes], [RUNNER_PIN_PREFIX + runtime_job])

    def test_a_closed_label_move_takes_its_pair_with_it_and_reopen_rejected_brings_both_back(self) -> None:
        # Arrange
        night = label_move_night(self)

        # Act
        closed = night.plan(self.closed_label_move())
        reopened = night.plan(self.closed_label_move(), reopen_rejected=True)

        # Assert
        self.assertEqual((closed.safe_changes, closed.pull_request_action), ([], NOTHING))
        self.assertEqual(len(reopened.safe_changes), 3)

    def test_a_closed_label_move_comes_back_with_a_newer_pair(self) -> None:
        # Arrange
        closed = self.closed((SET_PIN, '11.0.101.9 with Xcode 28.0'), (self.IOS_PIN, 'xcode-28'), (self.CATALYST_PIN, 'xcode-28'))

        # Act
        plan = label_move_night(self).plan(closed)

        # Assert
        self.assertEqual([change.pin for change in plan.safe_changes], [SET_PIN, self.IOS_PIN, self.CATALYST_PIN])

    def test_a_closed_pair_stays_out_even_when_a_later_pull_request_listed_the_label_with_another_pair(self) -> None:
        # Arrange
        def pull_request(number: int, pair: str, closed_by_the_bot: bool) -> Dict[str, Any]:
            changes = [SafeChange('xcode', kind, 'f', 1, 'old', new, pin, '', '') for kind, pin, new in (
                ('set-workload-set-and-xcode', SET_PIN, pair), ('replace-runner-label', self.IOS_PIN, 'xcode-28'),
                ('replace-runner-label', self.CATALYST_PIN, 'xcode-28'))]
            body = [markers.PULL_REQUEST_MARKER, markers.change_list_marker(changes)]
            return {'number': number, 'state': 'closed', 'merged_at': None,
                    'body': '\n'.join(body + ([markers.CLOSED_BY_BOT_MARKER] if closed_by_the_bot else []))}

        rejected = bump_pull_request._find_rejected_changes(
            [], [pull_request(7, self.PAIR_FOR_XCODE_28, False), pull_request(8, '11.0.103 with Xcode 28.1', True)])
        self.assertEqual([item['pin'] for item in rejected], [SET_PIN])

        # Act
        plan = label_move_night(self).plan(dict(NO_PULL_REQUEST, rejected=rejected))

        # Assert
        self.assertEqual((plan.safe_changes, plan.pull_request_action), ([], NOTHING))


def label_move_night(test: unittest.TestCase, **inputs: Any) -> Night:
    return Night(test, **dict({
        'required': required_xcode_with_a_set_for_xcode_28(),
        'images': todays_runner_images(with_xcode_28=True, with_ubuntu_26_04=False),
        'software_lists': listings(**{'xcode-28': xcode_28_listing()}),
        'labels_to_inspect': ['xcode-27', 'xcode-28'],
    }, **inputs))


class AppleLabelMovePlanTests(unittest.TestCase):
    def test_a_newer_xcode_image_becomes_one_pull_request_with_the_pair_and_both_labels(self) -> None:
        # Arrange
        night = label_move_night(self)

        # Act
        plan = night.plan()
        write_plan_files(plan, night.repo, night.out)

        # Assert
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual([(change.kind, change.new) for change in plan.safe_changes], [
            ('set-workload-set-and-xcode', '11.0.102 with Xcode 28.0'), ('replace-runner-label', 'xcode-28'),
            ('replace-runner-label', 'xcode-28')])
        self.assertEqual(plan.title, '%s: workload set 11.0.102 with Xcode 28.0, xcode-28 runners' % pull_request_text.TITLE_START)
        patch_path = os.path.join(night.out, 'changes.patch')
        patch = read_file(patch_path)
        self.assertEqual(patch.count('\n+        runs-on: xcode-28'), 2)
        self.assertIn('\n+DeviceTests_Xcode_Version=28.0', patch)
        self.assertFalse(os.path.exists(os.path.join(night.out, 'patches')))
        if not GIT_IS_MISSING:
            result = night.git_apply_check(patch_path)
            self.assertEqual(result.returncode, 0, result.stderr)
        head = apply_changes_to_texts(night.base_texts(), plan.safe_changes)
        self.assertEqual(validate_changes(night.base_texts(), head), [])

    def test_a_preview_image_is_not_taken(self) -> None:
        # Arrange
        images = todays_runner_images(with_xcode_28=True, with_ubuntu_26_04=False)
        images['rows'][0]['badges'] = ['preview']

        # Act
        plan = label_move_night(self, images=images).plan()

        # Assert
        self.assertEqual((plan.safe_changes, plan.pull_request_action), ([], NOTHING))
        self.assertIn("The runner images README lists `xcode-28` (`preview`), so the bot doesn't move the Apple jobs to it: it "
                      'moves only to GA labels.', plan.notes)

    def test_while_the_new_image_rolls_out_the_open_pull_request_stays_as_it_is(self) -> None:
        # Arrange
        images = todays_runner_images(with_xcode_28=True, with_ubuntu_26_04=False)
        images['rollout_states']['xcode-28-arm64'] = rollout_state('20270501.0001', 'Deploying to 20270601.0100')

        # Act
        plan = label_move_night(self, images=images).plan(open_pull_request([]))

        # Assert
        self.assertEqual((plan.safe_changes, plan.pull_request_action), ([], LEAVE_ALONE))


def images_with_a_deprecated_xcode_27() -> Dict[str, Any]:
    images = todays_runner_images(with_xcode_28=True, with_ubuntu_26_04=False)
    for row in images['rows']:
        if 'xcode-27' in row['labels']:
            row['badges'] = ['deprecated']
    return images


class ItemsThatTheAppleMoveFixesTests(unittest.TestCase):
    """The pinned Xcode is no longer on the old image, and the README marks that image as deprecated."""
    ITEMS = ['xcode-missing-on-image:xcode-27:27.2', 'runner-label-deprecated:xcode-27']
    MOVE = [listed_change('xcode', 'set-workload-set-and-xcode', '.github/workflows/shared.env', SET_PIN, PAIR_BEFORE,
                          ClosedPullRequestTests.PAIR_FOR_XCODE_28)] + [
        listed_change('xcode', 'replace-runner-label', '.github/workflows/device-tests.yml', pin, 'xcode-27', 'xcode-28')
        for pin in (ClosedPullRequestTests.IOS_PIN, ClosedPullRequestTests.CATALYST_PIN)]

    def night(self) -> Night:
        old_image = listing('xcode-27-20261104')
        old_image['xcode_apps'] = [app for app in old_image['xcode_apps'] if app['version'] != '27.2']
        return label_move_night(self, images=images_with_a_deprecated_xcode_27(),
                                software_lists=listings(**{'xcode-27': old_image, 'xcode-28': xcode_28_listing()}))

    def test_a_planned_move_leaves_no_item(self) -> None:
        # Act
        plan = self.night().plan()

        # Assert
        self.assertEqual(len(plan.safe_changes), 3)
        self.assertEqual(plan.things_to_check, [])

    def test_a_move_that_a_person_closed_keeps_the_items_and_says_how_to_bring_it_back(self) -> None:
        # Arrange
        rejected = [{'pin': change['pin'], 'new': change['new'], 'pull_request': 7} for change in self.MOVE]

        # Act
        plan = self.night().plan(dict(NO_PULL_REQUEST, rejected=rejected))

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(sorted(keys(plan.things_to_check)), sorted(self.ITEMS))
        missing_xcode = next(thing for thing in plan.things_to_check if thing.key == self.ITEMS[0])
        self.assertIn("The move of the Apple jobs to `xcode-28` fixes that, but it isn't in tonight's pull request: a person closed "
                      'the one that held it (run the workflow with `reopen-rejected` to bring it back)', missing_xcode.text)

    def test_a_pull_request_with_a_person_commit_fixes_the_items_only_when_it_holds_the_move(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        for name, held, items in (('holds the move', self.MOVE, []), ('holds another change', [], self.ITEMS)):
            with self.subTest(name):
                # Act
                plan = self.night().plan(open_pull_request(held, person_commits=[person_commit]))

                # Assert
                self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
                self.assertEqual(sorted(keys(plan.things_to_check)), sorted(items))

    def test_a_newer_pair_for_the_same_image_does_not_fix_a_deprecated_label(self) -> None:
        # Arrange
        images = images_with_a_deprecated_xcode_27()
        images['rows'] = [row for row in images['rows'] if 'xcode-28' not in row['labels']]
        night = Night(self, images=images,
                      software_lists=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')}))

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(pairs(plan), [(SET_PIN, PAIR_BEFORE, PAIR_AFTER)])
        self.assertEqual(keys(plan.things_to_check), ['runner-label-deprecated:xcode-27'])


class ActionTests(unittest.TestCase):
    def test_open_or_update_when_safe_changes_remain(self) -> None:
        plan = Night(self, android=android_with_37_3()).plan(open_pull_request([]))
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(plan.open_pull_request, 5)

    def test_close_when_no_safe_changes_remain_and_a_pull_request_is_open(self) -> None:
        plan = Night(self).plan(open_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))
        self.assertEqual(plan.pull_request_action, CLOSE)
        self.assertEqual(plan.open_pull_request, 5)

    def test_nothing_when_no_safe_changes_remain_and_no_pull_request_is_open(self) -> None:
        self.assertEqual(Night(self).plan().pull_request_action, NOTHING)

    def test_leave_alone_when_a_person_committed_to_the_pull_request(self) -> None:
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        thing = {'key': 'pull-request-has-a-person-commit:5', 'text': 'the bot no longer updates #5'}
        state = open_pull_request([], person_commits=[person_commit], things_to_check=[thing])
        plan = Night(self, android=android_with_37_3()).plan(state)
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(plan.safe_changes, [])
        self.assertIn('pull-request-has-a-person-commit:5', keys(plan.things_to_check))
        self.assertTrue(any('pushed nothing' in note for note in plan.notes), plan.notes)

    def test_the_pull_request_items_join_the_things_to_check_once(self) -> None:
        thing = {'key': 'pull-request-checks-failed:5', 'text': 'checks failed'}
        state = open_pull_request([], things_to_check=[thing, thing])
        plan = Night(self).plan(state)
        self.assertEqual(keys(plan.things_to_check).count('pull-request-checks-failed:5'), 1)


class FailedChecksItemTests(unittest.TestCase):
    CHECKS_FAILED = {'key': 'pull-request-checks-failed:5', 'text': 'checks failed'}

    def failing_pull_request(self, change_list: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
        return open_pull_request(change_list, things_to_check=[self.CHECKS_FAILED], **extra)

    def test_the_item_is_dropped_when_tonights_changes_replace_those_of_the_failing_pull_request(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3())

        # Act
        plan = night.plan(self.failing_pull_request([XCODE_27_3_IN_THE_PULL_REQUEST]))

        # Assert
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(pairs(plan), [(ANDROID_PIN, '37.2', '37.3')])
        self.assertEqual(keys(plan.things_to_check), [])

    def test_the_item_is_dropped_when_the_bot_closes_the_failing_pull_request_because_nothing_is_left_to_change(self) -> None:
        # Act
        plan = Night(self).plan(self.failing_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))

        # Assert
        self.assertEqual(plan.pull_request_action, CLOSE)
        self.assertEqual(keys(plan.things_to_check), [])

    def test_the_item_comes_back_the_next_night_when_the_new_changes_fail_too(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3())

        # Act
        plan = night.plan(self.failing_pull_request([ANDROID_37_3_IN_THE_PULL_REQUEST]))

        # Assert
        self.assertEqual(plan.pull_request_action, OPEN_OR_UPDATE)
        self.assertEqual(keys(plan.things_to_check), ['pull-request-checks-failed:5'])

    def test_the_item_stays_when_a_person_commit_stops_the_bot_from_replacing_the_pull_request(self) -> None:
        # Arrange
        person_commit = {'sha': 'a' * 40, 'login': 'someone', 'subject': 'fix typo'}
        night = Night(self, android=android_with_37_3())

        # Act
        plan = night.plan(self.failing_pull_request([XCODE_27_3_IN_THE_PULL_REQUEST], person_commits=[person_commit]))

        # Assert
        self.assertEqual(plan.pull_request_action, LEAVE_ALONE)
        self.assertEqual(keys(plan.things_to_check), ['pull-request-checks-failed:5'])


class PartsThatAreOffTests(unittest.TestCase):
    ANDROID_NEED = (' device_tests_android_runtime,', '')
    MAC_CATALYST_NEED = (' device_tests_maccatalyst,', '')
    NO_APPLE_JOBS = (('    device_tests_ios:\n', '    other_ios:\n'), ('    device_tests_maccatalyst:\n', '    other_catalyst:\n'),
                     (' device_tests_ios, device_tests_maccatalyst,', ' other_ios, other_catalyst,'))

    def test_an_android_job_that_device_tests_does_not_need_turns_android_off_and_the_issue_says_why(self) -> None:
        # Arrange
        night = Night(self, android=android_with_37_3())
        night.edit_device_tests(*self.ANDROID_NEED)

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.families['android'],
                         {'state': 'off', 'reason': "CI can't judge a change to the job `device_tests_android_runtime`, because `device_tests` doesn't need it"})
        self.assertIn('No Android updates: %s.' % plan.families['android']['reason'], plan.notes)
        self.assertEqual(keys(plan.things_to_check), ['job-not-judged:device_tests_android_runtime'])
        self.assertEqual(plan.things_to_check[0].text,
                         "CI can't judge a change to the job `device_tests_android_runtime`, because `device_tests` doesn't need it. "
                         'Until you change that, the bot makes no Android updates.')

    def test_a_part_that_is_off_closes_the_pull_request_that_holds_only_its_change(self) -> None:
        for need, change in ((self.ANDROID_NEED, ANDROID_37_3_IN_THE_PULL_REQUEST),
                             (self.MAC_CATALYST_NEED, XCODE_27_3_IN_THE_PULL_REQUEST)):
            with self.subTest(change['family']):
                # Arrange
                night = Night(self)
                night.edit_device_tests(*need)

                # Act
                plan = night.plan(open_pull_request([change]))

                # Assert
                self.assertEqual(plan.safe_changes, [])
                self.assertEqual(plan.pull_request_action, CLOSE)
                self.assertEqual(plan.families[change['family']]['state'], 'off')

    def test_one_apple_job_outside_needs_turns_xcode_off(self) -> None:
        # Arrange
        night = Night(self, software_lists=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')}))
        night.edit_device_tests(*self.MAC_CATALYST_NEED)

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.families['xcode']['state'], 'off')
        self.assertEqual(keys(plan.things_to_check), ['job-not-judged:device_tests_maccatalyst'])
        self.assertIn('makes no Xcode or workload set updates', plan.things_to_check[0].text)

    def test_an_apple_job_that_can_be_skipped_turns_xcode_off_and_the_issue_says_why(self) -> None:
        # Arrange
        night = Night(self, software_lists=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')}))
        night.edit_device_tests('    device_tests_ios:\n', "    device_tests_ios:\n        if: github.event_name == 'push'\n")

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.safe_changes, [])
        self.assertEqual(plan.families['xcode']['state'], 'off')
        self.assertEqual([(thing.key, thing.text) for thing in plan.things_to_check], [(
            'job-not-judged:device_tests_ios',
            "CI can't judge a change to the job `device_tests_ios`, because it has an `if`, and `device_tests` passes when a job is "
            'skipped. Until you change that, the bot makes no Xcode or workload set updates.')])

    def test_without_apple_jobs_xcode_is_off_and_nothing_about_it_is_a_problem(self) -> None:
        # Arrange
        night = Night(self, required={'status': 'error', 'error': 'nuget is down'}, software_lists={'none': {}})
        for old, new in self.NO_APPLE_JOBS:
            night.edit_device_tests(old, new)

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.families['xcode']['state'], 'off')
        self.assertIn('No Xcode or workload set updates: the workflow has no job device_tests_ios or device_tests_maccatalyst.',
                      plan.notes)
        self.assertEqual((plan.source_problems, plan.things_to_check), ([], []))

    def test_without_an_android_job_a_broken_android_index_is_no_problem(self) -> None:
        # Arrange
        night = Night(self, android={'status': 'error', 'error': 'gone'})
        night.edit_device_tests('    device_tests_android_runtime:\n', '    other_android:\n')
        night.edit_device_tests(' device_tests_android_runtime,', ' other_android,')

        # Act
        plan = night.plan()

        # Assert
        self.assertEqual(plan.families['android'], {'state': 'off', 'reason': 'the workflow has no job device_tests_android_runtime'})
        self.assertEqual(plan.source_problems, [])

    def test_without_a_windows_job_the_run_summary_says_that_no_windows_label_moves(self) -> None:
        # Arrange
        night = Night(self)
        night.edit_device_tests('    device_tests_windows:\n', '    other_desktop:\n')
        night.edit_device_tests('device_tests_windows ]', 'other_desktop ]')
        night.edit_device_tests('runs-on: windows-2025', 'runs-on: ubuntu-latest')

        # Act
        plan = night.plan()

        # Assert
        self.assertIn('No Windows runner label updates: the workflow has no job device_tests_windows.', plan.notes)
        self.assertEqual(plan.things_to_check, [])

    def test_a_windows_job_of_the_repos_own_still_moves_so_nothing_says_that_windows_is_off(self) -> None:
        # Arrange
        night = Night(self, images=todays_images_with([github_hosted_row('Windows Server 2028', 'windows-2028')]))
        night.edit_device_tests('    device_tests_windows:\n', '    other_desktop:\n')
        night.edit_device_tests('device_tests_windows ]', 'other_desktop ]')

        # Act
        plan = night.plan()

        # Assert
        self.assertIn((RUNNER_PIN_PREFIX + 'other_desktop', 'windows-2025', 'windows-2028'), pairs(plan))
        self.assertEqual([note for note in plan.notes if note.startswith('No ')], [])

    def test_a_windows_job_outside_needs_is_not_moved_and_the_issue_says_why(self) -> None:
        # Arrange
        night = Night(self, images=todays_images_with([github_hosted_row('Windows Server 2028', 'windows-2028')]))
        night.edit_device_tests(', device_tests_windows ]', ' ]')

        # Act
        plan = night.plan()

        # Assert
        self.assertNotIn('windows-2028', [change.new for change in plan.safe_changes])
        self.assertEqual(keys(plan.things_to_check), ['job-not-judged:device_tests_windows'])
        self.assertIn("doesn't move its runner label", plan.things_to_check[0].text)


class WritePlanFilesTests(unittest.TestCase):
    def test_every_file_is_written_and_a_source_problem_is_reported_in_the_outputs(self) -> None:
        night = Night(self, android={'status': 'error', 'error': 'gone'})
        plan = night.plan()
        outputs = write_plan_files(plan, night.repo, night.out)
        self.assertEqual(outputs['has-source-problems'], 'true')
        self.assertEqual(outputs['pull-request-action'], NOTHING)
        for name in ('plan.json', 'changes.patch', 'pull-request-body.md', 'commit-message.txt', 'title.txt', 'summary.md'):
            self.assertTrue(os.path.exists(os.path.join(night.out, name)), name)
        self.assertEqual(read_file(os.path.join(night.out, 'changes.patch')), '')
        written = json.loads(read_file(os.path.join(night.out, 'plan.json')))
        self.assertEqual(Plan.from_json(written), plan)

    def test_the_run_summary_lists_every_part_of_the_plan(self) -> None:
        night = Night(self, android=android_with_37_3(), images=todays_runner_images())
        plan = night.plan()
        write_plan_files(plan, night.repo, night.out)
        summary = read_file(os.path.join(night.out, 'summary.md'))
        for text in ('Pull request action: `open-or-update`', '| android | planned |',
                     '| `Runner of job device_tests_android_build` | `device-tests.yml` | `ubuntu-24.04` | `ubuntu-26.04` |',
                     '<details><summary>changes.patch</summary>', '<details><summary>Pull request body</summary>'):
            self.assertIn(text, summary)

    def test_no_text_uses_the_banned_jargon_word(self) -> None:
        night = Night(self, android=android_with_37_3())
        write_plan_files(night.plan(), night.repo, night.out)
        for name in os.listdir(night.out):
            path = os.path.join(night.out, name)
            if os.path.isfile(path):
                self.assertNotIn(BANNED_JARGON_WORD, read_file(path).lower(), name)


if __name__ == '__main__':
    unittest.main()
