"""Turns everything the earlier jobs read into one night's plan: what the pull request holds and what a person must check.

The plan is the only thing the publishing jobs and the issue job read, so every decision about families, closed pull requests
and an open one that stays as it is gets made here, once.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from . import android_levels, bump_pull_request, markers, pull_request_text, runner_labels, xcode_changes
from .change_validator import validate_changes
from .data_types import FamilyPlan, PinnedVersions, RunnerImageRow, SafeChange, SourceProblem, ThingToCheck
from .errors import UnreadableSourceError
from .line_editor import apply_changes_to_texts, unified_diff
from .markdown_text import markdown_code
from .pinned_versions import ANDROID_JOB, APPLE_JOBS, WINDOWS_JOB, read_pinned_versions

ANDROID_FAMILY = android_levels.FAMILY
XCODE_FAMILY = xcode_changes.FAMILY
CHANGE_FAMILIES = (ANDROID_FAMILY, XCODE_FAMILY, runner_labels.RUNNER_LABELS_FAMILY)

PINNED_VERSIONS_PROBLEM_KEY = 'source:pinned-versions'
BRANCH_RULES_PROBLEM_KEY = 'source:branch-rules'
RUNNER_IMAGES_README_PROBLEM_KEY = 'source:runner-images-readme'
CHANGE_VALIDATOR_PROBLEM_KEY = 'source:change-validator'
PROBLEMS_THAT_LEAVE_THE_PULL_REQUEST_ALONE = (PINNED_VERSIONS_PROBLEM_KEY, bump_pull_request.SOURCE_KEY,
                                              CHANGE_VALIDATOR_PROBLEM_KEY)

OPEN_OR_UPDATE = 'open-or-update'
CLOSE = 'close'
LEAVE_ALONE = 'leave-alone'
NOTHING = 'nothing'

CHANGE_LIST_KEY_LENGTH = 12
MAX_DESCRIPTIONS_IN_A_NOTE = 5


@dataclass
class Plan:
    status: str
    run_url: str
    base: str
    base_sha: str
    bot_branch: str
    families: Dict[str, Dict[str, str]] = field(default_factory=dict)
    safe_changes: List[SafeChange] = field(default_factory=list)
    things_to_check: List[ThingToCheck] = field(default_factory=list)
    source_problems: List[SourceProblem] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    pull_request_action: str = NOTHING
    open_pull_request: Optional[int] = None
    change_list_key: str = ''
    title: str = ''
    commit_message: str = ''

    @property
    def has_source_problems(self) -> bool:
        return bool(self.source_problems)

    def to_json(self) -> Dict[str, Any]:
        return {
            'status': self.status,
            'run_url': self.run_url,
            'base': self.base,
            'base_sha': self.base_sha,
            'bot_branch': self.bot_branch,
            'families': {name: dict(state) for name, state in self.families.items()},
            'safe_changes': [change.to_json() for change in self.safe_changes],
            'things_to_check': [thing.to_json() for thing in self.things_to_check],
            'source_problems': [problem.to_json() for problem in self.source_problems],
            'notes': list(self.notes),
            'pull_request_action': self.pull_request_action,
            'open_pull_request': self.open_pull_request,
            'change_list_key': self.change_list_key,
            'title': self.title,
            'commit_message': self.commit_message,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> 'Plan':
        return cls(
            status=data['status'], run_url=data['run_url'], base=data['base'], base_sha=data['base_sha'],
            bot_branch=data['bot_branch'],
            families={name: dict(state) for name, state in data.get('families', {}).items()},
            safe_changes=[SafeChange.from_json(change) for change in data.get('safe_changes', [])],
            things_to_check=[ThingToCheck.from_json(thing) for thing in data.get('things_to_check', [])],
            source_problems=[SourceProblem.from_json(problem) for problem in data.get('source_problems', [])],
            notes=list(data.get('notes', [])),
            pull_request_action=data.get('pull_request_action', NOTHING),
            open_pull_request=data.get('open_pull_request'),
            change_list_key=data.get('change_list_key', ''),
            title=data.get('title', ''),
            commit_message=data.get('commit_message', ''),
        )


def _read_json_file(folder: str, name: str) -> Dict[str, Any]:
    path = os.path.join(folder, name)
    try:
        with open(path, 'r', encoding='utf-8-sig') as file:
            data = json.load(file)
    except (OSError, ValueError) as error:
        return {'status': 'error', 'error': '%s could not be read: %s' % (name, error)}
    if not isinstance(data, dict):
        return {'status': 'error', 'error': '%s does not hold a JSON object' % name}
    return data


def _read_software_lists(folder: str, labels_to_inspect: Mapping[str, Any]) -> Dict[str, Any]:
    """A label whose list job failed has no file; it gets an error entry so the planners report that source."""
    listings: Dict[str, Any] = {}
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if not name.endswith('.json'):
                continue
            data = _read_json_file(folder, name)
            listings[str(data.get('label') or name[:-len('.json')])] = data
    if labels_to_inspect.get('status') == 'ok':
        for label in labels_to_inspect.get('labels') or []:
            if label not in listings:
                listings[label] = {'status': 'error', 'label': label,
                                   'error': 'the software list of %s was not produced by the inspect job' % label}
    return listings


def _read_base_texts(repo_root: str) -> Dict[str, str]:
    texts: Dict[str, str] = {}
    for path in markers.PIN_FILES:
        with open(os.path.join(repo_root, *path.split('/')), 'r', encoding='utf-8', newline='') as file:
            texts[path] = file.read()
    return texts


def _add_once_by_key(existing: List[Any], additions: List[Any]) -> None:
    keys = {item.key for item in existing}
    for item in additions:
        if item.key not in keys:
            keys.add(item.key)
            existing.append(item)


def _describe_problems(problems: List[SourceProblem]) -> str:
    return 'could not read ' + ', '.join(sorted({problem.source for problem in problems}))


def _read_family_state(family_plan: FamilyPlan) -> Dict[str, str]:
    if family_plan.source_problems:
        return {'state': 'problem', 'reason': _describe_problems(family_plan.source_problems)}
    if family_plan.deferred:
        return {'state': 'deferred', 'reason': '; '.join(family_plan.deferred)}
    return {'state': 'planned', 'reason': ''}


def _why_ci_cannot_judge(job_id: str, pinned: PinnedVersions) -> str:
    return "CI can't judge a change to the job `%s`, because %s" % (job_id, pinned.not_judged_jobs[job_id])


def _why_the_jobs_are_off(job_ids: Iterable[str], pinned: PinnedVersions) -> str:
    not_judged = [_why_ci_cannot_judge(job_id, pinned) for job_id in job_ids if job_id in pinned.not_judged_jobs]
    if not_judged:
        return '; '.join(not_judged)
    return 'the workflow has no job %s' % ' or '.join(job_ids)


def _find_families_that_are_off(pinned: PinnedVersions) -> Dict[str, str]:
    reasons = {}
    if pinned.newest_android_entry is None:
        reasons[ANDROID_FAMILY] = _why_the_jobs_are_off((ANDROID_JOB,), pinned)
    if pinned.apple_label is None:
        reasons[XCODE_FAMILY] = _why_the_jobs_are_off(APPLE_JOBS, pinned)
    return reasons


def _note_what_is_off(plan: Plan, pinned: PinnedVersions, families_off: Mapping[str, str]) -> None:
    updates = {ANDROID_FAMILY: 'Android updates', XCODE_FAMILY: 'Xcode or workload set updates'}
    plan.notes.extend('No %s: %s.' % (updates[family], reason) for family, reason in families_off.items())
    moves_a_windows_label = any(occurrence.is_movable and occurrence.label.startswith('windows-')
                                for occurrence in pinned.ubuntu_and_windows_label_occurrences)
    if WINDOWS_JOB in pinned.missing_jobs and not moves_a_windows_label:
        plan.notes.append('No Windows runner label updates: %s.' % _why_the_jobs_are_off((WINDOWS_JOB,), pinned))


_WHAT_THE_BOT_SKIPS_WITHOUT = dict(
    {job_id: 'makes no Xcode or workload set updates' for job_id in APPLE_JOBS},
    **{ANDROID_JOB: 'makes no Android updates', WINDOWS_JOB: "doesn't move its runner label"})


def _report_jobs_that_ci_cannot_judge(pinned: PinnedVersions) -> List[ThingToCheck]:
    return [ThingToCheck(
        key='job-not-judged:%s' % job_id,
        text='%s. Until you change that, the bot %s.' % (_why_ci_cannot_judge(job_id, pinned), _WHAT_THE_BOT_SKIPS_WITHOUT[job_id]))
        for job_id in pinned.not_judged_jobs]


def _drop_rejected(safe_changes: List[SafeChange], rejected: List[Mapping[str, Any]], reopen_rejected: bool,
                   notes: List[str]) -> List[SafeChange]:
    if reopen_rejected or not rejected:
        return safe_changes
    closed_in = {(item['pin'], item['new']): item['pull_request'] for item in rejected}
    # The Apple label moves only with the pair in shared.env, so a closed pair leaves out both. The label alone says nothing:
    # a later pull request can have listed it with another pair.
    pair_closed_in = next((closed_in.get((change.pin, change.new)) for change in safe_changes
                           if change.kind == xcode_changes.PAIR_CHANGE_KIND), None)
    staying: List[SafeChange] = []
    for change in safe_changes:
        number = pair_closed_in if change.family == XCODE_FAMILY else closed_in.get((change.pin, change.new))
        if number is None:
            staying.append(change)
            continue
        notes.append('Left out %s: a person closed #%d without merging it. Run the workflow with `reopen-rejected` to '
                     'bring it back.' % (markdown_code(change.description), number))
    return staying


def _compute_key_of_pin_values(pin_values: Iterable[Tuple[Any, Any]]) -> str:
    lines = sorted('%s=%s' % pin_value for pin_value in pin_values)
    if not lines:
        return ''
    return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()[:CHANGE_LIST_KEY_LENGTH]


def compute_change_list_key(safe_changes: List[SafeChange]) -> str:
    return _compute_key_of_pin_values((change.pin, change.new) for change in safe_changes)


def _drop_the_failed_checks_item_when_the_bot_replaces_the_change(plan: Plan, open_pull_request: Optional[Mapping[str, Any]]) -> None:
    """The failed checks belong to the change the bot is replacing; if the new change fails too, the item comes back the next night."""
    if not open_pull_request or plan.pull_request_action not in (OPEN_OR_UPDATE, CLOSE):
        return
    open_key = _compute_key_of_pin_values((entry.get('pin'), entry.get('new')) for entry in open_pull_request.get('change_list') or [])
    if compute_change_list_key(plan.safe_changes) != open_key:
        plan.things_to_check = [thing for thing in plan.things_to_check
                                if not thing.key.startswith(bump_pull_request.CHECKS_FAILED_KEY_PREFIX)]


def _validate_safe_changes(base_texts: Mapping[str, str], safe_changes: List[SafeChange]) -> Optional[str]:
    """None when the editor's output passes the same validator the approval step runs on the pushed commit."""
    try:
        head_texts = apply_changes_to_texts(dict(base_texts), safe_changes)
    except ValueError as error:
        return 'the planned changes do not apply to the pin files: %s' % error
    problems = validate_changes(dict(base_texts), head_texts)
    if problems:
        return '; '.join(problems[:3])
    return None


