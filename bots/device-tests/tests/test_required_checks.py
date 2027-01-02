from __future__ import annotations

import json
import unittest

from newest_xcode_and_os.errors import GitHubApiError
from newest_xcode_and_os.required_checks import read_branch_rules

from .helpers import FakeGitHub, fixture

RULES_PATH = '/repos/octo-org/my-app/rules/branches/main'
RULES = json.loads(fixture('github/rules-branches-main.json').decode('utf-8'))


def fake_github(answer) -> FakeGitHub:
    github = FakeGitHub({'GET ' + RULES_PATH: answer})
    github.repo = 'octo-org/my-app'
    return github


class ReadBranchRulesTests(unittest.TestCase):
    def test_contexts_and_pull_request_rule_from_the_fixture(self):
        github = fake_github(RULES)
        result = read_branch_rules(github, 'main')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['base'], 'main')
        self.assertEqual(result['required_checks'], ['Device Tests', 'Build (xcode-27)', 'Build (windows-latest)'])
        self.assertTrue(result['require_last_push_approval'])
        self.assertEqual(result['required_approving_review_count'], 1)
        self.assertEqual(github.calls[0].method, 'GET')
        self.assertEqual(github.write_calls(), [])

    def test_the_result_is_plain_json(self):
        result = read_branch_rules(fake_github(RULES), 'main')
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_a_failure_is_an_error_result(self):
        result = read_branch_rules(fake_github(GitHubApiError('GET', RULES_PATH, 403, 'no access')), 'main')
        self.assertEqual(result['status'], 'error')
        self.assertIn('403', result['error'])

    def test_no_pull_request_rule_means_no_last_push_approval(self):
        result = read_branch_rules(fake_github([{'type': 'deletion'}]), 'main')
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['require_last_push_approval'])
        self.assertEqual(result['required_approving_review_count'], 0)

    def test_two_rulesets_are_combined(self):
        rules = [
            {'type': 'required_status_checks', 'parameters': {'required_status_checks': [{'context': 'A'}, {'context': 'B'}]}},
            {'type': 'required_status_checks', 'parameters': {'required_status_checks': [{'context': 'B'}, {'context': 'C'}]}},
            {'type': 'pull_request', 'parameters': {'require_last_push_approval': False, 'required_approving_review_count': 1}},
            {'type': 'pull_request', 'parameters': {'require_last_push_approval': True, 'required_approving_review_count': 2}},
        ]
        result = read_branch_rules(fake_github(rules), 'main')
        self.assertEqual(result['required_checks'], ['A', 'B', 'C'])
        self.assertTrue(result['require_last_push_approval'])
        self.assertEqual(result['required_approving_review_count'], 2)

    def test_what_a_pull_request_rule_asks_of_an_approval_and_a_merge(self):
        # Arrange
        rules = [
            {'type': 'pull_request', 'parameters': {'dismiss_stale_reviews_on_push': True,
                                                    'allowed_merge_methods': ['squash', 'rebase']}},
            {'type': 'pull_request', 'parameters': {'require_code_owner_review': True, 'allowed_merge_methods': ['merge']}},
        ]

        # Act
        result = read_branch_rules(fake_github(rules), 'main')

        # Assert
        self.assertTrue(result['dismiss_stale_reviews_on_push'])
        self.assertTrue(result['require_code_owner_review'])
        self.assertFalse(result['names_reviewers'])
        self.assertFalse(result['allows_squash_merges'])

    def test_a_branch_name_with_a_slash_is_encoded(self):
        github = FakeGitHub({'GET /repos/octo-org/my-app/rules/branches/release%2F1': []})
        github.repo = 'octo-org/my-app'
        self.assertEqual(read_branch_rules(github, 'release/1')['status'], 'ok')


if __name__ == '__main__':
    unittest.main()
