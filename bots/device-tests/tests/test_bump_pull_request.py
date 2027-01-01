from __future__ import annotations

import unittest
from typing import Any, Dict, List, Optional

from newest_xcode_and_os import bump_pull_request as module
from newest_xcode_and_os.android_levels import ANDROID_PIN
from newest_xcode_and_os.errors import GitHubApiError
from newest_xcode_and_os.markers import (CLOSED_BY_BOT_MARKER, COMMIT_TRAILER,
                                                                     PULL_REQUEST_MARKER, change_list_marker)
from tests.helpers import FakeGitHub

BRANCH = 'automation/newest-xcode-and-os/main'
PULLS = '/repos/o/r/pulls'
BOT_LOGIN = 'maintainer'


class FakeRepoGitHub(FakeGitHub):
    repo = 'o/r'


def change(pin: str, new: str, old: str = '', kind: str = 'replace-api-level', family: str = 'android',
           file: str = '.github/workflows/device-tests.yml') -> Dict[str, Any]:
    return {'family': family, 'kind': kind, 'file': file, 'pin': pin, 'old': old, 'new': new}


def body_of(*changes: Dict[str, Any], closed_by_bot: bool = False, marker: bool = True) -> str:
    parts = [PULL_REQUEST_MARKER] if marker else []
    parts.append(change_list_marker(changes))
    if closed_by_bot:
        parts.append(CLOSED_BY_BOT_MARKER)
    return '\n'.join(parts)


def pull(number: int, body: str, state: str = 'open', merged_at: Optional[str] = None, login: str = BOT_LOGIN,
         sha: Optional[str] = None) -> Dict[str, Any]:
    return {'number': number, 'state': state, 'body': body, 'merged_at': merged_at, 'user': {'login': login},
            'head': {'sha': sha or 'a' * 40}}


def bot_commit(sha: str = 'b' * 40, login: str = BOT_LOGIN) -> Dict[str, Any]:
    return {'sha': sha, 'author': {'login': login}, 'parents': [{'sha': 'p'}],
            'commit': {'message': 'Update the device tests\n\n' + COMMIT_TRAILER + '\n'}}


def graphql_answer(state: Optional[str], oid: str = 'a' * 40) -> Dict[str, Any]:
    rollup = None if state is None else {'state': state}
    return {'repository': {'pullRequest': {'commits': {'nodes': [{'commit': {'oid': oid, 'statusCheckRollup': rollup}}]}}}}


def fake(open_pulls: List[Dict[str, Any]], closed_pulls: Optional[List[Dict[str, Any]]] = None,
         commits: Optional[Dict[int, List[Dict[str, Any]]]] = None, checks: Optional[str] = 'SUCCESS') -> FakeRepoGitHub:
    responses: Dict[str, Any] = {
        'GET ' + PULLS + '?state=open&head=o%3A' + BRANCH.replace('/', '%2F') + '&base=main&per_page=100': open_pulls,
        'GET ' + PULLS + '?state=closed&head=o%3A' + BRANCH.replace('/', '%2F') + '&base=main&per_page=100':
            closed_pulls or [],
        'graphql ReadBumpPullRequestChecks': graphql_answer(checks),
    }
    for number, listed in (commits or {}).items():
        responses['GET %s/%d/commits' % (PULLS, number)] = listed
    return FakeRepoGitHub(responses)


def read(github: FakeRepoGitHub) -> Dict[str, Any]:
    return module.read_bump_pull_request_state(github, 'main', BRANCH)


class OpenPullRequestTests(unittest.TestCase):
    def test_no_open_pull_request(self) -> None:
        state = read(fake([]))
        self.assertEqual(state, {'status': 'ok', 'open': None, 'rejected': [], 'things_to_check': []})

    def test_one_open_pull_request_made_only_by_the_bot(self) -> None:
        listed = change(ANDROID_PIN, '37.3', '37.2')
        github = fake([pull(12, body_of(listed))], commits={12: [bot_commit()]})
        state = read(github)
        self.assertEqual(state['status'], 'ok')
        self.assertEqual(state['open']['number'], 12)
        self.assertEqual(state['open']['author'], BOT_LOGIN)
        self.assertEqual(state['open']['head_sha'], 'a' * 40)
        self.assertEqual(state['open']['change_list'], [listed])
        self.assertEqual(state['open']['person_commits'], [])
        self.assertFalse(state['open']['checks_failed'])
        self.assertEqual(state['things_to_check'], [])

    def test_two_open_pull_requests_are_a_source_problem(self) -> None:
        state = read(fake([pull(12, body_of()), pull(9, body_of())]))
        self.assertEqual(state['status'], 'error')
        self.assertEqual(state['error'], 'two open bump PRs: #9 and #12; close one')
        self.assertIsNone(state['open'])

    def test_a_body_whose_change_list_does_not_parse_carries_no_changes(self) -> None:
        github = fake([pull(12, PULL_REQUEST_MARKER + '\n<!-- nightly-newest-xcode-and-os:changes=oops -->')],
                      commits={12: [bot_commit()]})
        self.assertEqual(read(github)['open']['change_list'], [])

    def test_no_write_call_is_ever_made(self) -> None:
        github = fake([pull(12, body_of())], commits={12: [bot_commit()]})
        read(github)
        self.assertEqual(github.write_calls(), [])


