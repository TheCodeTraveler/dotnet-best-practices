from __future__ import annotations

import copy
import functools
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from newest_xcode_and_os import issue_for_a_person, macos_runner_image, xcode_changes
from newest_xcode_and_os.data_types import FamilyPlan, PinnedVersions
from newest_xcode_and_os.pinned_versions import read_pinned_versions_from_texts
from newest_xcode_and_os.required_xcode import DOTNET_RELEASES_INDEX, read_required_xcode
from newest_xcode_and_os.version_numbers import is_dotted_number, numeric_key, parse_workload_set_band

from .helpers import FakeDownloader, fixture
from .test_macos_runner_image import make_applications_folder
from .test_required_xcode import downloads_for_band_11, pinned_with

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
THE_NIGHT_OF_THE_RELEASE_CANDIDATE = datetime(2026, 12, 18, 2, 17, tzinfo=timezone.utc)
SET_KEY = 'DeviceTests_WorkloadSet_Version'
XCODE_KEY = 'DeviceTests_Xcode_Version'


def repo_text(name: str) -> str:
    return fixture('repo/' + name).decode('utf-8')


def pinned_versions(apple_label: str = 'xcode-27', xcode: str = '27.2', pinned_set: str = '11.0.101.1',
                    device_tests: Optional[str] = None) -> PinnedVersions:
    device_tests = (device_tests or repo_text('device-tests.yml')).replace('runs-on: xcode-27', 'runs-on: ' + apple_label)
    shared_env = (repo_text('shared.env').replace(XCODE_KEY + '=27.2', XCODE_KEY + '=' + xcode)
                  .replace(SET_KEY + '=11.0.101.1', SET_KEY + '=' + pinned_set))
    return read_pinned_versions_from_texts(device_tests, shared_env)


def listing(name: str) -> Dict[str, Any]:
    return json.loads(fixture('macos-runner-image/' + name + '.json').decode('utf-8'))


def app(folder: str, version: str, license_type: Optional[str] = 'Release', symlinks: Optional[List[str]] = None) -> Dict[str, Any]:
    return {'folder': folder, 'version': version, 'build': '0', 'license_type': license_type, 'symlinks': symlinks or []}


def rollout_state(label: str, message: str = 'Deployed') -> Dict[str, Any]:
    return {'deployed_build': label, 'message': message,
            'deploying_to': message[len('Deploying to '):] if message.startswith('Deploying to ') else None}


def readme_row(name: str, labels: List[str], key: str) -> Dict[str, Any]:
    return {'name': name, 'arch': 'arm64', 'labels': labels, 'badges': [], 'rollout_state_key': key}


