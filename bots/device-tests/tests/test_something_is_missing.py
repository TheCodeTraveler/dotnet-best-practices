"""What a repo gets while it hasn't set everything up: one class for each thing that can be missing, from the token to the
rules. The bot never merges wrongly, and its one issue says what to do."""
from __future__ import annotations

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from newest_xcode_and_os import markers
from newest_xcode_and_os.errors import GitHubApiError

from .helpers import FakeGitHub
from .test_approve_and_merge import PULL, Scenario, graphql_facts, write_names
from .test_commands import (BASE, BASE_SHA, BOT_BRANCH, BRANCH_POLICIES_PATH, ENVIRONMENT_PATH, ISSUES_PATH,
                            MAINTAINER_TOKEN, REPO, REPOSITORY_PATH, RUN_URL, WORKFLOW_TOKEN, CommandTestCase,
                            RecordingServices, decision_plan, issue_github, token_github, workflow_github)

PATCH = 'diff --git a/x b/x\n-37.2\n+37.3\n'
CREATE_ENVIRONMENT = ('gh api -X PUT "repos/{owner}/{repo}/environments/xcode-and-os" -F '
                      '"deployment_branch_policy[protected_branches]=false" -F "deployment_branch_policy[custom_branch_policies]=true"')
ALLOW_MAIN = 'gh api -X POST "repos/{owner}/{repo}/environments/xcode-and-os/deployment-branch-policies" -f name=main'
STORE_TOKEN = 'gh secret set XCODE_AND_OS_TOKEN --env xcode-and-os'
THREE_RIGHTS = '**Contents**, **Pull requests** and **Workflows**'
NOT_PERMITTED = (422, {}, {'message': 'Unprocessable Entity',
                           'errors': ['GitHub Actions is not permitted to approve pull requests.']})


def plan_with_news() -> Dict[str, Any]:
    plan = decision_plan('open-or-update')
    plan['safe_changes'] = [{
        'family': 'android', 'kind': 'replace-api-level', 'file': '.github/workflows/device-tests.yml', 'line': 79,
        'old': '37.2', 'new': '37.3', 'pin': 'android-api-level', 'description': 'Android API 37.2 to 37.3',
        'source': 'android-system-images'}]
    plan['change_list_key'] = 'abcdef012345'
    return plan


def pull_request_rule(scenario: Scenario) -> Dict[str, Any]:
    return next(rule['parameters'] for rule in scenario.rules if rule['type'] == 'pull_request')


def ask_for_no_review(scenario: Scenario) -> None:
    pull_request_rule(scenario).update(required_approving_review_count=0, require_last_push_approval=False)


def keys_of(approval: Dict[str, Any]) -> List[str]:
    """A key without a pull request number stays dismissed for the next pull request."""
    return [thing['key'] for thing in approval['things_to_check']]


class MissingTestCase(CommandTestCase):
    def write(self, folder: str, name: str, data: Any) -> None:
        os.makedirs(self.path(folder), exist_ok=True)
        with open(self.path(folder, name), 'w', encoding='utf-8') as file:
            file.write(data if isinstance(data, str) else json.dumps(data))

    def decide(self, secret: str = '', maintainer: Optional[FakeGitHub] = None) -> None:
        self.write('plan', 'plan.json', plan_with_news())
        self.write('plan', 'changes.patch', PATCH)
        services = RecordingServices(None, {MAINTAINER_TOKEN: maintainer or token_github(), WORKFLOW_TOKEN: workflow_github()})
        code, _, _ = self.run_main(
            ['decide-pull-request-update', '--plan', self.path('plan'), '--base', BASE, '--base-sha', BASE_SHA,
             '--bot-branch', BOT_BRANCH, '--out', self.path('pull-request')],
            services, GITHUB_TOKEN=WORKFLOW_TOKEN, **{markers.TOKEN_SECRET_NAME: secret})
        self.assertEqual(code, 0)

    def update_issue(self, github: Optional[FakeGitHub] = None) -> Tuple[int, str]:
        """The exit code of the run's last job, and the body of the issue that it opened, or ''."""
        github = github or issue_github()
        code, _, _ = self.run_main(
            ['update-issue-for-a-person', '--plan', self.path('plan'), '--pull-request', self.path('pull-request'),
             '--run-url', RUN_URL],
            RecordingServices(None, {WORKFLOW_TOKEN: github}), GITHUB_TOKEN=WORKFLOW_TOKEN)
        opened = github.calls_to('POST', ISSUES_PATH)
        return code, opened[0].body['body'] if opened else ''

    def issue_after(self, approval: Dict[str, Any], github: Optional[FakeGitHub] = None) -> Tuple[int, str]:
        self.write('plan', 'plan.json', plan_with_news())
        self.write('pull-request', 'decision.json', {'token': {'usable': True, 'login': 'repo-owner'}})
        self.write('pull-request', 'approval.json', approval)
        return self.update_issue(github)

    def after_a_person_closed(self, body: str) -> FakeGitHub:
        return issue_github([{'number': 5, 'state': 'closed', 'body': body}])