def _decide_action(plan: Plan, open_pull_request: Optional[Mapping[str, Any]], reasons_to_wait: List[str]) -> str:
    person_commits = (open_pull_request or {}).get('person_commits') or []
    hit_problem = {problem.key for problem in plan.source_problems}.intersection(PROBLEMS_THAT_LEAVE_THE_PULL_REQUEST_ALONE)
    if person_commits or hit_problem or (open_pull_request and reasons_to_wait):
        return LEAVE_ALONE
    if plan.safe_changes:
        return OPEN_OR_UPDATE
    return CLOSE if open_pull_request else NOTHING


def _unreadable_pinned_versions_plan(plan: Plan, error: Exception) -> Plan:
    plan.source_problems.append(SourceProblem(
        key=PINNED_VERSIONS_PROBLEM_KEY, source='pinned-versions', message=str(error), family=''))
    for family in CHANGE_FAMILIES:
        plan.families[family] = {'state': 'problem', 'reason': 'the pinned versions could not be read'}
    plan.pull_request_action = LEAVE_ALONE
    return plan


def build_plan(latest_versions_dir: str, macos_runner_images_dir: str, repo_root: str, bump_state: Mapping[str, Any],
               base: str, base_sha: str, bot_branch: str, reopen_rejected: bool, run_url: str,
               now: datetime) -> Plan:
    plan = Plan(status='ok', run_url=run_url, base=base, base_sha=base_sha, bot_branch=bot_branch)
    try:
        pinned = read_pinned_versions(repo_root)
        base_texts = _read_base_texts(repo_root)
    except (UnreadableSourceError, OSError) as error:
        return _finish(_unreadable_pinned_versions_plan(plan, error))

    open_pull_request = bump_state.get('open') if bump_state.get('status') == 'ok' else None
    branch_rules = _read_json_file(latest_versions_dir, 'branch-rules.json')
    family_plans = _run_planners(pinned, latest_versions_dir, macos_runner_images_dir, now)
    _collect_problems_and_things(plan, bump_state, branch_rules, family_plans)

    plan.families = {family: _read_family_state(family_plans[family]) for family in CHANGE_FAMILIES}
    families_off = _find_families_that_are_off(pinned)
    plan.families.update({family: {'state': 'off', 'reason': reason} for family, reason in families_off.items()})
    _note_what_is_off(plan, pinned, families_off)
    _add_once_by_key(plan.things_to_check, _report_jobs_that_ci_cannot_judge(pinned))

    reasons_to_wait = [reason for family_plan in family_plans.values() for reason in family_plan.deferred]
    if plan.source_problems:
        reasons_to_wait.insert(0, _describe_problems(plan.source_problems))

    safe_changes = [change for family in CHANGE_FAMILIES for change in family_plans[family].safe_changes]
    safe_changes = _drop_rejected(safe_changes, bump_state.get('rejected') or [], reopen_rejected, plan.notes)
    if safe_changes:
        validator_problem = _validate_safe_changes(base_texts, safe_changes)
        if validator_problem is not None:
            plan.source_problems.append(SourceProblem(key=CHANGE_VALIDATOR_PROBLEM_KEY, source='change-validator',
                                                      message=validator_problem, family=''))
            safe_changes = []
    plan.safe_changes = safe_changes

    plan.open_pull_request = open_pull_request['number'] if open_pull_request else None
    plan.pull_request_action = _decide_action(plan, open_pull_request, reasons_to_wait)
    if open_pull_request and reasons_to_wait:
        plan.notes.append('The open pull request #%d stays as it is tonight: %s.'
                          % (plan.open_pull_request, '; '.join(reasons_to_wait)))
    _drop_the_failed_checks_item_when_the_bot_replaces_the_change(plan, open_pull_request)
    changes_that_fix_items = plan.safe_changes
    if plan.pull_request_action == LEAVE_ALONE and plan.safe_changes:
        _note_findings_not_pushed(plan)
        changes_that_fix_items = _keep_changes_for_pins_the_open_pull_request_holds(plan.safe_changes, open_pull_request)
        plan.safe_changes = []
    plan.things_to_check = runner_labels.drop_items_that_the_planned_moves_fix(plan.things_to_check, changes_that_fix_items, pinned)
    plan.things_to_check = xcode_changes.drop_items_that_the_planned_changes_fix(
        plan.things_to_check, changes_that_fix_items, pinned)
    return _finish(plan)


