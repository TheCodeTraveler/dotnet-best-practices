"""Turns on auto-merge for the bump pull request and approves it if the ruleset asks for a review, but only for a commit that
holds exactly the planned changes, and only when the ruleset requires the check that judges them.

Every call here uses the GITHUB_TOKEN client. That identity is not the pull request's author or pusher, so its approval
counts under "approval of the most recent push", and it is not a ruleset bypass actor, so GitHub still enforces every rule.
"""
from __future__ import annotations

import base64
import binascii
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from .change_validator import validate_changes
from .android_levels import ANDROID_PIN
from .data_types import SafeChange, ThingToCheck
from .errors import GitHubApiError
from .line_editor import apply_changes_to_texts
from .markers import COMMIT_TRAILER, PIN_FILES, WORKFLOW_FILE
from .pinned_versions import ANDROID_CHECK_NAME, REQUIRED_CHECK_NAME
from .required_checks import (asks_for_a_persons_approval, asks_for_an_approval, drops_approvals_after_a_push,
                              read_branch_rules)
from .version_numbers import parse_utc

APPROVER_LOGIN = 'github-actions[bot]'
HEAD_READ_ATTEMPTS = 3
SECONDS_BETWEEN_HEAD_READS = 5
MERGEABLE_NOW_STATES = ('CLEAN', 'HAS_HOOKS', 'UNSTABLE')
MERGEABLE_NOW_ERROR_WORDS = ('clean status', 'unstable status', 'has_hooks status')
AUTO_MERGE_EVENTS_ON = ('auto_merge_enabled', 'auto_squash_enabled', 'auto_rebase_enabled')
AUTO_MERGE_EVENT_OFF = 'auto_merge_disabled'
REVIEW_REQUIRED = 'REVIEW_REQUIRED'
NOT_PERMITTED_TO_APPROVE = 'not permitted to approve'
REFUSALS_THAT_KEEP_AUTO_MERGE_ON = ('threads', 'conflicts', 'hold')

REFUSAL_REASONS: Dict[str, str] = {
    'state': 'the pull request is not open, is a draft, or does not target the base branch',
    'author': "the pull request was not opened by the token owner",
    'branch': "the pull request does not come from the bot's branch in this repository",
    'head': "the pull request's newest commit is not the one the push step reported",
    'commits': 'the pull request does not hold exactly one commit made by the bot with its trailer',
    'base': 'the commit is not built directly on the base commit this run planned from',
    'files': 'the pull request changes a file that is not one of the two version files',
    'exact-changes': 'the files differ from the planned version changes',
    'validator': 'an edit is not one the bot is allowed to make on its own',
    'threads': 'a review conversation is not resolved',
    'conflicts': 'the pull request has merge conflicts',
    'branch-rules': 'the branch rules could not be read',
    'required-check': 'no ruleset requires the check `%s`' % REQUIRED_CHECK_NAME,
    'stale-approval': 'an approval would still count after a later push',
    'hold': 'a person turned auto-merge off',
}

# REST shows the merge settings only to an admin or a maintainer; GraphQL shows them to every reader.
_READ_PULL_REQUEST_FACTS = """
query ReadPullRequestFacts($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    autoMergeAllowed
    squashMergeAllowed
    pullRequest(number: $number) {
      id
      isDraft
      mergeable
      mergeStateStatus
      reviewDecision
      autoMergeRequest { enabledAt }
      commits(last: 1) { nodes { commit { committedDate } } }
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { isResolved }
      }
    }
  }
}
"""
_TURN_ON_AUTO_MERGE = """
mutation TurnOnAutoMerge($id: ID!, $sha: GitObjectID!) {
  enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: SQUASH, expectedHeadOid: $sha}) {
    pullRequest { autoMergeRequest { enabledAt } }
  }
}
"""
_TURN_OFF_AUTO_MERGE = """
mutation TurnOffAutoMerge($id: ID!) {
  disablePullRequestAutoMerge(input: {pullRequestId: $id}) {
    pullRequest { autoMergeRequest { enabledAt } }
  }
}
"""