class NoTokenTests(MissingTestCase):
    def test_with_something_new_the_issue_has_the_patch_and_the_commands_and_the_run_stays_green(self) -> None:
        # Arrange
        self.decide(secret='')

        # Act
        code, body = self.update_issue()

        # Assert
        self.assertEqual(code, 0)
        for expected in (PATCH.rstrip('\n'), CREATE_ENVIRONMENT, ALLOW_MAIN, STORE_TOKEN, markers.NEW_TOKEN_URL, THREE_RIGHTS):
            self.assertIn(expected, body)
        self.assertNotIn('token-unusable', body)

    def test_with_nothing_new_there_is_no_issue_also_while_the_environment_is_open(self) -> None:
        # Arrange
        self.write('plan', 'plan.json', decision_plan('nothing'))
        self.write('pull-request', 'decision.json', {'token': {'usable': False, 'reason': 'missing'}, 'things_to_check': []})
        github = issue_github()
        github.responses['GET ' + ENVIRONMENT_PATH] = {'deployment_branch_policy': None}

        # Act
        code, body = self.update_issue(github)

        # Assert
        self.assertEqual((code, body), (0, ''))
        self.assertEqual(github.write_calls(), [])


class TokenThatCannotBeUsedTests(MissingTestCase):
    def test_the_issue_has_the_patch_and_the_commands_and_the_run_is_red_until_it_is_fixed(self) -> None:
        rejected = FakeGitHub({'GET /user': (401, {}, {'message': 'Bad credentials'})})
        cannot_push = FakeGitHub({'GET /user': {'login': 'maintainer', 'id': 7},
                                  'GET ' + REPOSITORY_PATH: {'permissions': {'push': False}}})
        for reason, maintainer in (('rejected', rejected), ('no-push-access', cannot_push)):
            with self.subTest(reason):
                # Arrange
                self.decide(MAINTAINER_TOKEN, maintainer)

                # Act
                code, body = self.update_issue()
                code_after_closing, body_after_closing = self.update_issue(self.after_a_person_closed(body))

                # Assert
                self.assertEqual((code, code_after_closing), (1, 1))
                for expected in (PATCH.rstrip('\n'), CREATE_ENVIRONMENT, ALLOW_MAIN, STORE_TOKEN,
                                 'token-unusable:' + reason):
                    self.assertIn(expected, body)
                self.assertIn('token-unusable:' + reason, body_after_closing)


class TokenThatEndsSoonTests(MissingTestCase):
    def test_the_issue_says_when_and_the_run_stays_green(self) -> None:
        # Arrange
        expiry = datetime.now(timezone.utc) + timedelta(days=13)
        maintainer = token_github()
        maintainer.responses['GET /user'] = (
            200, {'GitHub-Authentication-Token-Expiration': expiry.strftime('%Y-%m-%d %H:%M:%S UTC')},
            {'login': 'maintainer', 'id': 7})
        self.decide(MAINTAINER_TOKEN, maintainer)

        # Act
        code, body = self.update_issue()

        # Assert
        self.assertEqual(code, 0)
        self.assertIn('expires on %s' % expiry.date().isoformat(), body)


class TokenWithoutARightTests(MissingTestCase):
    def test_the_issue_names_the_three_rights_and_links_the_log_also_after_it_was_closed(self) -> None:
        # Arrange
        self.decide(MAINTAINER_TOKEN)
        self.write('pull-request', 'step-outcomes.json', {'decide': 'success', 'open_or_update': 'failure'})

        # Act
        code, body = self.update_issue()
        code_after_closing, body_after_closing = self.update_issue(self.after_a_person_closed(body))

        # Assert
        self.assertIn('1. Give the token %s' % markers.TOKEN_RIGHTS, body)
        self.assertEqual((code, code_after_closing), (1, 1))
        for text in (body, body_after_closing):
            self.assertIn(THREE_RIGHTS, text)
            self.assertIn('[log](%s)' % RUN_URL, text)