class PersonCommitTests(unittest.TestCase):
    def read_with_commits(self, commits: List[Dict[str, Any]]) -> Dict[str, Any]:
        return read(fake([pull(12, body_of())], commits={12: commits}))

    def test_commit_without_the_trailer(self) -> None:
        commit = bot_commit()
        commit['commit']['message'] = 'Fix the thing by hand'
        state = self.read_with_commits([bot_commit('c' * 40), dict(commit, sha='d' * 40)])
        self.assertEqual(state['open']['person_commits'], [{'sha': 'd' * 40, 'login': BOT_LOGIN, 'subject': 'Fix the thing by hand'}])
        self.assertEqual([thing['key'] for thing in state['things_to_check']], ['pull-request-has-a-person-commit:12'])
        text = state['things_to_check'][0]['text']
        self.assertIn('`ddddddd`', text)
        self.assertIn('`Fix the thing by hand`', text)
        self.assertIn('Close #12 and run the workflow with `reopen-rejected` for a fresh PR, or merge it yourself.', text)

    def test_commit_by_another_login_even_with_the_trailer(self) -> None:
        state = self.read_with_commits([bot_commit(login='someone-else')])
        self.assertEqual([commit['login'] for commit in state['open']['person_commits']], ['someone-else'])

    def test_commit_without_a_login(self) -> None:
        commit = bot_commit()
        commit['author'] = None
        state = self.read_with_commits([commit])
        self.assertEqual(len(state['open']['person_commits']), 1)
        self.assertEqual(state['open']['person_commits'][0]['login'], 'unknown')

    def test_update_branch_merge_commit_counts_even_with_the_trailer(self) -> None:
        merge = bot_commit('e' * 40)
        merge['parents'] = [{'sha': 'p1'}, {'sha': 'p2'}]
        merge['commit']['message'] = "Merge branch 'main' into %s\n\n%s" % (BRANCH, COMMIT_TRAILER)
        state = self.read_with_commits([bot_commit(), merge])
        self.assertEqual([commit['sha'] for commit in state['open']['person_commits']], ['e' * 40])

    def test_trailer_must_be_a_line_of_its_own(self) -> None:
        commit = bot_commit()
        commit['commit']['message'] = 'Subject mentioning ' + COMMIT_TRAILER + ' inline'
        self.assertEqual(len(self.read_with_commits([commit])['open']['person_commits']), 1)

    def test_outside_text_is_shown_as_code_only(self) -> None:
        commit = bot_commit()
        commit['author'] = {'login': 'evil'}
        commit['commit']['message'] = 'ping @everyone `x`'
        text = self.read_with_commits([commit])['things_to_check'][0]['text']
        self.assertIn("`ping @everyone 'x'`", text)

    def test_commits_are_read_from_every_page(self) -> None:
        github = fake([pull(12, body_of())], commits={12: [bot_commit() for _ in range(130)]})
        read(github)
        self.assertEqual(len(github.calls_to('GET', PULLS + '/12/commits')), 1)


class ChecksTests(unittest.TestCase):
    def state_with_checks(self, checks: Optional[str], oid: str = 'a' * 40) -> Dict[str, Any]:
        github = fake([pull(12, body_of())], commits={12: [bot_commit()]}, checks=checks)
        github.responses['graphql ReadBumpPullRequestChecks'] = graphql_answer(checks, oid)
        return read(github)

    def test_failure_and_error_are_failed_checks(self) -> None:
        for rollup in ('FAILURE', 'ERROR'):
            with self.subTest(rollup):
                state = self.state_with_checks(rollup)
                self.assertTrue(state['open']['checks_failed'])
                self.assertEqual([thing['key'] for thing in state['things_to_check']], ['pull-request-checks-failed:12'])

    def test_other_states_are_not_failures(self) -> None:
        for rollup in ('SUCCESS', 'PENDING', 'EXPECTED', None):
            with self.subTest(rollup):
                self.assertFalse(self.state_with_checks(rollup)['open']['checks_failed'])

    def test_a_rollup_of_an_older_commit_is_ignored(self) -> None:
        self.assertFalse(self.state_with_checks('FAILURE', oid='f' * 40)['open']['checks_failed'])

    def test_person_commit_and_failed_checks_give_two_items(self) -> None:
        commit = bot_commit(login='someone-else')
        github = fake([pull(12, body_of())], commits={12: [commit]}, checks='FAILURE')
        keys = [thing['key'] for thing in read(github)['things_to_check']]
        self.assertEqual(keys, ['pull-request-has-a-person-commit:12', 'pull-request-checks-failed:12'])