@dataclass
class CheckResult:
    refusals: List[str]
    pull_request_facts: Dict[str, Any]
    refusal_details: Dict[str, List[str]] = field(default_factory=dict)


def _get_ok(github: Any, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    status, _, data = github.get(path, params)
    if status != 200:
        message = data.get('message', '') if isinstance(data, dict) else ''
        raise GitHubApiError('GET', path, status, message)
    return data


def _read_pull_request(github: Any, number: int, head_sha: str, sleep: Callable[[float], None]) -> Dict[str, Any]:
    """GitHub can move a pull request's head a moment after the push, and a refusal here would cost a whole night."""
    path = '/repos/%s/pulls/%d' % (github.repo, number)
    pull_request: Dict[str, Any] = {}
    for attempt in range(HEAD_READ_ATTEMPTS):
        if attempt > 0:
            sleep(SECONDS_BETWEEN_HEAD_READS)
        pull_request = _get_ok(github, path)
        if (pull_request.get('head') or {}).get('sha') == head_sha:
            break
    return pull_request


def _read_graphql_facts(github: Any, number: int) -> Dict[str, Any]:
    owner, name = github.repo.split('/', 1)
    unresolved_threads = 0
    after: Optional[str] = None
    while True:
        data = github.graphql(_READ_PULL_REQUEST_FACTS, {'owner': owner, 'name': name, 'number': number, 'after': after})
        repository = data['repository']
        pull_request = repository['pullRequest']
        threads = pull_request['reviewThreads']
        unresolved_threads += sum(1 for thread in threads['nodes'] if not thread['isResolved'])
        if not threads['pageInfo']['hasNextPage']:
            break
        after = threads['pageInfo']['endCursor']
    commits = (pull_request.get('commits') or {}).get('nodes') or []
    auto_merge = pull_request.get('autoMergeRequest')
    return {
        'node_id': pull_request['id'],
        'is_draft': bool(pull_request.get('isDraft')),
        'mergeable': pull_request.get('mergeable'),
        'merge_state_status': pull_request.get('mergeStateStatus'),
        'review_decision': pull_request.get('reviewDecision'),
        'auto_merge_enabled_at': auto_merge['enabledAt'] if auto_merge else None,
        'head_committed_date': commits[0]['commit']['committedDate'] if commits else None,
        'unresolved_threads': unresolved_threads,
        'auto_merge_allowed': repository['autoMergeAllowed'],
        'squash_merge_allowed': repository['squashMergeAllowed'],
    }


def _read_pin_file(github: Any, path: str, ref: str) -> str:
    data = _get_ok(github, '/repos/%s/contents/%s' % (github.repo, path), {'ref': ref})
    try:
        return base64.b64decode(data['content']).decode('utf-8')
    except (KeyError, TypeError, binascii.Error, UnicodeDecodeError) as error:
        raise GitHubApiError('GET', path, 200, 'could not decode the file at %s: %s' % (ref, error))


def _read_pin_files(github: Any, ref: str) -> Dict[str, str]:
    return {path: _read_pin_file(github, path, ref) for path in PIN_FILES}


def _latest_auto_merge_event_is_a_persons_turn_off(timeline: List[Dict[str, Any]]) -> bool:
    latest: Optional[Dict[str, Any]] = None
    for event in timeline:
        if event.get('event') in AUTO_MERGE_EVENTS_ON or event.get('event') == AUTO_MERGE_EVENT_OFF:
            latest = event
    if latest is None or latest.get('event') != AUTO_MERGE_EVENT_OFF:
        return False
    return (latest.get('actor') or {}).get('type') != 'Bot'


def _planned_changes(plan: Any) -> List[SafeChange]:
    plan_fields = plan if isinstance(plan, dict) else plan.to_json()
    return [change if isinstance(change, SafeChange) else SafeChange.from_json(change)
            for change in plan_fields.get('safe_changes', [])]


class CommitProblems(NamedTuple):
    about_the_commit: List[str]
    about_its_base: List[str]


def _commit_problems(commits: List[Dict[str, Any]], owner_login: str, base_sha: str, head_sha: str) -> CommitProblems:
    commit_problems: List[str] = []
    base_problems: List[str] = []
    if len(commits) != 1:
        return CommitProblems(['the pull request has %d commits, not one' % len(commits)], [])
    commit = commits[0]
    if commit.get('sha') != head_sha:
        commit_problems.append('the one commit is %r, not the head %r' % (commit.get('sha'), head_sha))
    message_lines = [line.rstrip('\r') for line in str((commit.get('commit') or {}).get('message', '')).split('\n')]
    if COMMIT_TRAILER not in message_lines:
        commit_problems.append('the commit message has no "%s" line' % COMMIT_TRAILER)
    author_login = (commit.get('author') or {}).get('login') or ''
    if author_login.lower() != owner_login.lower():
        commit_problems.append('the commit was made by %r, not by %r' % (author_login, owner_login))
    parents = [parent.get('sha') for parent in commit.get('parents') or []]
    if parents != [base_sha]:
        base_problems.append('the commit has parents %s, not only %s' % (parents, base_sha))
    return CommitProblems(commit_problems, base_problems)


def _what_the_rules_and_settings_ask(rules: Dict[str, Any], facts: Dict[str, Any],
                                     changes: List[SafeChange]) -> Dict[str, Any]:
    known = rules['status'] == 'ok'
    required_checks = rules['required_checks'] if known else []
    # Only GitHub's own answer shows a review that classic branch protection asks for.
    review_beyond_the_ruleset = (known and not asks_for_an_approval(rules)
                                 and facts['review_decision'] == REVIEW_REQUIRED)
    versioned_names = [ANDROID_CHECK_NAME % change.old for change in changes if change.pin == ANDROID_PIN]
    return {
        'approval_is_required': known and asks_for_an_approval(rules),
        'persons_approval_is_required': known and (asks_for_a_persons_approval(rules) or review_beyond_the_ruleset),
        'auto_merge_is_allowed': facts['auto_merge_allowed'],
        'squash_merge_is_allowed': facts['squash_merge_allowed'] and (not known or rules['allows_squash_merges']),
        'required_checks_the_change_renames': [name for name in versioned_names if name in required_checks],
    }


def check_before_approving(github: Any, plan: Any, decision: Any, pull_request: int, head_sha: str, operation: str,
                           base: str, base_sha: str, bot_branch: str,
                           sleep: Callable[[float], None] = time.sleep) -> CheckResult:
    owner_login = decision.token.login if hasattr(decision, 'token') else decision['token']['login']
    repo = github.repo
    refusal_details: Dict[str, List[str]] = {}

    def refuse(code: str, *details: str) -> None:
        refusal_details.setdefault(code, []).extend(details or (REFUSAL_REASONS[code],))

    pull = _read_pull_request(github, pull_request, head_sha, sleep)
    commits = github.paginate('/repos/%s/pulls/%d/commits' % (repo, pull_request))
    compare = _get_ok(github, '/repos/%s/compare/%s...%s' % (repo, base, head_sha))
    reviews = github.paginate('/repos/%s/pulls/%d/reviews' % (repo, pull_request))
    timeline = github.paginate('/repos/%s/issues/%d/timeline' % (repo, pull_request))
    rules = read_branch_rules(github, base)
    graphql_facts = _read_graphql_facts(github, pull_request)
    base_texts = _read_pin_files(github, base_sha)
    head_texts = _read_pin_files(github, head_sha)

    head_repository = ((pull.get('head') or {}).get('repo') or {}).get('full_name')
    if pull.get('state') != 'open' or graphql_facts['is_draft'] or pull.get('draft') or (pull.get('base') or {}).get('ref') != base:
        refuse('state')
    if not owner_login or ((pull.get('user') or {}).get('login') or '').lower() != owner_login.lower():
        refuse('author', 'the pull request was opened by %r, not by the token owner %r'
               % ((pull.get('user') or {}).get('login'), owner_login))
    if (pull.get('head') or {}).get('ref') != bot_branch or head_repository != repo:
        refuse('branch', "the pull request comes from %r in %r, not from %r in %r"
               % ((pull.get('head') or {}).get('ref'), head_repository, bot_branch, repo))
    if (pull.get('head') or {}).get('sha') != head_sha:
        refuse('head', "the pull request's newest commit is %r, not %r" % ((pull.get('head') or {}).get('sha'), head_sha))

    commit_problems, parent_problems = _commit_problems(commits, owner_login, base_sha, head_sha)
    if commit_problems:
        refuse('commits', *commit_problems)
    merge_base = (compare.get('merge_base_commit') or {}).get('sha')
    if parent_problems or merge_base != base_sha:
        refuse('base', *(parent_problems or ['the merge base is %r, not %r' % (merge_base, base_sha)]))

    changed_files = compare.get('files') or []
    unexpected_files = [entry.get('filename') for entry in changed_files
                        if entry.get('filename') not in PIN_FILES or entry.get('status') != 'modified']
    if unexpected_files:
        refuse('files', 'the pull request changes %s' % ', '.join(str(name) for name in unexpected_files))

    changes = _planned_changes(plan)
    try:
        expected_texts = apply_changes_to_texts(base_texts, changes)
    except ValueError as error:
        refuse('exact-changes', 'the planned changes do not apply to %s: %s' % (base_sha[:7], error))
    else:
        differing = [path for path in PIN_FILES if expected_texts[path] != head_texts[path]]
        if differing:
            refuse('exact-changes', 'differs from the planned changes: %s' % ', '.join(differing))

    validator_problems = validate_changes(base_texts, head_texts)
    if validator_problems:
        refuse('validator', *validator_problems)

    if graphql_facts['unresolved_threads']:
        refuse('threads', '%d review conversation(s) are not resolved' % graphql_facts['unresolved_threads'])
    if graphql_facts['mergeable'] in (False, 'CONFLICTING'):
        refuse('conflicts')
    if rules['status'] != 'ok':
        refuse('branch-rules', 'the branch rules could not be read: %s' % rules['error'])
    else:
        # Without the required check, GitHub would merge before CI has run.
        if REQUIRED_CHECK_NAME not in rules['required_checks']:
            refuse('required-check')
        if asks_for_an_approval(rules) and not drops_approvals_after_a_push(rules):
            refuse('stale-approval')
    if _latest_auto_merge_event_is_a_persons_turn_off(timeline):
        refuse('hold')

    approved_at_head = any((review.get('user') or {}).get('login') == APPROVER_LOGIN
                           and review.get('state') == 'APPROVED' and review.get('commit_id') == head_sha
                           for review in reviews)
    # created and updated are older heads by definition; enabledAt is GitHub's clock and committedDate the runner's.
    armed_for_this_head = False
    if operation == 'none' and graphql_facts['auto_merge_enabled_at'] and graphql_facts['head_committed_date']:
        armed_for_this_head = parse_utc(graphql_facts['auto_merge_enabled_at']) > parse_utc(graphql_facts['head_committed_date'])
    facts = dict(graphql_facts)
    facts.update(_what_the_rules_and_settings_ask(rules, graphql_facts, changes))
    facts.update({'number': pull_request, 'head_sha': head_sha, 'operation': operation,
                  'auto_merge_is_on': graphql_facts['auto_merge_enabled_at'] is not None,
                  'auto_merge_armed_for_this_head': armed_for_this_head,
                  'approved_at_head': approved_at_head})
    return CheckResult(refusals=[code for code in REFUSAL_REASONS if code in refusal_details], pull_request_facts=facts,
                       refusal_details=refusal_details)


def turn_off_auto_merge(github: Any, node_id: str) -> None:
    github.graphql(_TURN_OFF_AUTO_MERGE, {'id': node_id})


def turn_on_auto_merge(github: Any, node_id: str, head_sha: str) -> str:
    """'mergeable-now' is GitHub's answer for a pull request that can already merge and so can't be armed."""
    try:
        github.graphql(_TURN_ON_AUTO_MERGE, {'id': node_id, 'sha': head_sha})
    except GitHubApiError as error:
        text = error.message.lower()
        if any(words in text for words in MERGEABLE_NOW_ERROR_WORDS):
            return 'mergeable-now'
        raise
    return 'turned-on'


def _refusal_text(data: Any) -> str:
    """A 422 says only 'Unprocessable Entity' in `message`; the reason is in `errors`."""
    if not isinstance(data, dict):
        return ''
    errors = [str(error.get('message', error)) if isinstance(error, dict) else str(error)
              for error in data.get('errors') or []]
    return '; '.join([str(data.get('message', ''))] + errors)


def approve(github: Any, number: int, head_sha: str, run_url: str, base: str, base_sha: str) -> None:
    body = ('Approved by %s: this pull request holds exactly the planned '
            'version changes, on %s %s. %s' % (WORKFLOW_FILE, base, base_sha[:7], run_url))
    status, _, data = github.post('/repos/%s/pulls/%d/reviews' % (github.repo, number),
                                  {'commit_id': head_sha, 'event': 'APPROVE', 'body': body})
    if not 200 <= status < 300:
        raise GitHubApiError('POST', '/repos/%s/pulls/%d/reviews' % (github.repo, number), status, _refusal_text(data))


def merge_now(github: Any, number: int, head_sha: str) -> Tuple[bool, str]:
    """Passing the sha makes GitHub refuse a merge of any commit other than the one the checks vouched for."""
    path = '/repos/%s/pulls/%d/merge' % (github.repo, number)
    status, _, data = github.put(path, {'sha': head_sha, 'merge_method': 'squash'})
    message = str(data.get('message', '')) if isinstance(data, dict) else ''
    if 200 <= status < 300:
        return True, message
    if status in (403, 405, 409, 422):
        return False, message or 'status %d' % status
    raise GitHubApiError('PUT', path, status, message)


_CLOSE_FOR_A_FRESH_ONE = 'close it and run the workflow with `reopen-rejected` for a fresh one'

_REFUSAL_ACTIONS: Dict[str, str] = {
    'state': 'Mark #%(n)d ready for review and aim it at the base branch, or close it.',
    'author': 'Review and merge #%(n)d yourself, or ' + _CLOSE_FOR_A_FRESH_ONE + '.',
    'branch': 'Review and merge #%(n)d yourself, or ' + _CLOSE_FOR_A_FRESH_ONE + '.',
    'head': 'Look at the newest commit on #%(n)d; the bot tries again on its next run.',
    'commits': 'Check the commits on #%(n)d, then merge it yourself, or ' + _CLOSE_FOR_A_FRESH_ONE + '.',
    'base': "Wait for the bot's next run, which checks #%(n)d again on the newest base, or merge it yourself.",
    'files': 'Review the extra file changes on #%(n)d, then merge it yourself or close it.',
    'exact-changes': 'Review the changes in #%(n)d, then merge it yourself, or ' + _CLOSE_FOR_A_FRESH_ONE + '.',
    'validator': 'Review the changes in #%(n)d, then merge it yourself, or ' + _CLOSE_FOR_A_FRESH_ONE + '.',
    'threads': 'Resolve the open review conversations on #%(n)d (%(k)d left).',
    'conflicts': "Wait for the bot's next run, which rebuilds #%(n)d on the newest base; resolving the conflicts by hand makes the bot stop updating it.",
    'branch-rules': 'Check that the branch rules can be read; the bot tries #%(n)d again on its next run.',
}

# Their keys have no pull request number: whoever wants to merge by hand closes the issue once.
_ITEMS_FOR_A_MISSING_RULE = {
    'required-check': ('required-check-missing',
                       'No ruleset on `%(base)s` requires the check `%(check)s`, so the bot leaves auto-merge off on #%(n)d, which '
                       'could otherwise merge before CI has run. Add a ruleset for `%(base)s` that requires `%(check)s`. The bot '
                       "can't read classic branch protection."),
    'stale-approval': ('approval-survives-a-push',
                       'The ruleset on `%(base)s` asks for a review, but an approval would still count after a later push, so the '
                       "bot doesn't approve #%(n)d or turn on auto-merge. Turn on \"Require approval of the most recent "
                       'reviewable push" or "Dismiss stale pull request approvals when new commits are pushed" in the ruleset.'),
}


def _describe_refusal(number: int, codes: List[str], result: CheckResult) -> str:
    unresolved = int(result.pull_request_facts.get('unresolved_threads') or 0)
    actions = ' '.join(dict.fromkeys(_REFUSAL_ACTIONS[code] % {'n': number, 'k': unresolved} for code in codes))
    if result.refusals == ['threads']:
        facts = result.pull_request_facts
        if facts['auto_merge_is_on'] and facts['approved_at_head']:
            # GitHub keeps an approval when a push leaves the diff unchanged, so resolving the conversations merges it.
            return actions + ' It is still approved, so it then merges on its own.'
        if facts['auto_merge_is_on'] and not facts['approval_is_required']:
            return actions + ' Auto-merge is still on, so it then merges on its own.'
        if facts['approval_is_required']:
            return actions + ' The bot approves it on its next run.'
        return actions + ' The bot turns on auto-merge on its next run.'
    reasons = '; '.join('%s: %s' % (code, '; '.join(result.refusal_details[code])) for code in codes if code != 'threads')
    if not reasons:
        return actions
    return "%s The bot didn't approve #%d or turn on auto-merge, because %s." % (actions, number, reasons)


def _refusal_things_to_check(number: int, result: CheckResult, base: str) -> List[ThingToCheck]:
    things = [ThingToCheck(key, text % {'base': base, 'check': REQUIRED_CHECK_NAME, 'n': number})
              for code, (key, text) in _ITEMS_FOR_A_MISSING_RULE.items() if code in result.refusals]
    if 'hold' in result.refusals:
        things.append(ThingToCheck('pull-request-auto-merge-turned-off:%d' % number,
                                   'A person turned off auto-merge on #%d, so the bot leaves it off. Turn it back on, or close #%d.'
                                   % (number, number)))
    others = [code for code in result.refusals if code != 'hold' and code not in _ITEMS_FOR_A_MISSING_RULE]
    if others:
        things.append(ThingToCheck('pull-request-not-approved:%d:%s' % (number, others[0]),
                                   _describe_refusal(number, others, result)))
    return things


def _renamed_check_items(number: int, result: CheckResult) -> List[ThingToCheck]:
    return [ThingToCheck(
        'required-check-names-a-version:%s' % name,
        "The ruleset requires the check `%s`, which #%d renames, so that check never reports and #%d can't merge. Take it out "
        'of the ruleset: `%s` already fails when that job does.' % (name, number, number, REQUIRED_CHECK_NAME))
        for name in result.pull_request_facts['required_checks_the_change_renames']]


def _merge_setting_items(number: int, facts: Dict[str, Any]) -> List[ThingToCheck]:
    things: List[ThingToCheck] = []
    if not facts['auto_merge_is_allowed']:
        things.append(ThingToCheck(
            'auto-merge-not-allowed',
            "#%d doesn't merge by itself, because auto-merge is off. Turn on \"Allow auto-merge\" under Settings, General, "
            'or merge it yourself when its checks pass.' % number))
    if not facts['squash_merge_is_allowed']:
        things.append(ThingToCheck(
            'squash-merging-not-allowed',
            "#%d doesn't merge by itself, because the bot merges with a squash, which isn't allowed. Turn on \"Allow squash "
            'merging\" under Settings, General, and allow it in the ruleset.' % number))
    return things


def _approve_if_github_actions_may(github: Any, number: int, head_sha: str, run_url: str, base: str,
                                   base_sha: str) -> List[ThingToCheck]:
    try:
        approve(github, number, head_sha, run_url, base, base_sha)
    except GitHubApiError as error:
        if NOT_PERMITTED_TO_APPROVE not in error.message:
            raise
        return [ThingToCheck(
            'actions-may-not-approve',
            "GitHub refused the bot's approval of #%d. Turn on \"Allow GitHub Actions to create and approve pull requests\" "
            'under Settings, Actions, General (an organization can block it), or have someone other than the token\'s owner '
            'approve it.' % number)]
    return []


def approve_and_turn_on_auto_merge(github: Any, plan: Any, decision: Any, pull_request: int, head_sha: str, operation: str,
                                   base: str, base_sha: str, bot_branch: str, run_url: str = '',
                                   sleep: Callable[[float], None] = time.sleep) -> Dict[str, Any]:
    result = check_before_approving(github, plan, decision, pull_request, head_sha, operation, base, base_sha, bot_branch,
                                    sleep)
    facts = result.pull_request_facts
    node_id = facts['node_id']
    approval: Dict[str, Any] = {
        'status': 'ok', 'pull_request': pull_request, 'operation': operation, 'head_sha': head_sha,
        'refusals': list(result.refusals), 'auto_merge': 'not-turned-on', 'approved': 'no', 'merged_directly': False,
        'merge_refused_message': '', 'things_to_check': [],
    }
    things = _renamed_check_items(pull_request, result) + _merge_setting_items(pull_request, facts)

    if result.refusals:
        keeps_auto_merge_on = all(code in REFUSALS_THAT_KEEP_AUTO_MERGE_ON for code in result.refusals)
        if facts['auto_merge_is_on'] and keeps_auto_merge_on:
            approval['auto_merge'] = 'left-on'
        elif facts['auto_merge_is_on']:
            turn_off_auto_merge(github, node_id)
            approval['auto_merge'] = 'turned-off'
        things.extend(_refusal_things_to_check(pull_request, result, base))
        approval['things_to_check'] = [thing.to_json() for thing in things]
        return approval

    may_merge = facts['auto_merge_is_allowed'] and facts['squash_merge_is_allowed']
    can_merge_now = facts['merge_state_status'] in MERGEABLE_NOW_STATES
    merge_directly = may_merge and can_merge_now
    turned_off_for_older_head = False
    if may_merge and facts['auto_merge_is_on'] and not facts['auto_merge_armed_for_this_head']:
        turn_off_auto_merge(github, node_id)
        turned_off_for_older_head = True

    if may_merge and not merge_directly:
        if facts['auto_merge_armed_for_this_head']:
            approval['auto_merge'] = 'already-on'
        elif turn_on_auto_merge(github, node_id, head_sha) == 'mergeable-now':
            merge_directly = True
        else:
            approval['auto_merge'] = 'turned-on-again' if turned_off_for_older_head else 'turned-on'

    if facts['approved_at_head']:
        approval['approved'] = 'existing'
    elif not facts['approval_is_required']:
        approval['approved'] = 'not-needed'
    else:
        refused_approval = _approve_if_github_actions_may(github, pull_request, head_sha, run_url, base, base_sha)
        approval['approved'] = 'no' if refused_approval else 'new'
        things.extend(refused_approval)

    # A pull request that can merge now has every approval already.
    if facts['persons_approval_is_required'] and not (can_merge_now or merge_directly):
        things.append(ThingToCheck(
            'needs-a-persons-approval',
            "The rules on `%s` ask for an approval that the bot can't give: a second one, one by a code owner or a certain team, or "
            'one that only classic branch protection asks for. While #%d waits for a review, someone other than the token\'s '
            'owner has to approve it.' % (base, pull_request)))

    if merge_directly:
        merged, message = merge_now(github, pull_request, head_sha)
        approval['merged_directly'] = merged
        if merged:
            approval['auto_merge'] = 'merged-directly'
        else:
            approval['merge_refused_message'] = message
            things.append(ThingToCheck(
                'pull-request-ready-to-merge:%d' % pull_request,
                "#%d is ready and green, but GitHub refused GitHub Actions' merge: `%s`. A maintainer merges it."
                % (pull_request, message)))
    approval['things_to_check'] = [thing.to_json() for thing in things]
    return approval