class OpenEnvironmentTests(MissingTestCase):
    def environment_with(self, policy: Optional[Dict[str, bool]], branches: Optional[List[Dict[str, str]]] = None,
                         default_branch: str = BASE) -> FakeGitHub:
        self.write('plan', 'plan.json', decision_plan('nothing'))
        self.write('pull-request', 'decision.json', {'token': {'usable': True}})
        github = issue_github()
        github.responses['GET ' + REPOSITORY_PATH] = {'default_branch': default_branch}
        github.responses['GET ' + ENVIRONMENT_PATH] = {'deployment_branch_policy': policy}
        github.responses['GET ' + BRANCH_POLICIES_PATH] = branches or []
        return github

    def test_an_environment_that_other_branches_may_use_is_named_with_the_command(self) -> None:
        custom = {'protected_branches': False, 'custom_branch_policies': True}
        main = {'name': 'main', 'type': 'branch'}
        cases = {
            'every branch, as GitHub creates it': (None, None),
            'protected branches, which is every branch without classic protection':
                ({'protected_branches': True, 'custom_branch_policies': False}, None),
            'main and a pattern': (custom, [main, {'name': '*', 'type': 'branch'}]),
            'another branch': (custom, [{'name': 'release', 'type': 'branch'}]),
            'a tag called main': (custom, [{'name': 'main', 'type': 'tag'}]),
        }
        for name, (policy, branches) in cases.items():
            with self.subTest(name):
                # Act
                code, body = self.update_issue(self.environment_with(policy, branches))

                # Assert
                self.assertEqual(code, 0)
                self.assertIn('token-environment-open', body)
                self.assertIn(CREATE_ENVIRONMENT, body)
                self.assertIn(ALLOW_MAIN, body)

    def test_the_command_names_the_default_branch(self) -> None:
        # Act
        _, body = self.update_issue(self.environment_with(None, default_branch='develop'))

        # Assert
        self.assertIn('-f name=develop', body)

    def test_an_environment_for_the_default_branch_alone_is_fine(self) -> None:
        # Arrange
        github = self.environment_with({'protected_branches': False, 'custom_branch_policies': True},
                                       [{'name': 'main', 'type': 'branch'}])

        # Act
        code, body = self.update_issue(github)

        # Assert
        self.assertEqual((code, body), (0, ''))

    def test_a_token_without_the_environment_comes_from_the_secrets_of_the_repository(self) -> None:
        # Arrange
        github = self.environment_with(None)
        github.responses['GET ' + ENVIRONMENT_PATH] = (404, {}, {'message': 'Not Found'})

        # Act
        code, body = self.update_issue(github)

        # Assert
        self.assertEqual(code, 0)
        self.assertIn('token-environment-open', body)
        self.assertIn('not in the secrets of the repository', body)
        self.assertIn(CREATE_ENVIRONMENT, body)

    def test_an_environment_that_cannot_be_read_turns_the_run_red(self) -> None:
        # Arrange
        github = self.environment_with(None)
        github.responses['GET ' + ENVIRONMENT_PATH] = (403, {}, {'message': 'Resource not accessible by integration'})

        # Act
        code, body = self.update_issue(github)

        # Assert
        self.assertEqual(code, 1)
        self.assertIn('source:token-environment', body)
        self.assertIn('Resource not accessible by integration', body)