def _run_planners(pinned: PinnedVersions, latest_versions_dir: str, macos_runner_images_dir: str,
                  now: datetime) -> Dict[str, FamilyPlan]:
    android_json = _read_json_file(latest_versions_dir, 'android.json')
    required_xcode = _read_json_file(latest_versions_dir, 'required-xcode.json')
    runner_images = _read_json_file(latest_versions_dir, 'runner-images.json')
    labels_to_inspect = _read_json_file(latest_versions_dir, 'macos-labels-to-inspect.json')
    listings = _read_software_lists(macos_runner_images_dir, labels_to_inspect)

    family_plans = {
        ANDROID_FAMILY: android_levels.plan_android_changes(pinned, android_json),
        XCODE_FAMILY: xcode_changes.plan_xcode_changes(pinned, required_xcode, listings, runner_images, now),
    }
    if runner_images.get('status') == 'ok':
        rows = [RunnerImageRow.from_json(row) for row in runner_images.get('rows') or []]
        family_plans[runner_labels.RUNNER_LABELS_FAMILY] = runner_labels.plan_runner_label_changes(
            pinned, rows, list(runner_images.get('duplicate_labels') or []))
    else:
        unreadable = FamilyPlan(family=runner_labels.RUNNER_LABELS_FAMILY)
        unreadable.source_problems.append(SourceProblem(
            key=RUNNER_IMAGES_README_PROBLEM_KEY, source=runner_labels.RUNNER_IMAGES_README_SOURCE,
            message=str(runner_images.get('error') or 'the runner images README was not read'),
            family=runner_labels.RUNNER_LABELS_FAMILY))
        family_plans[runner_labels.RUNNER_LABELS_FAMILY] = unreadable
    return family_plans