class RejectedChangesTests(unittest.TestCase):
    ANDROID = change(ANDROID_PIN, '37.3', '37.2')
    LABEL = change('env:DeviceTests_WorkloadSet_Version', '11.0.101.2 with Xcode 27.3', '11.0.101.1 with Xcode 27.2',
                   'set-workload-set-and-xcode', 'xcode', '.github/workflows/shared.env')

    def rejected_by(self, closed: List[Dict[str, Any]], open_pulls: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        commits = {pull_['number']: [bot_commit()] for pull_ in (open_pulls or [])}
        return read(fake(open_pulls or [], closed, commits))['rejected']

    def test_person_closed_pull_request_rejects_each_change(self) -> None:
        closed = [pull(7, body_of(self.ANDROID, self.LABEL), state='closed')]
        self.assertEqual(self.rejected_by(closed), [
            {'pin': ANDROID_PIN, 'new': '37.3', 'pull_request': 7},
            {'pin': 'env:DeviceTests_WorkloadSet_Version', 'new': '11.0.101.2 with Xcode 27.3', 'pull_request': 7}])

    def test_bot_closed_pull_request_rejects_nothing(self) -> None:
        self.assertEqual(self.rejected_by([pull(7, body_of(self.ANDROID, closed_by_bot=True), state='closed')]), [])

    def test_merged_pull_request_rejects_nothing(self) -> None:
        merged = pull(7, body_of(self.ANDROID), state='closed', merged_at='2026-11-20T01:00:00Z')
        self.assertEqual(self.rejected_by([merged]), [])

    def test_closed_pull_request_without_the_bump_marker_is_ignored(self) -> None:
        self.assertEqual(self.rejected_by([pull(7, body_of(self.ANDROID, marker=False), state='closed')]), [])

    def test_a_higher_numbered_pull_request_listing_the_pair_clears_the_rejection(self) -> None:
        closed = [pull(7, body_of(self.ANDROID, self.LABEL), state='closed'),
                  pull(9, body_of(self.ANDROID, closed_by_bot=True), state='closed')]
        self.assertEqual(self.rejected_by(closed), [
            {'pin': 'env:DeviceTests_WorkloadSet_Version', 'new': '11.0.101.2 with Xcode 27.3', 'pull_request': 7}])

    def test_an_open_higher_numbered_pull_request_clears_it_too(self) -> None:
        closed = [pull(7, body_of(self.ANDROID), state='closed')]
        self.assertEqual(self.rejected_by(closed, [pull(9, body_of(self.ANDROID))]), [])

    def test_a_lower_numbered_pull_request_does_not_clear_it(self) -> None:
        closed = [pull(7, body_of(self.ANDROID), state='closed'), pull(5, body_of(self.ANDROID, closed_by_bot=True), state='closed')]
        self.assertEqual([item['pull_request'] for item in self.rejected_by(closed)], [7])

    def test_a_different_new_value_is_not_cleared(self) -> None:
        newer = change(ANDROID_PIN, '37.4', '37.3')
        closed = [pull(7, body_of(self.ANDROID), state='closed'), pull(9, body_of(newer, closed_by_bot=True), state='closed')]
        self.assertEqual(len(self.rejected_by(closed)), 1)

    def test_the_latest_rejecting_pull_request_is_named(self) -> None:
        closed = [pull(7, body_of(self.ANDROID), state='closed'), pull(8, body_of(self.ANDROID), state='closed')]
        self.assertEqual(self.rejected_by(closed), [{'pin': ANDROID_PIN, 'new': '37.3', 'pull_request': 8}])


class ApiErrorTests(unittest.TestCase):
    def test_failing_open_list_is_an_error_state(self) -> None:
        github = fake([])
        key = next(key for key in github.responses if 'state=open' in key)
        github.responses[key] = GitHubApiError('GET', PULLS, 502, 'bad gateway')
        state = read(github)
        self.assertEqual(state['status'], 'error')
        self.assertIn('bad gateway', state['error'])
        self.assertIsNone(state['open'])
        self.assertEqual(state['rejected'], [])

    def test_failing_closed_list_is_an_error_state(self) -> None:
        github = fake([])
        key = next(key for key in github.responses if 'state=closed' in key)
        github.responses[key] = GitHubApiError('GET', PULLS, 500, 'boom')
        self.assertEqual(read(github)['status'], 'error')

    def test_failing_commits_or_checks_are_an_error_state(self) -> None:
        github = fake([pull(12, body_of())], commits={12: GitHubApiError('GET', 'x', 500, 'no commits')})
        self.assertEqual(read(github)['status'], 'error')
        github = fake([pull(12, body_of())], commits={12: [bot_commit()]})
        github.responses['graphql ReadBumpPullRequestChecks'] = GitHubApiError('POST', '/graphql', 200, 'no checks')
        self.assertEqual(read(github)['status'], 'error')

    def test_source_key_names_the_source(self) -> None:
        self.assertEqual(module.SOURCE_KEY, 'source:bump-pull-request')


if __name__ == '__main__':
    unittest.main()