class NoRequiredCheckTests(MissingTestCase):
    def test_the_pull_request_stays_without_auto_merge_and_the_issue_says_which_rule_to_add(self) -> None:
        without_the_check = {'type': 'required_status_checks',
                             'parameters': {'required_status_checks': [{'context': 'Build and Test'},
                                                                       {'context': 'Device Tests (iOS Simulator)'}]}}
        cases = {
            'no ruleset, or classic branch protection alone': lambda rules: [],
            'a ruleset that requires other checks': lambda rules: [rule for rule in rules
                                                                   if rule['type'] != 'required_status_checks'] + [without_the_check],
        }
        for name, change_rules in cases.items():
            # A pull request with no required check can merge at once, before CI has run.
            for merge_state in ('BLOCKED', 'CLEAN', 'UNSTABLE'):
                with self.subTest(name, merge_state=merge_state):
                    # Arrange
                    scenario = Scenario()
                    scenario.rules = change_rules(scenario.rules)
                    scenario.facts = graphql_facts(merge_state)

                    # Act
                    approval, client = scenario.run()
                    code, body = self.issue_after(approval)

                    # Assert
                    self.assertEqual(client.write_calls(), [])
                    self.assertEqual((keys_of(approval), code), (['required-check-missing'], 0))
                    self.assertIn('requires the check `Device Tests`', body)
                    self.assertIn('Add a ruleset for `main` that requires `Device Tests`', body)

    def test_a_setting_that_is_off_is_named_at_the_same_time(self) -> None:
        # Arrange
        scenario = Scenario()
        scenario.rules = []
        scenario.facts = graphql_facts(auto_merge_allowed=False)

        # Act
        approval, _ = scenario.run()
        _, body = self.issue_after(approval)

        # Assert
        self.assertIn('required-check-missing', body)
        self.assertIn('auto-merge-not-allowed', body)

    def test_auto_merge_that_is_on_is_turned_off_also_when_the_rules_cannot_be_read_or_keep_an_old_approval(self) -> None:
        without_a_rule, unreadable, keeps_an_old_approval = Scenario(), Scenario(), Scenario()
        without_a_rule.rules = []
        rules_path = '/repos/%s/rules/branches/%s' % (REPO, BASE)
        unreadable.extra['GET ' + rules_path] = GitHubApiError('GET', rules_path, 403, 'Upgrade to GitHub Pro')
        pull_request_rule(keeps_an_old_approval)['require_last_push_approval'] = False
        for refusal, scenario in (('required-check', without_a_rule), ('branch-rules', unreadable),
                                  ('stale-approval', keeps_an_old_approval)):
            with self.subTest(refusal):
                # Arrange
                scenario.facts = graphql_facts(enabled_at='2026-11-21T08:05:00Z')

                # Act
                approval, client = scenario.run('none')

                # Assert
                self.assertEqual(approval['refusals'], [refusal])
                self.assertEqual(write_names(client), ['TurnOffAutoMerge'])
                self.assertEqual(approval['auto_merge'], 'turned-off')


class NoReviewRuleTests(MissingTestCase):
    def test_a_ruleset_that_asks_for_no_review_gets_auto_merge_and_no_approval(self) -> None:
        # Arrange
        scenario = Scenario()
        ask_for_no_review(scenario)

        # Act
        approval, client = scenario.run()
        _, body = self.issue_after(approval)

        # Assert
        self.assertEqual(write_names(client), ['TurnOnAutoMerge'])
        self.assertEqual((approval['approved'], approval['auto_merge'], body), ('not-needed', 'turned-on', ''))

    def test_approval_of_the_last_push_asks_for_an_approval_even_with_a_count_of_zero(self) -> None:
        # Arrange
        scenario = Scenario()
        pull_request_rule(scenario)['required_approving_review_count'] = 0

        # Act
        approval, client = scenario.run()

        # Assert
        self.assertEqual(write_names(client), ['TurnOnAutoMerge', 'POST %s/reviews' % PULL])
        self.assertEqual(approval['approved'], 'new')

    def test_a_green_pull_request_merges_without_an_approval(self) -> None:
        # Arrange
        scenario = Scenario()
        ask_for_no_review(scenario)
        scenario.facts = graphql_facts('CLEAN')

        # Act
        approval, client = scenario.run()

        # Assert
        self.assertEqual(write_names(client), ['PUT %s/merge' % PULL])
        self.assertTrue(approval['merged_directly'])