def runner_images(with_xcode_28: bool = False, states: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    rows = [readme_row('Xcode 27', ['xcode-27'], 'xcode-27-arm64'),
            readme_row('macOS 26 Arm64', ['macos-26'], 'macos-26-arm64'),
            readme_row('macOS 15 Arm64', ['macos-15'], 'macos-15-arm64')]
    rollout_states = {
        'xcode-27-arm64': rollout_state('20261104.0337', 'Deploying to 20261119.0378'),
        'macos-26-arm64': rollout_state('20261117.0516'),
        'macos-15-arm64': rollout_state('20261118.0550'),
    }
    if with_xcode_28:
        rows.insert(0, readme_row('Xcode 28', ['xcode-28'], 'xcode-28-arm64'))
        rollout_states['xcode-28-arm64'] = rollout_state('20270601.0100')
    rollout_states.update(states or {})
    return {'status': 'ok', 'rows': rows, 'rollout_states': rollout_states, 'rollout_states_error': None}


def xcode_28_listing() -> Dict[str, Any]:
    return {'status': 'ok', 'label': 'xcode-28', 'image': {'name': 'xcode-28-arm64', 'version': '20270601.0100.1'},
            'xcode_apps': [app('Xcode_28.app', '28.0', symlinks=['Xcode.app'])]}


def listings(**overrides: Any) -> Dict[str, Any]:
    result = {'xcode-27': listing('xcode-27-20261104'), 'macos-26': listing('macos-26'), 'macos-15': listing('macos-15')}
    result.update(overrides)
    return result


@functools.lru_cache(maxsize=None)
def _read_real_workload_sets() -> str:
    downloader = FakeDownloader(dict(downloads_for_band_11(), **{DOTNET_RELEASES_INDEX: fixture('xcode/releases-index.json')}))
    result = read_required_xcode(downloader, pinned_with('11.0.100'))
    return json.dumps(result['bands']['11.0.100']['sets'])


def real_workload_sets() -> List[Dict[str, Any]]:
    """The five sets of band 11.0.100 that the reader finds in the saved NuGet answers of the night of 2026-12-17."""
    return json.loads(_read_real_workload_sets())


def workload_set(version: str, xcode: str, published: str = '2026-11-01T00:00:00+00:00', maccatalyst_xcode: Optional[str] = None,
                 listed: bool = True) -> Dict[str, Any]:
    ios = {'manifest': 'manifest', 'band': parse_workload_set_band(version), 'xcode': xcode}
    return {'set_version': version, 'set_package_version': version, 'published': published, 'listed': listed, 'status': 'ok',
            'ios': ios, 'maccatalyst': dict(ios, xcode=maccatalyst_xcode or xcode)}


def sort_key_of_set(version: str) -> Any:
    return numeric_key(version) if is_dotted_number(version) else (0,)


def required_xcode(sets: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What the reader gives the planner: the sets of each band, newest first. Without arguments, the real sets of 12/17."""
    bands: Dict[str, Any] = {}
    for entry in sorted(sets if sets is not None else real_workload_sets(), key=lambda entry: sort_key_of_set(entry['set_version']),
                        reverse=True):
        band = parse_workload_set_band(entry['set_version'])
        bands.setdefault(band, {'status': 'ok', 'band': band, 'sets': []})['sets'].append(entry)
    return {'status': 'ok', 'bands': bands}


def required_xcode_with(*extra_sets: Dict[str, Any]) -> Dict[str, Any]:
    return required_xcode(real_workload_sets() + list(extra_sets))


def required_xcode_with_a_set_for_xcode_28() -> Dict[str, Any]:
    return required_xcode_with(workload_set('11.0.102', '28.0'))


def ready_images(build: str) -> Dict[str, Any]:
    return runner_images(states={'xcode-27-arm64': rollout_state(build)})


def release_candidate_night_listings() -> Dict[str, Any]:
    return listings(**{'xcode-27': listing('xcode-27-20261216')})


def branch_rules() -> Dict[str, Any]:
    rules = json.loads(fixture('github/rules-branches-main.json').decode('utf-8'))
    checks = []
    for rule in rules:
        if rule['type'] == 'required_status_checks':
            checks = [check['context'] for check in rule['parameters']['required_status_checks']]
    return {'status': 'ok', 'base': 'main', 'required_checks': checks, 'require_last_push_approval': True,
            'required_approving_review_count': 1}


def with_ga_xcode(source: Dict[str, Any], version: str) -> Dict[str, Any]:
    changed = copy.deepcopy(source)
    folder = 'Xcode_%s.app' % version
    changed['xcode_apps'].append(app(folder, version, symlinks=['Xcode_%s.0.app' % version]))
    return changed


def plan(pinned: Optional[PinnedVersions] = None, required: Optional[Dict[str, Any]] = None,
         the_listings: Optional[Dict[str, Any]] = None, images: Optional[Dict[str, Any]] = None,
         rules: Optional[Dict[str, Any]] = None, now: datetime = NOW) -> FamilyPlan:
    return xcode_changes.plan_xcode_changes(
        pinned or pinned_versions(), required or required_xcode(), the_listings or listings(),
        images or runner_images(), rules or branch_rules(), now)


def change_pairs(family_plan: FamilyPlan) -> List[Any]:
    return [(change.pin, change.old, change.new) for change in family_plan.safe_changes]


class GaRuleTests(unittest.TestCase):
    def test_ga_versions_of_the_real_apps_folder(self) -> None:
        with tempfile.TemporaryDirectory() as applications:
            make_applications_folder(applications)
            apps = macos_runner_image.list_xcode_apps(applications)
        self.assertEqual(xcode_changes.ga_xcode_versions({'xcode_apps': apps}), {'27.0', '27.1', '27.2'})

    def test_a_ga_named_folder_without_a_license_file_is_not_ga(self) -> None:
        listing_without_license = {'xcode_apps': [app('Xcode_27.3.app', '27.3', license_type=None)]}
        self.assertEqual(xcode_changes.ga_xcode_versions(listing_without_license), set())

    def test_a_beta_license_type_is_not_ga_in_any_case(self) -> None:
        for license_type in ('Beta', 'beta', 'Developer Beta'):
            with self.subTest(license_type=license_type):
                self.assertEqual(xcode_changes.ga_xcode_versions(
                    {'xcode_apps': [app('Xcode_27.3.app', '27.3', license_type=license_type)]}), set())

    def test_beta_and_release_candidate_folder_names_are_not_ga_even_with_a_release_license(self) -> None:
        apps = [app('Xcode_27.3_beta.app', '27.3', 'Release'), app('Xcode_27.2_Release_Candidate.app', '27.2', 'GM'),
                app('Xcode_27.2_beta_2.app', '27.2', 'Release'), app('Xcode.app', '27.1', 'Release')]
        self.assertEqual(xcode_changes.ga_xcode_versions({'xcode_apps': apps}), set())

    def test_the_version_comes_from_the_plist_not_the_folder_name(self) -> None:
        self.assertEqual(xcode_changes.ga_xcode_versions({'xcode_apps': [
            app('Xcode_26.4.1.app', '26.4.1'), app('Xcode_27.app', '27.0')]}), {'26.4', '27.0'})

    def test_the_real_readme_fixtures(self) -> None:
        self.assertEqual(xcode_changes.ga_xcode_versions(listing('xcode-27-20261104')), {'27.0', '27.1', '27.2'})
        self.assertEqual(xcode_changes.ga_xcode_versions(listing('xcode-27-20261119')), {'27.0', '27.1', '27.2'})
        self.assertIn('26.6', xcode_changes.ga_xcode_versions(listing('macos-26')))
        self.assertIn('16.4', xcode_changes.ga_xcode_versions(listing('macos-15')))


class RolloutReadyTests(unittest.TestCase):
    def test_the_deployed_build_is_ready_while_a_newer_build_is_deploying(self) -> None:
        ready, reason = xcode_changes.rollout_ready(listing('xcode-27-20261104'), runner_images()['rollout_states'])
        self.assertTrue(ready, reason)

    def test_a_listing_on_the_build_that_is_still_deploying_is_not_ready(self) -> None:
        ready, reason = xcode_changes.rollout_ready(listing('xcode-27-20261119'), runner_images()['rollout_states'])
        self.assertFalse(ready)
        self.assertIn('20261119.0378', reason)

    def test_a_listing_on_an_older_build_is_not_ready(self) -> None:
        states = {'xcode-27-arm64': rollout_state('20261119.0378')}
        self.assertFalse(xcode_changes.rollout_ready(listing('xcode-27-20261104'), states)[0])

    def test_the_listing_on_the_new_build_is_ready_once_it_is_deployed(self) -> None:
        states = {'xcode-27-arm64': rollout_state('20261119.0378')}
        self.assertTrue(xcode_changes.rollout_ready(listing('xcode-27-20261119'), states)[0])

    def test_a_missing_state_is_not_ready(self) -> None:
        ready, reason = xcode_changes.rollout_ready(listing('xcode-27-20261104'), {'xcode-27-arm64': None})
        self.assertFalse(ready)
        self.assertIn('unknown', reason)

    def test_the_state_may_be_given_as_json(self) -> None:
        states = {'macos-26-arm64': {'deployed_build': '20261117.0516', 'message': 'Deployed', 'deploying_to': None}}
        self.assertTrue(xcode_changes.rollout_ready(listing('macos-26'), states)[0])


RC_NIGHT_BUILD = '20261216.0451'
SET_LINE = 6


def pair_change(old: str, new: str) -> Any:
    return ('env:' + SET_KEY, old, new)


class TodayTests(unittest.TestCase):
    def test_today_needs_no_change_and_reports_nothing(self) -> None:
        # Act
        result = plan()

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(result.changes_for_a_person, [])
        self.assertEqual(result.things_to_check, [])
        self.assertEqual(result.source_problems, [])
        self.assertEqual(result.deferred, [])

    def test_today_needs_nothing_even_when_the_rollout_state_is_unknown(self) -> None:
        # Act
        result = plan(images=runner_images(states={'xcode-27-arm64': None}))

        # Assert
        self.assertEqual(result.things_to_check, [])
        self.assertEqual(result.deferred, [])


class TheNightOfTheReleaseCandidateTests(unittest.TestCase):
    """On 2026-12-17 the newest workload set needed Xcode 27.3, which xcode-27 had only as a release candidate."""

    def plan_the_night(self, the_listings: Optional[Dict[str, Any]] = None, **extra: Any) -> FamilyPlan:
        return plan(required=extra.pop('required', None), the_listings=the_listings or release_candidate_night_listings(),
                    images=ready_images(RC_NIGHT_BUILD), now=THE_NIGHT_OF_THE_RELEASE_CANDIDATE, **extra)

    def test_nothing_changes_and_no_item_is_raised_while_the_xcode_is_only_a_release_candidate(self) -> None:
        # Act
        result = self.plan_the_night()

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(result.changes_for_a_person, [])
        self.assertEqual(result.things_to_check, [])
        self.assertEqual(result.source_problems, [])
        self.assertEqual(result.deferred, [])

    def test_the_run_summary_names_the_newer_set_and_the_release_candidate_folder(self) -> None:
        # Act
        result = self.plan_the_night()

        # Assert
        self.assertEqual(result.notes, [
            "CI stays on workload set `11.0.101.1` with Xcode 27.2. The newer set `11.0.101.2` needs Xcode 27.3, which "
            "`xcode-27` doesn't have as a GA release. Seen only as a beta or release candidate: "
            "`Xcode_27.3_Release_Candidate.app` on `xcode-27`. The bot moves to it when a GA Xcode 27.3 is on the image."])

    def test_the_pin_moves_to_the_new_set_with_its_xcode_once_a_ga_folder_is_on_the_image(self) -> None:
        # Arrange
        with_a_ga_folder = with_ga_xcode(listing('xcode-27-20261216'), '27.3')

        # Act
        result = self.plan_the_night(listings(**{'xcode-27': with_a_ga_folder}))

        # Assert
        self.assertEqual(change_pairs(result), [
            pair_change('11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3')])
        change = result.safe_changes[0]
        self.assertEqual((change.family, change.kind, change.file, change.line, change.inserted_lines),
                         ('xcode', 'set-workload-set-and-xcode', '.github/workflows/shared.env', SET_LINE, []))
        self.assertEqual(change.description, 'Use workload set 11.0.101.2 with Xcode 27.3')
        self.assertEqual(change.source, 'workload-sets:11.0.101.2+macos-runner-image:xcode-27@20261216.0451.1')
        self.assertEqual((result.things_to_check, result.deferred), ([], []))

class SetChangeTests(unittest.TestCase):
    def test_a_set_that_keeps_its_xcode_moves_while_the_image_rolls_out(self) -> None:
        # Arrange
        rolling_out = listing('xcode-27-20261119')

        # Act
        result = plan(pinned=pinned_versions(pinned_set='11.0.101'), the_listings=listings(**{'xcode-27': rolling_out}))

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101 with Xcode 27.2', '11.0.101.1 with Xcode 27.2')])
        self.assertEqual(result.deferred, [])

    def test_a_set_that_keeps_its_xcode_still_goes_through_when_nothing_else_waits(self) -> None:
        # Act
        result = plan(pinned=pinned_versions(pinned_set='11.0.101'))

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101 with Xcode 27.2', '11.0.101.1 with Xcode 27.2')])
        self.assertEqual(result.deferred, [])

    def test_an_xcode_move_waits_while_the_image_rolls_out(self) -> None:
        # Arrange
        rolling_out_with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261119'), '27.3')

        # Act
        result = plan(the_listings=listings(**{'xcode-27': rolling_out_with_a_ga_xcode}))

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(len(result.deferred), 1)
        self.assertIn('rollout of `xcode-27-arm64` in progress', result.deferred[0])
        self.assertEqual(result.things_to_check, [])

    def test_an_xcode_move_goes_through_when_the_listing_is_on_the_deployed_build(self) -> None:
        # Arrange
        with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261104'), '27.3')

        # Act
        result = plan(the_listings=listings(**{'xcode-27': with_a_ga_xcode}))

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3')])
        self.assertEqual(result.deferred, [])

    def test_an_unknown_rollout_state_defers_and_says_so(self) -> None:
        # Arrange
        with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261104'), '27.3')

        # Act
        result = plan(the_listings=listings(**{'xcode-27': with_a_ga_xcode}),
                      images=runner_images(states={'xcode-27-arm64': None}))

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual([thing.key for thing in result.things_to_check], ['rollout-state-unknown:xcode-27-arm64'])
        self.assertTrue(result.deferred)

    def test_a_duplicated_apple_label_defers_the_xcode_change_with_a_note(self) -> None:
        # Arrange
        with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261104'), '27.3')
        images = dict(runner_images(), duplicate_labels=['xcode-27'])

        # Act
        result = plan(the_listings=listings(**{'xcode-27': with_a_ga_xcode}), images=images)

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(len(result.deferred), 1)
        self.assertIn('lists `xcode-27` twice', result.deferred[0])
        self.assertTrue(any('lists `xcode-27` twice' in note for note in result.notes), result.notes)

    def test_a_duplicated_apple_label_whose_first_row_is_another_image_names_no_unknown_rollout_state(self) -> None:
        # Arrange
        with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261104'), '27.3')
        rows_without_the_xcode_image = [row for row in runner_images()['rows'] if 'xcode-27' not in row['labels']]
        images = dict(runner_images(states={'xcode-27-arm64': None}), rows=rows_without_the_xcode_image,
                      duplicate_labels=['xcode-27'])

        # Act
        result = plan(the_listings=listings(**{'xcode-27': with_a_ga_xcode}), images=images)

        # Assert
        self.assertEqual([thing.key for thing in result.things_to_check], [])
        self.assertEqual(len(result.deferred), 1)
        self.assertIn('lists `xcode-27` twice', result.deferred[0])

    def test_a_duplicated_label_that_is_not_involved_defers_nothing(self) -> None:
        # Arrange
        with_a_ga_xcode = with_ga_xcode(listing('xcode-27-20261104'), '27.3')
        images = dict(runner_images(), duplicate_labels=['macos-15'])

        # Act
        result = plan(the_listings=listings(**{'xcode-27': with_a_ga_xcode}), images=images)

        # Assert
        self.assertEqual(len(result.safe_changes), 1)
        self.assertEqual(result.deferred, [])

    def test_an_xcode_that_is_only_a_beta_never_draws_a_set_to_it(self) -> None:
        # Arrange
        states = {'xcode-27-arm64': rollout_state('20261119.0378')}

        # Act
        result = plan(the_listings=listings(**{'xcode-27': listing('xcode-27-20261119')}), images=runner_images(states=states))

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(result.things_to_check, [])
        self.assertIn('`Xcode_27.3_beta.app` on `xcode-27`', result.notes[0])

    def test_a_set_whose_ios_and_mac_catalyst_xcodes_differ_is_skipped_with_a_note(self) -> None:
        # Arrange
        required = required_xcode_with(workload_set('11.0.101.3', '27.3', maccatalyst_xcode='27.2'))

        # Act
        result = plan(required=required)

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(result.things_to_check, [])
        self.assertTrue(any('`11.0.101.3` needs Xcode 27.3 for iOS but 27.2 for Mac Catalyst' in note for note in result.notes),
                        result.notes)

    def test_a_set_the_reader_could_not_read_is_skipped_with_a_note(self) -> None:
        # Arrange
        unreadable = dict(workload_set('11.0.101.3', '27.3'), status='error', ios=None, maccatalyst=None, published='not a date')

        # Act
        result = plan(required=required_xcode_with(unreadable))

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertTrue(any('`11.0.101.3` could not be read' in note for note in result.notes), result.notes)

    def test_a_hand_edited_xcode_is_repaired_to_the_xcode_of_its_set(self) -> None:
        # Arrange
        with_another_xcode = pinned_versions(xcode='27.1')

        # Act
        result = plan(pinned=with_another_xcode)

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.1', '11.0.101.1 with Xcode 27.2')])
        self.assertEqual(result.safe_changes[0].line, SET_LINE)

    def test_the_pin_follows_the_newest_set_into_a_newer_sdk_band(self) -> None:
        # Arrange
        required = required_xcode_with(workload_set('11.0.200', '27.2'))

        # Act
        result = plan(required=required)

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.2', '11.0.200 with Xcode 27.2')])

    def test_a_preview_pin_is_left_alone_with_a_note_and_nothing_is_asked_of_the_mac(self) -> None:
        # Arrange
        the_pinned = pinned_versions(pinned_set='12.0.100-preview.1.25555.1')

        # Act
        result = plan(pinned=the_pinned, required={'status': 'ok', 'bands': {}}, the_listings={'xcode-27': {'status': 'error'}})

        # Assert
        self.assertEqual((result.safe_changes, result.things_to_check, result.deferred, result.source_problems), ([], [], [], []))
        self.assertEqual(result.notes, [
            'The pinned workload set `12.0.100-preview.1.25555.1` is not a GA workload set version, so the bot leaves it to a person.'])

    def test_without_an_apple_job_to_update_nothing_is_planned_or_reported(self) -> None:
        # Arrange
        the_pinned = pinned_versions(device_tests=repo_text('device-tests.yml').replace(
            'device_tests_ios, device_tests_maccatalyst, ', ''))

        # Act
        result = plan(pinned=the_pinned, required={'status': 'error', 'error': 'nuget is down'}, the_listings={})

        # Assert
        self.assertEqual(result, FamilyPlan(family='xcode'))

    def test_a_pin_that_is_not_among_the_sets_the_bot_read_is_left_alone_with_a_note(self) -> None:
        # Act
        result = plan(pinned=pinned_versions(pinned_set='11.0.150'))

        # Assert
        self.assertEqual((result.safe_changes, result.things_to_check), ([], []))
        self.assertEqual(result.notes, [
            'The pinned workload set `11.0.150` is not among the workload sets the bot read, so the bot leaves it alone.'])

    def test_an_unreadable_pinned_set_is_left_alone_with_a_note(self) -> None:
        # Arrange
        sets = [entry for entry in real_workload_sets() if entry['set_version'] != '11.0.101.1']
        sets.append(dict(workload_set('11.0.101.1', '27.2'), status='error', ios=None, maccatalyst=None))

        # Act
        result = plan(required=required_xcode(sets))

        # Assert
        self.assertEqual((result.safe_changes, result.things_to_check), ([], []))
        self.assertEqual(result.notes, ['The pinned workload set `11.0.101.1` could not be read, so the bot leaves it alone.'])


class MissingXcodeTests(unittest.TestCase):
    def without_xcode_27_2(self, with_27_3_as_a_ga_folder: bool = False) -> Dict[str, Any]:
        the_listing = listing('xcode-27-20261216')
        the_listing['xcode_apps'] = [a for a in the_listing['xcode_apps'] if a['version'] != '27.2']
        return with_ga_xcode(the_listing, '27.3') if with_27_3_as_a_ga_folder else the_listing

    def plan_without_xcode_27_2(self, required: Optional[Dict[str, Any]] = None, with_27_3_as_a_ga_folder: bool = False) -> FamilyPlan:
        return plan(required=required, the_listings=listings(**{'xcode-27': self.without_xcode_27_2(with_27_3_as_a_ga_folder)}),
                    images=ready_images(RC_NIGHT_BUILD), now=THE_NIGHT_OF_THE_RELEASE_CANDIDATE)

    def test_the_pin_rises_to_the_newest_usable_set(self) -> None:
        # Arrange
        required = required_xcode_with(workload_set('11.0.101.3', '27.3'))

        # Act
        result = self.plan_without_xcode_27_2(required, with_27_3_as_a_ga_folder=True)

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.2', '11.0.101.3 with Xcode 27.3')])
        self.assertEqual((result.things_to_check, result.deferred), ([], []))

    def test_no_usable_set_is_one_item_with_the_gone_xcode_in_its_key(self) -> None:
        # Act
        result = self.plan_without_xcode_27_2()

        # Assert
        self.assertEqual(result.safe_changes, [])
        self.assertEqual([thing.key for thing in result.things_to_check], ['xcode-missing-on-image:xcode-27:27.2'])
        self.assertEqual(
            "CI can't build for iOS on `xcode-27`: Xcode 27.2, which `shared.env` pins, is gone from the image, and no workload "
            'set from `11.0.101.1` up needs an Xcode the image has as a GA release (`macos-15` has GA 16.0, 16.1, 16.2, 16.3, 16.4, '
            '26.0, 26.1, 26.2, 26.3; `macos-26` has GA 26.0, 26.1, 26.2, 26.3, 26.4, 26.5, 26.6; `xcode-27` has GA 27.0, 27.1). '
            'Seen only as a beta or release candidate: `Xcode_27.3_Release_Candidate.app` on `xcode-27`. The bot moves the pin '
            'as soon as a set fits. Until then the Apple jobs fail at Set Xcode Version.', result.things_to_check[0].text)

class NewestSetWithAnOlderXcodeTests(unittest.TestCase):
    def run_with_publication(self, hours_ago: int) -> FamilyPlan:
        published = (NOW - timedelta(hours=hours_ago)).strftime('%Y-%m-%dT%H:%M:%S.0000000Z')
        sets = [workload_set('11.0.101.2', '27.1', published=published), workload_set('11.0.101.1', '27.2'),
                workload_set('11.0.100', '27.2')]
        return plan(required=required_xcode(sets))

    def test_a_set_published_three_hours_ago_is_skipped_with_a_note(self) -> None:
        # Act
        result = self.run_with_publication(3)

        # Assert
        self.assertEqual((result.safe_changes, result.deferred, result.things_to_check), ([], [], []))
        self.assertTrue(any('published less than 24 hours ago' in note for note in result.notes), result.notes)

    def test_a_set_published_thirty_hours_ago_is_followed(self) -> None:
        # Act
        result = self.run_with_publication(30)

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.1')])
        self.assertEqual(result.deferred, [])


class LabelSwitchTests(unittest.TestCase):
    def switch_listings(self) -> Dict[str, Any]:
        return listings(**{'xcode-28': xcode_28_listing()})

    def test_the_major_switch_is_one_change_for_a_person(self) -> None:
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=True))
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(result.things_to_check, [])
        self.assertEqual(len(result.changes_for_a_person), 1)
        change = result.changes_for_a_person[0]
        self.assertEqual(change.key, 'xcode-label:xcode-27:xcode-28')
        self.assertEqual(change.title, 'Move the Apple jobs from `xcode-27` to `xcode-28`')
        self.assertEqual(change.patch_file, 'patches/xcode-label_xcode-27_xcode-28.patch')
        kinds = sorted(c.kind for c in change.changes)
        self.assertEqual(kinds, ['replace-runner-label'] * 2 + ['set-workload-set-and-xcode'])

    def test_the_move_to_a_new_label_is_never_dismissed_by_a_close_and_does_not_turn_the_run_red(self) -> None:
        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=True))

        # Assert
        key = result.changes_for_a_person[0].key
        self.assertTrue(key.startswith(issue_for_a_person.KEY_PREFIXES_A_CLOSE_NEVER_DISMISSES), key)
        self.assertFalse(key.startswith(issue_for_a_person.KEY_PREFIXES_THAT_TURN_THE_RUN_RED), key)

    def test_a_duplicated_target_label_defers_the_switch(self) -> None:
        images = dict(runner_images(with_xcode_28=True), duplicate_labels=['xcode-28'])
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(), images=images)
        self.assertEqual((result.safe_changes, result.changes_for_a_person), ([], []))
        self.assertTrue(any('lists `xcode-28` twice' in reason for reason in result.deferred), result.deferred)

    def test_the_patch_edits_hold_the_values_the_new_label_needs(self) -> None:
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=True))
        changes = result.changes_for_a_person[0].changes
        env_changes = [(c.pin, c.old, c.new, c.line) for c in changes if c.kind == 'set-workload-set-and-xcode']
        self.assertEqual(env_changes, [
            ('env:' + SET_KEY, '11.0.101.1 with Xcode 27.2', '11.0.102 with Xcode 28.0', SET_LINE)])
        label_changes = [(c.file.split('/')[-1], c.line, c.old, c.new) for c in changes if c.kind == 'replace-runner-label']
        self.assertEqual(label_changes, [('device-tests.yml', 205, 'xcode-27', 'xcode-28'),
                                         ('device-tests.yml', 278, 'xcode-27', 'xcode-28')])
        self.assertEqual([c.pin for c in changes if c.kind == 'replace-runner-label'], [
            'apple-label:.github/workflows/device-tests.yml:device_tests_ios',
            'apple-label:.github/workflows/device-tests.yml:device_tests_maccatalyst'])

    def test_the_steps_name_the_required_check_named_after_the_label_and_its_new_name(self) -> None:
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=True))
        steps = '\n'.join(result.changes_for_a_person[0].steps)
        self.assertIn('`Build (xcode-27)` with `Build (xcode-28)`', steps)
        self.assertNotIn('Device Tests', steps)
        self.assertIn('git apply -3', steps)
        self.assertIn('Another maintainer approves', steps)
        self.assertEqual(
            "Workload set `11.0.102` needs Xcode 28.0, which only `xcode-28` has as a GA release. The bot doesn't make this "
            'change itself.', result.changes_for_a_person[0].why)

    def test_a_set_for_the_new_label_whose_ios_and_mac_catalyst_xcodes_differ_draws_no_move(self) -> None:
        # Arrange
        required = required_xcode_with(workload_set('11.0.102', '28.0', maccatalyst_xcode='27.2'))

        # Act
        result = plan(required=required, the_listings=self.switch_listings(), images=runner_images(with_xcode_28=True))

        # Assert
        self.assertEqual((result.changes_for_a_person, result.safe_changes, result.things_to_check), ([], [], []))

    def test_an_unknown_rollout_state_of_the_new_label_is_a_thing_to_check(self) -> None:
        images = runner_images(with_xcode_28=True, states={'xcode-28-arm64': None})
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(), images=images)
        self.assertEqual(result.changes_for_a_person, [])
        self.assertEqual([thing.key for thing in result.things_to_check], ['rollout-state-unknown:xcode-28-arm64'])
        self.assertTrue(any('the move to it waits' in reason for reason in result.deferred))

    def test_unreadable_branch_rules_still_give_steps(self) -> None:
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=True),
                      rules={'status': 'error', 'error': 'x', 'required_checks': []})
        steps = '\n'.join(result.changes_for_a_person[0].steps)
        self.assertIn('could not read the `main` ruleset', steps)

    def test_the_current_labels_changes_stay_in_the_pull_request_beside_the_label_move(self) -> None:
        # Arrange
        old_image_with_a_newer_ga_xcode = with_ga_xcode(self.switch_listings()['xcode-27'], '27.3')

        # Act
        result = plan(the_listings=dict(self.switch_listings(), **{'xcode-27': old_image_with_a_newer_ga_xcode}),
                      required=required_xcode_with_a_set_for_xcode_28(), images=runner_images(with_xcode_28=True))

        # Assert
        self.assertEqual(change_pairs(result), [pair_change('11.0.101.1 with Xcode 27.2', '11.0.101.2 with Xcode 27.3')])
        self.assertEqual([change.new for change in result.changes_for_a_person[0].changes if change.kind == 'set-workload-set-and-xcode'],
                         ['11.0.102 with Xcode 28.0'])

    def test_a_label_missing_from_the_readme_gets_no_move_and_no_item_and_the_run_summary_names_the_set(self) -> None:
        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(),
                      images=runner_images(with_xcode_28=False))

        # Assert
        self.assertEqual((result.changes_for_a_person, result.things_to_check), ([], []))
        self.assertTrue(any('`11.0.102` needs Xcode 28.0' in note for note in result.notes), result.notes)
        self.assertTrue(any('once the Apple label moves to `xcode-28`' in note for note in result.notes), result.notes)

    def test_a_new_label_that_has_the_xcode_only_as_a_release_candidate_gets_no_move_and_no_item(self) -> None:
        # Arrange
        new_image_with_a_candidate = dict(xcode_28_listing(), xcode_apps=[app('Xcode_28_Release_Candidate.app', '28.0', 'GM', ['Xcode_28.app'])])

        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(),
                      the_listings=dict(self.switch_listings(), **{'xcode-28': new_image_with_a_candidate}),
                      images=runner_images(with_xcode_28=True))

        # Assert
        self.assertEqual((result.changes_for_a_person, result.things_to_check, result.safe_changes), ([], [], []))

    def test_a_new_label_where_only_the_pinned_set_has_its_xcode_gets_no_move(self) -> None:
        # Arrange
        new_image = dict(xcode_28_listing(), xcode_apps=[app('Xcode_27.2.app', '27.2'),
                                                         app('Xcode_28_Release_Candidate.app', '28.0', 'GM', ['Xcode_28.app'])])

        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(),
                      the_listings=dict(self.switch_listings(), **{'xcode-28': new_image}), images=runner_images(with_xcode_28=True))

        # Assert
        self.assertEqual((result.changes_for_a_person, result.things_to_check, result.safe_changes), ([], [], []))

    def test_a_target_label_that_was_not_listed_gets_no_move_and_no_item(self) -> None:
        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=listings(),
                      images=runner_images(with_xcode_28=True))

        # Assert
        self.assertEqual((result.changes_for_a_person, result.things_to_check), ([], []))

    def test_the_move_waits_while_the_new_label_is_still_rolling_out(self) -> None:
        images = runner_images(with_xcode_28=True, states={'xcode-28-arm64': rollout_state('20270501.0001', 'Deploying to 20270601.0100')})
        result = plan(required=required_xcode_with_a_set_for_xcode_28(), the_listings=self.switch_listings(), images=images)
        self.assertEqual(result.changes_for_a_person, [])
        self.assertTrue(any('xcode-28-arm64' in reason for reason in result.deferred))

    def test_apple_jobs_on_a_macos_label_move_to_the_xcode_label_that_has_the_xcode(self) -> None:
        result = plan(pinned=pinned_versions(apple_label='macos-26'))
        self.assertEqual(result.safe_changes, [])
        self.assertEqual(len(result.changes_for_a_person), 1)
        change = result.changes_for_a_person[0]
        self.assertEqual(change.key, 'xcode-label:macos-26:xcode-27')
        self.assertEqual(sorted(c.kind for c in change.changes), ['replace-runner-label'] * 2)
        self.assertEqual({(c.old, c.new) for c in change.changes}, {('macos-26', 'xcode-27')})
        self.assertEqual(result.things_to_check, [])

    def test_with_one_apple_job_only_that_job_moves(self) -> None:
        # Arrange
        text = repo_text('device-tests.yml')
        text = text.replace('    device_tests_ios:\n', '    other_job:\n').replace('device_tests_ios, ', 'other_job, ')

        # Act
        result = plan(pinned=pinned_versions(device_tests=text), required=required_xcode_with_a_set_for_xcode_28(),
                      the_listings=self.switch_listings(), images=runner_images(with_xcode_28=True))

        # Assert
        labels = [change.pin for change in result.changes_for_a_person[0].changes if change.kind == 'replace-runner-label']
        self.assertEqual(labels, ['apple-label:.github/workflows/device-tests.yml:device_tests_maccatalyst'])

class SourceProblemTests(unittest.TestCase):
    def test_a_workload_set_error_is_a_source_problem_and_nothing_else(self) -> None:
        result = plan(required={'status': 'error', 'error': 'nuget is down'})
        self.assertEqual([(p.key, p.family, p.message) for p in result.source_problems],
                         [('source:workload-sets', 'xcode', 'nuget is down')])
        self.assertEqual(result.safe_changes, [])

    def test_a_missing_apple_listing_is_a_source_problem(self) -> None:
        without = listings()
        del without['xcode-27']
        result = plan(the_listings=without)
        self.assertEqual([p.key for p in result.source_problems], ['source:macos-runner-image:xcode-27'])

    def test_a_failed_apple_listing_quotes_its_error(self) -> None:
        result = plan(the_listings=listings(**{'xcode-27': {'status': 'error', 'error': 'no image information'}}))
        self.assertEqual(result.source_problems[0].message, 'no image information')

    def test_every_rollout_state_failing_is_a_source_problem(self) -> None:
        images = dict(runner_images(), rollout_states_error='gist is down')
        result = plan(images=images)
        self.assertEqual([p.key for p in result.source_problems], ['source:runner-rollout-states'])

    def test_a_readme_problem_with_no_change_needed_stays_quiet(self) -> None:
        images = {'status': 'error', 'error': 'bad readme', 'rows': [], 'rollout_states': {}, 'rollout_states_error': None}
        result = plan(images=images)
        self.assertEqual((result.source_problems, result.things_to_check, result.safe_changes), ([], [], []))

    def test_a_readme_problem_gives_no_label_move_and_no_item(self) -> None:
        # Arrange
        images = {'status': 'error', 'error': 'bad readme', 'rows': [], 'rollout_states': {}, 'rollout_states_error': None}

        # Act
        result = plan(required=required_xcode_with_a_set_for_xcode_28(),
                      the_listings=listings(**{'xcode-28': xcode_28_listing()}), images=images)

        # Assert
        self.assertEqual((result.changes_for_a_person, result.things_to_check), ([], []))

    def test_an_unreadable_readme_defers_a_needed_change_without_blaming_a_rollout_state(self) -> None:
        images = {'status': 'error', 'error': 'bad readme', 'rows': [], 'rollout_states': {}, 'rollout_states_error': None}
        result = plan(the_listings=listings(**{'xcode-27': with_ga_xcode(listing('xcode-27-20261104'), '27.3')}), images=images)
        self.assertEqual(result.deferred, ['the runner images README could not be read; Xcode change waits'])
        self.assertIn('The runner images README could not be read; Xcode change waits.', result.notes)
        self.assertEqual(result.things_to_check, [])


if __name__ == '__main__':
    unittest.main()
