"""The one issue that tells a person what the bot can't decide alone, kept up to date every night."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Set

from .errors import GitHubApiError
from .markdown_text import markdown_code
from .markers import (CLOSED_BY_BOT_MARKER, ISSUE_MARKER, ISSUE_TITLE, NEW_TOKEN_URL, PULL_REQUEST_JOB_NAME, TOKEN_ENVIRONMENT,
                      TOKEN_RIGHTS, TOKEN_SECRET_NAME, WORKFLOW_FILE, clean_item_key_part, has_marker, item_marker,
                      read_item_keys)
from .pull_request_text import MAX_BODY

SECTION_CHANGES = 'Changes a person must make'
SECTION_THINGS_TO_CHECK = 'Things to check'
SECTION_SOURCE_PROBLEMS = 'Problems reading sources'
SECTION_FAILURES = 'Jobs that failed'
BOT_LOGIN = 'github-actions[bot]'
PATCH_NOTICE = 'Too long for the issue: download the `plan` artifact of [run %s](%s)'

JOB_NAMES = {
    'read-latest-versions': 'Read the newest Android, Xcode and runner versions',
    'inspect-macos-runner-image': 'Inspect the macOS runner image',
    'plan-changes': 'Plan the version changes',
    'open-or-update-pull-request': PULL_REQUEST_JOB_NAME,
}
STEP_NAMES = {
    'decide': 'Check the token and decide what to do with the pull request',
    'apply': 'Apply the planned changes',
    'open_or_update': 'Open or update the pull request',
    'approve': 'Check the pull request, turn on auto-merge and approve it',
}
SOURCE_NAMES = {
    'android-system-images': 'Android system images',
    'workload-sets': 'Workload sets',
    'runner-images-readme': 'Runner images README',
    'runner-rollout-states': 'Runner rollout states',
    'pinned-versions': 'Pinned versions',
    'bump-pull-request': 'Bump pull request state',
    'change-validator': 'Change validator',
}
TOKEN_PROBLEMS = {
    'missing': 'is missing',
    'malformed': 'has a line break, a space or another character no token has',
    'rejected': 'was rejected',
    'no-push-access': 'has no push access',
}
PATCH_FILE_OF_UNOPENED_BUMP = 'changes.patch'
# A person's close must never turn the bot off, so these stay listed (and the run red) while the problem lasts.
KEY_PREFIXES_THAT_TURN_THE_RUN_RED = ('source:', 'failed-', 'token-unusable:')
_UPDATED_BY_LINE = re.compile(r'Updated by \[run [^\]]*\]\([^)]*\) on [^\n]*? UTC\.')
_FAILURES_SECTION = re.compile(r'\n*### ' + re.escape(SECTION_FAILURES) + r' ###\n.*\Z', re.DOTALL)


def _first_sentence_outside_code_spans(text: str) -> str:
    """Cutting inside a code span would leave it open, and the text after it would render as live Markdown."""
    inside_code_span = False
    for position, character in enumerate(text):
        if character == '`':
            inside_code_span = not inside_code_span
        elif (not inside_code_span and character in '.!?' and position + 1 < len(text)
              and text[position + 1].isspace()):
            return text[:position + 1]
    return text


@dataclass
class IssueItem:
    """For a change a person must make, text is the reason and steps are numbered; elsewhere text is the whole bullet."""

    key: str
    section: str
    text: str
    title: str = ''
    steps: List[str] = field(default_factory=list)
    patch: Optional[str] = None

    def summary(self) -> str:
        words = self.title or self.text
        return _first_sentence_outside_code_spans(words.strip()).replace('\n', ' ')


@dataclass
class Items:
    changes_for_a_person: List[IssueItem] = field(default_factory=list)
    things_to_check: List[IssueItem] = field(default_factory=list)
    source_problems: List[IssueItem] = field(default_factory=list)
    failures: List[IssueItem] = field(default_factory=list)
    plan_available: bool = True
    open_pull_request_was_not_checked: bool = False

    def everything(self) -> List[IssueItem]:
        return self.changes_for_a_person + self.things_to_check + self.source_problems + self.failures

    def without_keys(self, dismissed_keys: Set[str]) -> 'Items':
        def keep(items: List[IssueItem]) -> List[IssueItem]:
            return [item for item in items if item.key not in dismissed_keys]
        return Items(keep(self.changes_for_a_person), keep(self.things_to_check), keep(self.source_problems),
                     keep(self.failures), self.plan_available, self.open_pull_request_was_not_checked)

    def reports_a_problem_that_turns_the_run_red(self) -> bool:
        return any(item.key.startswith(KEY_PREFIXES_THAT_TURN_THE_RUN_RED) for item in self.everything())


def _text_of(token_status: Mapping[str, Any]) -> str:
    return TOKEN_PROBLEMS.get(str(token_status.get('reason')), 'is unusable')


def token_environment_commands(default_branch: str) -> List[str]:
    environment = 'repos/{owner}/{repo}/environments/%s' % TOKEN_ENVIRONMENT
    return [
        'gh api -X PUT "%s" -F "deployment_branch_policy[protected_branches]=false" '
        '-F "deployment_branch_policy[custom_branch_policies]=true"' % environment,
        'gh api -X POST "%s/deployment-branch-policies" -f name=%s' % (environment, default_branch),
        'gh secret set %s --env %s' % (TOKEN_SECRET_NAME, TOKEN_ENVIRONMENT),
    ]


def _shell_block(commands: List[str], indent: str) -> str:
    """The indent keeps the block inside the list item that it belongs to."""
    return '\n'.join(indent + line for line in ['```shell'] + commands + ['```'])


_RUN_AGAIN = 'run the workflow again (Actions > Nightly newest Xcode and OS > Run workflow)'


def _unopened_bump_item(plan: Mapping[str, Any], key_prefix: str, title: str, cause: str, token_step: str,
                        patch: Optional[str]) -> IssueItem:
    safe_changes = plan.get('safe_changes') or []
    rows = ['| File | Change |', '|---|---|']
    for change in safe_changes:
        rows.append('| %s | %s |' % (markdown_code(change.get('file'), in_table=True),
                                    markdown_code(change.get('description'), in_table=True)))
    why = '%s, so these changes didn\'t become a pull request:\n\n%s' % (cause, '\n'.join(rows))
    steps = [token_step, 'Or apply the patch by hand and open a pull request.']
    return IssueItem(key=key_prefix + ':' + str(plan.get('change_list_key') or ''), section=SECTION_CHANGES,
                     text=why, title=title, steps=steps, patch=patch)


def _new_token_step(plan: Mapping[str, Any]) -> str:
    return ('Give the bot a token. [Create a fine-grained personal access token](%s) with %s. Then run these in your repo, '
            'and %s:\n\n%s' % (NEW_TOKEN_URL, TOKEN_RIGHTS, _RUN_AGAIN,
                                _shell_block(token_environment_commands(plan['base']), '   ')))


_TOKEN_RIGHTS_STEP = ('Give the token %s, or store a new one with `gh secret set %s --env %s`. Then %s.'
                      % (TOKEN_RIGHTS, TOKEN_SECRET_NAME, TOKEN_ENVIRONMENT, _RUN_AGAIN))


def _items_from_plan(plan: Mapping[str, Any]) -> Items:
    items = Items()
    for thing in plan.get('things_to_check') or []:
        items.things_to_check.append(IssueItem(key=thing['key'], section=SECTION_THINGS_TO_CHECK, text=thing['text']))
    for problem in plan.get('source_problems') or []:
        source = str(problem.get('source', ''))
        label = SOURCE_NAMES.get(source)
        if label is None and source.startswith('macos-runner-image:'):
            label = 'macOS runner image ' + source.split(':', 1)[1]
        text = '%s: %s. Nothing was changed from this source tonight.' % (
            label or source, markdown_code(problem.get('message')))
        items.source_problems.append(IssueItem(key=problem['key'], section=SECTION_SOURCE_PROBLEMS, text=text))
    return items


def _add_things_to_check(items: Items, report: Optional[Mapping[str, Any]]) -> None:
    already_listed = {item.key for item in items.things_to_check}
    for thing in (report or {}).get('things_to_check') or []:
        if thing['key'] not in already_listed:
            already_listed.add(thing['key'])
            items.things_to_check.append(IssueItem(key=thing['key'], section=SECTION_THINGS_TO_CHECK,
                                                   text=thing['text']))


def _failed_step_key(outcome_name: str) -> str:
    return 'failed-step:' + outcome_name.replace('_', '-')


def collect_items(plan: Optional[Mapping[str, Any]], decision: Optional[Mapping[str, Any]],
                  approval: Optional[Mapping[str, Any]], step_outcomes: Optional[Mapping[str, Any]],
                  job_results: Optional[Mapping[str, Any]], patch: Optional[str] = None) -> Items:
    items = _items_from_plan(plan) if plan else Items(plan_available=False)
    _add_things_to_check(items, decision)
    _add_things_to_check(items, approval)

    if plan and plan.get('open_pull_request') and plan.get('pull_request_action') != 'close' and approval is None:
        items.open_pull_request_was_not_checked = True

    safe_changes = (plan or {}).get('safe_changes') or []
    token_status = (decision or {}).get('token') or {}
    if plan and safe_changes and decision and token_status.get('usable') is False:
        cause = 'The token in `%s` %s' % (TOKEN_SECRET_NAME, _text_of(token_status))
        items.changes_for_a_person.append(_unopened_bump_item(
            plan, 'bump-not-opened', "Open the bump the bot couldn't open", cause, _new_token_step(plan), patch))

    outcomes = step_outcomes or {}
    if plan and safe_changes and outcomes.get('open_or_update') == 'failure':
        cause = 'The push, or opening the pull request, failed (%(log)s)'
        items.changes_for_a_person.append(_unopened_bump_item(
            plan, 'bump-not-pushed', "Open the bump the bot couldn't push", cause, _TOKEN_RIGHTS_STEP, patch))

    for job_id, result in (job_results or {}).items():
        outcome = result.get('result') if isinstance(result, Mapping) else result
        if outcome == 'failure':
            text = 'The job %s failed (%%(log)s).' % markdown_code(JOB_NAMES.get(job_id, job_id))
            # This one job writes: a step of it can fail after the branch was pushed.
            if job_id != 'open-or-update-pull-request':
                text += ' Nothing was changed.'
            items.failures.append(IssueItem(key='failed-job:' + job_id, section=SECTION_FAILURES, text=text))
    for outcome_name, step_title in STEP_NAMES.items():
        if outcomes.get(outcome_name) == 'failure':
            text = 'The step %s of the bump job failed (%%(log)s).' % markdown_code(step_title)
            # This item comes back while the push fails, also after a person closed the issue, so it names the rights too.
            if outcome_name == 'open_or_update':
                text += ' If GitHub refused it, the token lacks a right: it needs %s.' % TOKEN_RIGHTS
            items.failures.append(IssueItem(key=_failed_step_key(outcome_name), section=SECTION_FAILURES, text=text))
    for item in items.everything():
        item.key = clean_item_key_part(item.key)
    return items


def _run_id_of(run_url: str) -> str:
    return run_url.rstrip('/').rsplit('/', 1)[-1]


def _workflow_url_of(run_url: str) -> str:
    return run_url.split('/actions/runs/')[0] + '/actions/workflows/' + WORKFLOW_FILE


def _timestamp(now: datetime) -> str:
    return '%04d-%02d-%02d %02d:%02d' % (now.year, now.month, now.day, now.hour, now.minute)


def _fence_around(text: str) -> str:
    longest_run = max([len(run) for run in re.findall(r'`+', text)] or [0])
    return '`' * max(3, longest_run + 1)


def _with_log_link(text: str, run_url: str) -> str:
    return text.replace('%(log)s', '[log](%s)' % run_url)


def _render_change(item: IssueItem, run_url: str, replaced_patch_notice: Optional[str]) -> str:
    lines = [item_marker(item.key), '#### %s ####' % item.title, '', _with_log_link(item.text, run_url)]
    if item.steps:
        lines.append('')
        lines.extend('%d. %s' % (number, step) for number, step in enumerate(item.steps, 1))
    if item.patch is not None:
        lines.append('')
        if replaced_patch_notice is not None:
            lines.append(replaced_patch_notice)
        else:
            fence = _fence_around(item.patch)
            lines.extend(['<details><summary>Patch</summary>', '', fence + 'diff', item.patch.rstrip('\n'), fence,
                          '', '</details>'])
    return '\n'.join(lines)


def _render_bullet(item: IssueItem, run_url: str) -> str:
    return '- %s %s' % (item_marker(item.key), _with_log_link(item.text, run_url))


def _render(items: Items, run_url: str, now: datetime, notice_for_keys: Set[str]) -> str:
    run_id = _run_id_of(run_url)
    parts = [
        ISSUE_MARKER,
        'The workflow [%s](%s) found things a person needs to act on. Updated by [run %s](%s) on %s UTC.' % (
            WORKFLOW_FILE, _workflow_url_of(run_url), run_id, run_url, _timestamp(now)),
        '',
        'Closing this issue dismisses the items listed here: the bot won\'t list them again, and opens a new issue '
        'for anything new. Problems reading sources, failed jobs and an unusable token come back while they last.',
    ]
    if items.changes_for_a_person:
        parts.extend(['', '### %s ###' % SECTION_CHANGES])
        for item in items.changes_for_a_person:
            notice = PATCH_NOTICE % (run_id, run_url) if item.key in notice_for_keys else None
            parts.extend(['', _render_change(item, run_url, notice)])
    for section, entries in ((SECTION_THINGS_TO_CHECK, items.things_to_check),
                             (SECTION_SOURCE_PROBLEMS, items.source_problems),
                             (SECTION_FAILURES, items.failures)):
        if entries:
            parts.extend(['', '### %s ###' % section, ''])
            parts.extend(_render_bullet(entry, run_url) for entry in entries)
    return '\n'.join(parts) + '\n'


def render_issue_body(items: Items, run_url: str, now: datetime, max_body: Optional[int] = None) -> str:
    limit = MAX_BODY if max_body is None else max_body
    notice_for_keys: Set[str] = set()
    body = _render(items, run_url, now, notice_for_keys)
    patched = sorted((item for item in items.changes_for_a_person if item.patch is not None),
                     key=lambda item: len(item.patch or ''), reverse=True)
    for item in patched:
        if len(body) <= limit:
            break
        notice_for_keys.add(item.key)
        body = _render(items, run_url, now, notice_for_keys)
    if len(body) > limit:
        # Last resort: GitHub rejects a longer body, and a cut-off issue is better than none.
        body = body[:limit - 1].rstrip() + '\n'
    return body


def _resolved_body(run_url: str) -> str:
    return 'Nothing needs a person as of [run %s](%s).\n\n%s\n%s\n' % (
        _run_id_of(run_url), run_url, ISSUE_MARKER, CLOSED_BY_BOT_MARKER)


def _body_after_early_failure(old_body: str, items: Items, run_url: str, now: datetime) -> str:
    """The plan is missing, so the old item blocks stay as they were and only the failures and timestamp change."""
    updated_by = 'Updated by [run %s](%s) on %s UTC.' % (_run_id_of(run_url), run_url, _timestamp(now))
    kept = _FAILURES_SECTION.sub('', old_body).rstrip('\n')
    kept = _UPDATED_BY_LINE.sub(lambda _: updated_by, kept)
    if items.failures:
        kept += '\n\n### %s ###\n\n%s' % (SECTION_FAILURES, '\n'.join(_render_bullet(item, run_url)
                                                                      for item in items.failures))
    return kept + '\n'


def _is_limited_to(github: Any, environment_path: str, environment: Mapping[str, Any], branch: str) -> bool:
    policy = environment.get('deployment_branch_policy') or {}
    # 'Protected branches only' lets every branch in when no branch has classic protection.
    if not policy.get('custom_branch_policies'):
        return False
    allowed = github.paginate(environment_path + '/deployment-branch-policies')
    return [(entry.get('type', 'branch'), entry.get('name')) for entry in allowed] == [('branch', branch)]


def _find_open_token_environment(github: Any) -> Optional[str]:
    """The text of the item, or None. An environment that a run creates by naming it lets every branch use it."""
    repository_path = '/repos/%s' % github.repo
    status, _, repository = github.get(repository_path)
    if status != 200:
        raise GitHubApiError('GET', repository_path, status, 'could not read the repository')
    default_branch = repository['default_branch']
    path = '%s/environments/%s' % (repository_path, TOKEN_ENVIRONMENT)
    status, _, environment = github.get(path)
    # 404: a run that got the token had it from the secrets of the repository, which every branch can read.
    if status not in (200, 404):
        raise GitHubApiError('GET', path, status, str((environment or {}).get('message', '')))
    if _is_limited_to(github, path, environment or {}, default_branch):
        return None
    return ("The environment `%s`, which is for the token, isn't limited to `%s`, so a workflow on another branch may read "
            'the token. Run these in your repo, remove any other branch or tag under Settings, Environments, and keep '
            'the token in this environment only, not in the secrets of the repository:\n\n%s'
            % (TOKEN_ENVIRONMENT, default_branch, _shell_block(token_environment_commands(default_branch)[:2], '  ')))


def add_token_environment_item(items: Items, github: Any) -> None:
    try:
        text = _find_open_token_environment(github)
    except GitHubApiError as error:
        items.source_problems.append(IssueItem(
            key='source:token-environment', section=SECTION_SOURCE_PROBLEMS,
            text="The bot couldn't check which branches may use the environment `%s`: %s."
                 % (TOKEN_ENVIRONMENT, markdown_code(str(error)))))
        return
    if text is not None:
        items.things_to_check.append(IssueItem(key='token-environment-open', section=SECTION_THINGS_TO_CHECK, text=text))


def _issues_path(github: Any) -> str:
    return '/repos/%s/issues' % github.repo


def _find_candidates(github: Any) -> List[Dict[str, Any]]:
    entries = github.paginate(_issues_path(github), {'state': 'all', 'creator': BOT_LOGIN, 'per_page': 100})
    return [entry for entry in entries
            if 'pull_request' not in entry and has_marker(entry.get('body'), ISSUE_MARKER)]


def _dismissed_keys(candidates: List[Dict[str, Any]]) -> Set[str]:
    dismissed: Set[str] = set()
    for candidate in candidates:
        body = candidate.get('body')
        if candidate.get('state') != 'closed' or has_marker(body, CLOSED_BY_BOT_MARKER):
            continue
        for key in read_item_keys(body):
            if not key.startswith(KEY_PREFIXES_THAT_TURN_THE_RUN_RED):
                dismissed.add(key)
    return dismissed


def _comment_about_new_items(items: List[IssueItem], run_url: str) -> str:
    lines = ['New since the last run ([run %s](%s)):' % (_run_id_of(run_url), run_url), '']
    lines.extend('- ' + item.summary().replace('%(log)s', 'log') for item in items)
    return '\n'.join(lines)


def _write(github: Any, method: str, path: str, body: Mapping[str, Any]) -> Any:
    """The client returns a refusal like any answer, and a run must not say that it wrote what GitHub refused."""
    send = github.post if method == 'POST' else github.patch
    status, _, data = send(path, body)
    if not 200 <= status < 300:
        raise GitHubApiError(method, path, status, str((data or {}).get('message', '')))
    return data


def _close_older_duplicates(github: Any, older_open_issues: List[Dict[str, Any]], issues_path: str) -> None:
    """A create that timed out and was retried can leave two open issues; closed by the bot, they dismiss nothing."""
    for older in older_open_issues:
        body = (older.get('body') or '').rstrip('\n') + '\n\n' + CLOSED_BY_BOT_MARKER + '\n'
        _write(github, 'PATCH', '%s/%s' % (issues_path, older['number']),
               {'body': body, 'state': 'closed', 'state_reason': 'not_planned'})


def sync_issue(github: Any, items: Items, run_url: str, now: datetime) -> Dict[str, Any]:
    result: Dict[str, Any] = {'action': 'none', 'number': None, 'commented': False, 'closed': False,
                              'exit_code': 1 if items.reports_a_problem_that_turns_the_run_red() else 0}
    candidates = _find_candidates(github)
    current = items.without_keys(_dismissed_keys(candidates))
    open_candidates = sorted((entry for entry in candidates if entry.get('state') == 'open'),
                             key=lambda entry: entry.get('number', 0))
    issues_path = _issues_path(github)

    if not open_candidates:
        if current.everything():
            body = render_issue_body(current, run_url, now)
            created = _write(github, 'POST', issues_path, {'title': ISSUE_TITLE, 'body': body})
            result.update(action='created', number=(created or {}).get('number'))
        return result

    issue = open_candidates[-1]
    _close_older_duplicates(github, open_candidates[:-1], issues_path)
    number = issue['number']
    path = '%s/%s' % (issues_path, number)
    old_body = issue.get('body') or ''
    result['number'] = number

    if not items.plan_available:
        body = _body_after_early_failure(old_body, current, run_url, now)
    elif items.open_pull_request_was_not_checked and not items.everything():
        # What the issue says about that pull request may still hold, so 'nothing needs a person' could be wrong.
        return result
    elif not current.everything():
        _write(github, 'PATCH', path, {'body': _resolved_body(run_url), 'state': 'closed', 'state_reason': 'completed'})
        result.update(action='resolved', closed=True)
        return result
    else:
        body = render_issue_body(current, run_url, now)

    _write(github, 'PATCH', path, {'body': body})
    result['action'] = 'updated'
    old_keys = set(read_item_keys(old_body))
    new_items = [item for item in current.everything() if item.key not in old_keys]
    if new_items:
        _write(github, 'POST', path + '/comments', {'body': _comment_about_new_items(new_items, run_url)})
        result['commented'] = True
    return result