def _collect_problems_and_things(plan: Plan, bump_state: Mapping[str, Any], branch_rules: Mapping[str, Any],
                                 family_plans: Mapping[str, FamilyPlan]) -> None:
    problems: List[SourceProblem] = []
    for family_plan in family_plans.values():
        problems.extend(family_plan.source_problems)
    if bump_state.get('status') != 'ok':
        problems.append(SourceProblem(key=bump_pull_request.SOURCE_KEY, source='bump-pull-request',
                                      message=str(bump_state.get('error') or 'the bump pull requests were not read'),
                                      family=''))
    if branch_rules.get('status') != 'ok':
        problems.append(SourceProblem(key=BRANCH_RULES_PROBLEM_KEY, source='branch-rules',
                                      message=str(branch_rules.get('error') or 'the branch rules were not read'),
                                      family=''))
    _add_once_by_key(plan.source_problems, problems)

    things: List[ThingToCheck] = []
    for family_plan in family_plans.values():
        things.extend(family_plan.things_to_check)
        for note in family_plan.notes:
            if note not in plan.notes:
                plan.notes.append(note)
    things.extend(ThingToCheck.from_json(thing) for thing in bump_state.get('things_to_check') or [])
    _add_once_by_key(plan.things_to_check, things)


def _keep_changes_for_pins_the_open_pull_request_holds(changes: List[SafeChange],
                                                       open_pull_request: Optional[Mapping[str, Any]]) -> List[SafeChange]:
    """A held move fixes its item while main still has the value that it moves from, even if tonight's target is newer."""
    held = {(entry.get('pin'), entry.get('old')) for entry in (open_pull_request or {}).get('change_list') or []}
    return [change for change in changes if (change.pin, change.old) in held]