class MergeSettingTests(MissingTestCase):
    def test_a_setting_that_is_off_is_named_and_nothing_merges(self) -> None:
        cases = {
            'auto-merge': (dict(auto_merge_allowed=False), None, 'auto-merge-not-allowed', 'Allow auto-merge'),
            'squash in the repo': (dict(squash_merge_allowed=False), None, 'squash-merging-not-allowed',
                                   'Allow squash merging'),
            'squash in the ruleset': ({}, ['merge'], 'squash-merging-not-allowed', 'allow it in the ruleset'),
        }
        for name, (settings, allowed_methods, key, words) in cases.items():
            for merge_state in ('BLOCKED', 'CLEAN'):
                with self.subTest(name, merge_state=merge_state):
                    # Arrange
                    scenario = Scenario()
                    scenario.facts = graphql_facts(merge_state, **settings)
                    if allowed_methods:
                        pull_request_rule(scenario)['allowed_merge_methods'] = allowed_methods

                    # Act
                    approval, client = scenario.run()
                    code, body = self.issue_after(approval)

                    # Assert
                    # Approved, so that a person can merge it by hand: its author, the token's owner, can't approve it.
                    self.assertEqual(write_names(client), ['POST %s/reviews' % PULL])
                    self.assertEqual((keys_of(approval), code), ([key], 0))
                    self.assertIn(words, body)

    def test_closing_the_issue_once_is_enough_for_a_repo_that_merges_by_hand(self) -> None:
        # Arrange
        scenario = Scenario()
        scenario.facts = graphql_facts(auto_merge_allowed=False)
        approval, _ = scenario.run()
        _, body = self.issue_after(approval)
        next_pull_request = json.loads(json.dumps(approval).replace('#7', '#8'))

        # Act
        _, body_of_the_next_night = self.issue_after(next_pull_request, self.after_a_person_closed(body))

        # Assert
        self.assertIn('auto-merge-not-allowed', body)
        self.assertEqual(body_of_the_next_night, '')
        self.assertEqual(keys_of(next_pull_request), ['auto-merge-not-allowed'])

    def test_github_actions_that_may_not_approve_is_named(self) -> None:
        # Arrange
        scenario = Scenario()
        scenario.extra['POST %s/reviews' % PULL] = NOT_PERMITTED

        # Act
        approval, client = scenario.run()
        code, body = self.issue_after(approval)

        # Assert
        self.assertEqual(write_names(client), ['TurnOnAutoMerge', 'POST %s/reviews' % PULL])
        self.assertEqual((approval['approved'], approval['auto_merge'], code), ('no', 'turned-on', 0))
        self.assertEqual(keys_of(approval), ['actions-may-not-approve'])
        self.assertIn('Allow GitHub Actions to create and approve pull requests', body)

    def test_any_other_refused_approval_fails_the_step(self) -> None:
        # Arrange
        scenario = Scenario()
        scenario.extra['POST %s/reviews' % PULL] = (422, {}, {'message': 'Unprocessable Entity', 'errors': ['boom']})

        # Act & Assert
        with self.assertRaisesRegex(GitHubApiError, 'boom'):
            scenario.run()


class APersonsApprovalTests(MissingTestCase):
    def test_the_bot_gives_its_one_approval_and_says_that_a_persons_is_needed(self) -> None:
        cases = {'two approvals': dict(required_approving_review_count=2),
                 'a code owner': dict(require_code_owner_review=True),
                 'a named team': dict(required_reviewers=[{'file_patterns': ['.github/**'], 'minimum_approvals': 1,
                                                           'reviewer': {'id': 1, 'type': 'Team'}}])}
        for name, rule in cases.items():
            with self.subTest(name):
                # Arrange
                scenario = Scenario()
                pull_request_rule(scenario).update(rule)

                # Act
                approval, client = scenario.run()
                code, body = self.issue_after(approval)

                # Assert
                self.assertEqual(write_names(client), ['TurnOnAutoMerge', 'POST %s/reviews' % PULL])
                self.assertEqual((keys_of(approval), code), (['needs-a-persons-approval'], 0))
                self.assertIn("While #7 waits for a review, someone other than the token's owner has to approve it.", body)

    def test_a_review_that_only_classic_branch_protection_asks_for_is_not_waited_for_in_silence(self) -> None:
        for review_decision, expected_keys in (('REVIEW_REQUIRED', ['needs-a-persons-approval']), ('APPROVED', []), (None, [])):
            with self.subTest(review_decision):
                # Arrange
                scenario = Scenario()
                scenario.rules = [rule for rule in scenario.rules if rule['type'] != 'pull_request']
                scenario.facts = graphql_facts(review_decision=review_decision)

                # Act
                approval, client = scenario.run()

                # Assert
                # The bot can't read whether classic protection drops an approval after a push, so it gives none.
                self.assertEqual(write_names(client), ['TurnOnAutoMerge'])
                self.assertEqual(keys_of(approval), expected_keys)

    def test_a_review_that_the_bot_can_give_needs_no_person(self) -> None:
        # Arrange
        scenario = Scenario()
        scenario.facts = graphql_facts(review_decision='REVIEW_REQUIRED')

        # Act
        approval, _ = scenario.run()

        # Assert
        self.assertEqual((approval['approved'], keys_of(approval)), ('new', []))

    def test_nothing_is_said_once_the_pull_request_can_merge(self) -> None:
        for auto_merge_allowed in (True, False):
            with self.subTest(auto_merge_allowed=auto_merge_allowed):
                # Arrange
                scenario = Scenario()
                pull_request_rule(scenario)['required_approving_review_count'] = 2
                scenario.facts = graphql_facts('CLEAN', auto_merge_allowed=auto_merge_allowed)

                # Act
                approval, _ = scenario.run()

                # Assert
                self.assertNotIn('needs-a-persons-approval', [thing['key'] for thing in approval['things_to_check']])
                self.assertEqual(approval['merged_directly'], auto_merge_allowed)