def _note_findings_not_pushed(plan: Plan) -> None:
    descriptions = [markdown_code(change.description) for change in plan.safe_changes[:MAX_DESCRIPTIONS_IN_A_NOTE]]
    more = len(plan.safe_changes) - len(descriptions)
    plan.notes.append('Found %d change%s but pushed nothing, because the open pull request is left alone: %s%s.' % (
        len(plan.safe_changes), '' if len(plan.safe_changes) == 1 else 's', ', '.join(descriptions),
        ' and %d more' % more if more > 0 else ''))


def _finish(plan: Plan) -> Plan:
    plan.change_list_key = compute_change_list_key(plan.safe_changes)
    plan.title = pull_request_text.render_title(plan)
    plan.commit_message = pull_request_text.render_commit_message(plan)
    return plan


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as file:
        file.write(text)


def patch_of(changes: List[SafeChange], base_texts: Mapping[str, str]) -> str:
    touched = {change.file for change in changes}
    head_texts = apply_changes_to_texts({path: base_texts[path] for path in touched}, changes)
    return ''.join(unified_diff(path, base_texts[path], head_texts[path]) for path in markers.PIN_FILES if path in touched)


def write_plan_files(plan: Plan, repo_root: str, out_dir: str) -> Dict[str, str]:
    base_texts = _read_base_texts(repo_root)
    changes_patch = patch_of(plan.safe_changes, base_texts) if plan.safe_changes else ''
    body = pull_request_text.render_pull_request_body(plan)
    _write_text(os.path.join(out_dir, 'plan.json'), json.dumps(plan.to_json(), indent=2, sort_keys=True) + '\n')
    _write_text(os.path.join(out_dir, 'changes.patch'), changes_patch)
    _write_text(os.path.join(out_dir, 'pull-request-body.md'), body)
    _write_text(os.path.join(out_dir, 'commit-message.txt'), plan.commit_message)
    _write_text(os.path.join(out_dir, 'title.txt'), plan.title)
    _write_text(os.path.join(out_dir, 'summary.md'),
                pull_request_text.render_run_summary(plan, changes_patch=changes_patch, pull_request_body=body))
    return {
        'has-source-problems': 'true' if plan.has_source_problems else 'false',
        'pull-request-action': plan.pull_request_action,
        'change-list-key': plan.change_list_key,
    }