class CheckNamedAfterAVersionTests(MissingTestCase):
    def approve_the_android_move(self, required_check: str) -> Tuple[Dict[str, Any], List[str]]:
        scenario = Scenario()
        move = plan_with_news()['safe_changes'][0]
        scenario.plan = {'safe_changes': [move]}
        scenario.head_texts = dict(scenario.base_texts)
        path = '.github/workflows/device-tests.yml'
        scenario.head_texts[path] = scenario.base_texts[path].replace("api-level: '37.2'", "api-level: '37.3'")
        scenario.compare['files'] = [{'filename': path, 'status': 'modified'}]
        checks = next(rule['parameters'] for rule in scenario.rules if rule['type'] == 'required_status_checks')
        checks['required_status_checks'].append({'context': required_check})
        approval, client = scenario.run()
        return approval, write_names(client)

    def test_a_required_check_that_the_change_renames_is_named(self) -> None:
        # Act
        approval, writes = self.approve_the_android_move('Device Tests (Android API 37.2)')
        _, body = self.issue_after(approval)

        # Assert
        self.assertEqual((approval['refusals'], writes), ([], ['TurnOnAutoMerge', 'POST %s/reviews' % PULL]))
        self.assertIn('requires the check `Device Tests (Android API 37.2)`, which #7 renames', body)

    def test_a_required_check_that_keeps_its_name_is_not(self) -> None:
        # Act
        approval, _ = self.approve_the_android_move('Device Tests (Android API 37.0)')

        # Assert
        self.assertEqual(approval['things_to_check'], [])


class PullRequestThatWasNotCheckedTests(MissingTestCase):
    def night_after(self, action: str, approval: Optional[Dict[str, Any]] = None) -> FakeGitHub:
        plan = decision_plan(action)
        plan['open_pull_request'] = 7
        self.write('plan', 'plan.json', plan)
        self.write('pull-request', 'decision.json', {'token': {'usable': True, 'login': 'repo-owner'}})
        if approval is not None:
            self.write('pull-request', 'approval.json', approval)
        github = issue_github([{'number': 5, 'state': 'open', 'body': '%s\n%s text' % (
            markers.ISSUE_MARKER, markers.item_marker('required-check-missing'))}])
        github.responses['PATCH %s/5' % ISSUES_PATH] = {}
        self.update_issue(github)
        return github

    def test_the_issue_about_it_stays_open_on_a_night_that_leaves_it_alone(self) -> None:
        # Act
        github = self.night_after('leave-alone')

        # Assert
        self.assertEqual(github.write_calls(), [])

    def test_the_issue_closes_once_it_was_checked_or_closed(self) -> None:
        for action, approval in (('close', None), ('open-or-update', {'things_to_check': []})):
            with self.subTest(action):
                # Act
                github = self.night_after(action, approval)

                # Assert
                self.assertEqual([call.body['state'] for call in github.write_calls()], ['closed'])


class UnreadableSourceTests(MissingTestCase):
    def test_the_issue_quotes_the_error_and_the_run_is_red(self) -> None:
        # Arrange
        plan = decision_plan('nothing')
        plan['source_problems'] = [{'key': 'source:workload-sets', 'source': 'workload-sets', 'message': 'NuGet said 503',
                                    'family': 'xcode'}]
        self.write('plan', 'plan.json', plan)

        # Act
        code, body = self.update_issue()

        # Assert
        self.assertEqual(code, 1)
        self.assertIn('`NuGet said 503`', body)


if __name__ == '__main__':
    unittest.main()
