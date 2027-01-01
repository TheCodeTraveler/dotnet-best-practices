"""Plans the Xcode edits: the pair in shared.env that the bot may change itself, and the move to a new xcode-NN label."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .data_types import (ChangeForAPerson, FamilyPlan, PinnedVersions, RolloutState, SafeChange, SourceProblem,
                         ThingToCheck)
from .markdown_text import markdown_code
from .pinned_versions import SHARED_ENV_FILE, WORKLOAD_SET_KEY, XCODE_VERSION_KEY
from .version_numbers import format_workload_set_with_xcode, is_dotted_number, major, major_minor, numeric_key, parse_utc
from .workload_set_choice import (LEFT_ALONE, LEFT_ALONE_PIN_IS_NOT_A_GA_SET, LEFT_ALONE_PIN_IS_NOT_IN_THE_SETS,
                                  LEFT_ALONE_PIN_IS_UNREADABLE, NO_USABLE_SET, SKIP_IOS_AND_MACCATALYST_DIFFER,
                                  SKIP_NEWER_SET_WITH_OLDER_XCODE, SKIP_UNREADABLE, SKIP_XCODE_NOT_GA, SetChoice, SkippedSet,
                                  WorkloadSet, choose_set)

FAMILY = 'xcode'
GA_XCODE_APP_NAME = re.compile(r'^Xcode_[0-9]+(\.[0-9]+){0,2}\.app$', re.ASCII)
REASONS_WORTH_A_NOTE = (SKIP_XCODE_NOT_GA, SKIP_IOS_AND_MACCATALYST_DIFFER, SKIP_UNREADABLE, SKIP_NEWER_SET_WITH_OLDER_XCODE)
APPLE_LABEL_PATTERN = re.compile(r'^(xcode|macos)-[0-9]+$', re.ASCII)


def _is_ga_xcode_app(app: Mapping[str, Any]) -> bool:
    """Stricter than setup-xcode, which also takes an RC folder: a real GA folder name, and a license type that is present and not a beta."""
    license_type = app.get('license_type')
    return bool(GA_XCODE_APP_NAME.match(app.get('folder') or '') and license_type and 'beta' not in str(license_type).lower())


def ga_xcode_versions(listing: Mapping[str, Any]) -> Set[str]:
    return {major_minor(app['version']) for app in listing.get('xcode_apps', []) if _is_ga_xcode_app(app) and app.get('version')}


def _as_rollout_state(value: Any) -> Optional[RolloutState]:
    if value is None or isinstance(value, RolloutState):
        return value
    return RolloutState.from_json(value)


def _image_build(listing: Mapping[str, Any]) -> str:
    version = (listing.get('image') or {}).get('version') or ''
    return '.'.join(version.split('.')[:2])


def _rollout_readiness(listing: Mapping[str, Any], rollout_states: Mapping[str, Any]) -> Tuple[str, str]:
    image_name = (listing.get('image') or {}).get('name') or ''
    state = _as_rollout_state((rollout_states or {}).get(image_name))
    if state is None:
        return 'unknown', 'the rollout state of %s is unknown' % image_name
    build = _image_build(listing)
    if state.deployed_build == build:
        return 'ready', '%s is fully deployed on build %s' % (image_name, build)
    return 'not-ready', 'rollout of %s in progress: the listing is on build %s, the deployed build is %s' % (
        image_name, build, state.deployed_build)


def rollout_ready(listing: Mapping[str, Any], rollout_states: Mapping[str, Any]) -> Tuple[bool, str]:
    """A listing on a build that is still deploying counts as ready when it is the deployed build: that build runs wherever
    the new one hasn't replaced it, and a newer build of the same image keeps the GA Xcodes."""
    status, reason = _rollout_readiness(listing, rollout_states)
    return status == 'ready', reason


def _readme_rows(runner_images: Optional[Mapping[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    if not runner_images or runner_images.get('status') not in (None, 'ok'):
        return None
    rows = runner_images.get('rows')
    if rows is None:
        return None
    return [row if isinstance(row, dict) else row.to_json() for row in rows]


def _ambiguous_rollout_reason(label: str) -> str:
    return 'the runner images README lists %s twice, so its rollout state is ambiguous; Xcode change waits' % markdown_code(label)


def _readme_lists_label(rows: Optional[List[Dict[str, Any]]], label: str) -> bool:
    return any(label in row.get('labels', []) for row in rows or [])


def _usable_listing(listings: Mapping[str, Any], label: str) -> Optional[Mapping[str, Any]]:
    listing = listings.get(label)
    if listing is None or listing.get('status') != 'ok':
        return None
    return listing


def _missing_listing_problem(listings: Mapping[str, Any], label: str) -> SourceProblem:
    listing = listings.get(label)
    detail = (listing or {}).get('error') or 'no software list was read for %s' % label
    return SourceProblem(key='source:macos-runner-image:%s' % label, source='macos-runner-image:%s' % label,
                         message=detail, family=FAMILY)


def _ga_versions_on_each_image(listings: Mapping[str, Any]) -> str:
    parts = []
    for label in sorted(listings):
        listing = listings[label]
        if listing.get('status') != 'ok':
            continue
        versions = sorted(ga_xcode_versions(listing), key=numeric_key)
        parts.append('%s has GA %s' % (markdown_code(label), ', '.join(versions) if versions else 'none'))
    return '; '.join(parts)


def _prerelease_apps_of(listings: Mapping[str, Any], wanted: str) -> List[str]:
    found = []
    for label in sorted(listings):
        listing = listings[label]
        if listing.get('status') != 'ok':
            continue
        for app in listing.get('xcode_apps', []):
            if not app.get('version') or major_minor(app['version']) != wanted:
                continue
            if not _is_ga_xcode_app(app):
                found.append('%s on %s' % (markdown_code(app['folder']), markdown_code(label)))
    return found


def _apple_label_changes(pinned: PinnedVersions, old_label: str, new_label: str, source: str) -> List[SafeChange]:
    changes = []
    for file, line, job_id in pinned.apple_label.occurrences:
        changes.append(SafeChange(
            family=FAMILY, kind='replace-runner-label', file=file, line=line, old=old_label, new=new_label,
            inserted_lines=[], pin='apple-label:%s:%s' % (file, job_id),
            description='Run the Apple job `%s` of %s on `%s`' % (job_id, file, new_label), source=source))
    return changes


# The label boundary includes "-" so that xcode-27 never matches inside xcode-27-arm64.
def _checks_to_rename(required_checks: List[str], old_label: str, new_label: str) -> List[Tuple[str, str]]:
    bounded = re.compile(r'(?<![\w.-])%s(?![\w.-])' % re.escape(old_label))
    return [(check, bounded.sub(new_label, check)) for check in required_checks if bounded.search(check)]


def _label_switch_steps(old_label: str, new_label: str, renames: List[Tuple[str, str]], rules_readable: bool) -> List[str]:
    patch_name = 'xcode-label.patch'
    if renames:
        replacements = ', and '.join('%s with %s' % (markdown_code(old), markdown_code(new)) for old, new in renames)
        rename_step = ('Right before merging, a repo admin replaces these required checks in the `main` ruleset: %s. '
                       'Until the change is on `main`, other pull requests report only the old names.' % replacements)
    elif rules_readable:
        rename_step = ('No required check is named after %s, so the `main` ruleset needs no change.'
                       % markdown_code(old_label))
    else:
        rename_step = ('The bot could not read the `main` ruleset. Right before merging, a repo admin replaces every '
                       'required check named after %s with the same name for %s.'
                       % (markdown_code(old_label), markdown_code(new_label)))
    return [
        'Save the patch below as `%s`. On a new branch from `main`, run `git apply %s` (if `main` moved, '
        '`git apply -3 %s`), then commit, push and open a pull request.' % (patch_name, patch_name, patch_name),
        "Wait for its CI. The checks named after %s won't report, so GitHub lists them as expected."
        % markdown_code(old_label),
        rename_step,
        "Another maintainer approves the pull request (its author can't), and it merges.",
    ]


def _convert_to_workload_set(band: str, entry: Mapping[str, Any], now: datetime) -> WorkloadSet:
    is_read = entry.get('status') == 'ok'
    return WorkloadSet(
        version=entry['set_version'], band=band,
        # An unreadable entry has no usable publish date, and the choice skips it before it looks at the date.
        published=parse_utc(entry['published']) if is_read else now,
        is_listed=bool(entry.get('listed')),
        ios_xcode=(entry.get('ios') or {}).get('xcode'), maccatalyst_xcode=(entry.get('maccatalyst') or {}).get('xcode'))


def _read_workload_sets(required_xcode: Mapping[str, Any], now: datetime) -> List[WorkloadSet]:
    return [_convert_to_workload_set(band, entry, now)
            for band, result in (required_xcode.get('bands') or {}).items() for entry in result.get('sets') or []]


def _create_pair_change(pinned: PinnedVersions, target: WorkloadSet, source_label: str,
                        source_listing: Mapping[str, Any]) -> Optional[SafeChange]:
    """None when shared.env already holds this set with this Xcode."""
    set_value = pinned.shared_env[WORKLOAD_SET_KEY]
    xcode_value = pinned.shared_env[XCODE_VERSION_KEY]
    if (set_value.value, xcode_value.value) == (target.version, target.xcode):
        return None
    return SafeChange(
        family=FAMILY, kind='set-workload-set-and-xcode', file=SHARED_ENV_FILE, line=set_value.line,
        old=format_workload_set_with_xcode(set_value.value, xcode_value.value),
        new=format_workload_set_with_xcode(target.version, target.xcode), inserted_lines=[],
        pin='env:%s' % WORKLOAD_SET_KEY,
        description='Use workload set %s with Xcode %s' % (target.version, target.xcode),
        source='workload-sets:%s+macos-runner-image:%s@%s' % (
            target.version, source_label, (source_listing.get('image') or {}).get('version') or 'unknown'))


def _why_an_xcode_change_waits(apple_label: str, apple_image_name: str, duplicated_labels: Set[str], apple_rollout: str,
                               readme_rows: Optional[List[Dict[str, Any]]]) -> Optional[str]:
    if apple_label in duplicated_labels:
        return _ambiguous_rollout_reason(apple_label)
    if apple_rollout == 'ready':
        return None
    if apple_rollout == 'unknown':
        if readme_rows is None:
            return 'the runner images README could not be read; Xcode change waits'
        return 'the rollout state of %s is unknown; Xcode change waits' % markdown_code(apple_image_name)
    return 'rollout of %s in progress; Xcode change waits' % markdown_code(apple_image_name)


def _describe_the_skipped_set(skipped: SkippedSet, pinned_xcode: str, listings: Mapping[str, Any], apple_label: str) -> str:
    workload_set = skipped.workload_set
    name = markdown_code(workload_set.version)
    if skipped.reason == SKIP_XCODE_NOT_GA:
        xcode = workload_set.xcode
        if major(xcode) > _read_label_number(apple_label):
            return ("The newer set %s needs Xcode %s, which %s doesn't have. The bot can only take it once the Apple label moves to %s."
                    % (name, xcode, markdown_code(apple_label), markdown_code('xcode-%d' % major(xcode))))
        return ("The newer set %s needs Xcode %s, which %s doesn't have as a GA release.%s The bot moves to it when a GA Xcode %s is on the image."
                % (name, xcode, markdown_code(apple_label), _prerelease_suffix(listings, xcode), xcode))
    if skipped.reason == SKIP_IOS_AND_MACCATALYST_DIFFER:
        return ('The newer set %s needs Xcode %s for iOS but %s for Mac Catalyst, and one value drives both, so the bot skips it.'
                % (name, workload_set.ios_xcode, workload_set.maccatalyst_xcode))
    if skipped.reason == SKIP_UNREADABLE:
        return 'The newer set %s could not be read, so the bot skips it.' % name
    return ('The newer set %s needs Xcode %s, older than the pinned %s, and was published less than 24 hours ago; '
            'the bot waits in case it is replaced.' % (name, workload_set.xcode, pinned_xcode))


def _describe_the_choice(choice: SetChoice, pinned: PinnedVersions, listings: Mapping[str, Any],
                         apple_label: str) -> Optional[str]:
    pinned_set = pinned.shared_env[WORKLOAD_SET_KEY].value
    pinned_xcode = pinned.shared_env[XCODE_VERSION_KEY].value
    if choice.chosen is None:
        return None
    is_staying = choice.chosen.version == pinned_set and choice.chosen.xcode == pinned_xcode
    sentences = ['CI stays on workload set %s with Xcode %s.' % (markdown_code(pinned_set), pinned_xcode)] if is_staying else []
    for skipped in choice.skipped:
        if skipped.reason in REASONS_WORTH_A_NOTE and numeric_key(skipped.workload_set.version) > numeric_key(choice.chosen.version):
            sentences.append(_describe_the_skipped_set(skipped, pinned_xcode, listings, apple_label))
    return ' '.join(sentences) if len(sentences) > (1 if is_staying else 0) else None


def _describe_a_pin_left_alone(choice: SetChoice, pinned_set: str) -> str:
    reasons = {
        LEFT_ALONE_PIN_IS_NOT_A_GA_SET: 'is not a GA workload set version, so the bot leaves it to a person',
        LEFT_ALONE_PIN_IS_NOT_IN_THE_SETS: 'is not among the workload sets the bot read, so the bot leaves it alone',
        LEFT_ALONE_PIN_IS_UNREADABLE: 'could not be read, so the bot leaves it alone',
    }
    return 'The pinned workload set %s %s.' % (markdown_code(pinned_set), reasons[choice.left_alone_reason])


def _report_that_no_set_is_usable(choice: SetChoice, pinned_set: str, pinned_xcode: str, apple_label: str,
                                  listings: Mapping[str, Any]) -> ThingToCheck:
    needed_xcodes = sorted({skipped.workload_set.xcode for skipped in choice.skipped if skipped.reason == SKIP_XCODE_NOT_GA},
                           key=numeric_key)
    return ThingToCheck(
        key='xcode-missing-on-image:%s:%s' % (apple_label, pinned_xcode),
        text="CI can't build for iOS on %s: Xcode %s, which `shared.env` pins, is gone from the image, and no workload set from "
             '%s up needs an Xcode the image has as a GA release (%s).%s The bot moves the pin as soon as a set fits. Until then '
             'the Apple jobs fail at Set Xcode Version.' % (
                 markdown_code(apple_label), pinned_xcode, markdown_code(pinned_set), _ga_versions_on_each_image(listings),
                 ''.join(_prerelease_suffix(listings, needed) for needed in needed_xcodes)))


def plan_xcode_changes(pinned: PinnedVersions, required_xcode: Mapping[str, Any], listings: Mapping[str, Any],
                       runner_images: Optional[Mapping[str, Any]], branch_rules: Optional[Mapping[str, Any]],
                       now: datetime) -> FamilyPlan:
    plan = FamilyPlan(family=FAMILY)
    if pinned.apple_label is None:
        return plan
    apple_label = pinned.apple_label.label

    if not required_xcode or required_xcode.get('status') != 'ok':
        message = (required_xcode or {}).get('error') or 'the workload sets were not read'
        plan.source_problems.append(
            SourceProblem(key='source:workload-sets', source='workload-sets', message=message, family=FAMILY))
        return plan
    pinned_set = pinned.shared_env[WORKLOAD_SET_KEY].value
    pinned_xcode = pinned.shared_env[XCODE_VERSION_KEY].value
    if not is_dotted_number(pinned_set):
        plan.notes.append(_describe_a_pin_left_alone(
            SetChoice(LEFT_ALONE, None, (), LEFT_ALONE_PIN_IS_NOT_A_GA_SET), pinned_set))
        return plan
    if runner_images and runner_images.get('rollout_states_error'):
        plan.source_problems.append(SourceProblem(
            key='source:runner-rollout-states', source='runner-rollout-states',
            message=str(runner_images['rollout_states_error']), family=FAMILY))
        return plan
    apple_listing = _usable_listing(listings, apple_label)
    if apple_listing is None:
        plan.source_problems.append(_missing_listing_problem(listings, apple_label))
        return plan

    rollout_states = (runner_images or {}).get('rollout_states') or {}
    readme_rows = _readme_rows(runner_images)
    apple_rollout, _ = _rollout_readiness(apple_listing, rollout_states)
    apple_image_name = (apple_listing.get('image') or {}).get('name') or apple_label
    duplicated_labels = set((runner_images or {}).get('duplicate_labels') or [])

    workload_sets = _read_workload_sets(required_xcode, now)
    choice = choose_set(workload_sets, pinned_set, ga_xcode_versions(apple_listing), now)

    changes: List[SafeChange] = []
    waiting_reason: Optional[str] = None
    if choice.kind == LEFT_ALONE:
        plan.notes.append(_describe_a_pin_left_alone(choice, pinned_set))
    elif choice.kind != NO_USABLE_SET:
        note = _describe_the_choice(choice, pinned, listings, apple_label)
        if note is not None:
            plan.notes.append(note)
        change = _create_pair_change(pinned, choice.chosen, apple_label, apple_listing)
        if change is not None:
            if choice.chosen.xcode != pinned_xcode:
                waiting_reason = _why_an_xcode_change_waits(
                    apple_label, apple_image_name, duplicated_labels, apple_rollout, readme_rows)
            if waiting_reason is None:
                changes.append(change)

    if waiting_reason is not None:
        plan.deferred.append(waiting_reason)
        plan.notes.append(waiting_reason[0].upper() + waiting_reason[1:] + '.')
        if apple_rollout == 'unknown' and readme_rows is not None and apple_label not in duplicated_labels:
            _add_thing_once(plan, _rollout_state_unknown_thing(apple_image_name))

    is_moving_to_a_new_label = _plan_label_move_for_a_person(
        plan, pinned, workload_sets, choice, listings, readme_rows, duplicated_labels, rollout_states, branch_rules, now)
    if choice.kind == NO_USABLE_SET and not is_moving_to_a_new_label:
        _add_thing_once(plan, _report_that_no_set_is_usable(choice, pinned_set, pinned_xcode, apple_label, listings))
    plan.safe_changes.extend(changes)
    return plan


def _add_once(texts: List[str], text: str) -> None:
    if text not in texts:
        texts.append(text)


def _add_thing_once(plan: FamilyPlan, thing: ThingToCheck) -> None:
    """The same item can come from two places, and an issue item key may appear only once."""
    if thing.key not in [existing.key for existing in plan.things_to_check]:
        plan.things_to_check.append(thing)


def _rollout_state_unknown_thing(image_name: str) -> ThingToCheck:
    return ThingToCheck(
        key='rollout-state-unknown:%s' % image_name,
        text='The rollout state of %s could not be read, so Xcode changes wait until it can.' % markdown_code(image_name))


def _prerelease_suffix(listings: Mapping[str, Any], required: str) -> str:
    prerelease = _prerelease_apps_of(listings, required)
    return ' Seen only as a beta or release candidate: %s.' % ', '.join(prerelease) if prerelease else ''


def _read_label_number(label: str) -> int:
    return int(label.rsplit('-', 1)[1])


def _plan_label_move_for_a_person(plan: FamilyPlan, pinned: PinnedVersions, workload_sets: List[WorkloadSet],
                                  choice_here: SetChoice, listings: Mapping[str, Any],
                                  readme_rows: Optional[List[Dict[str, Any]]], duplicated_labels: Set[str],
                                  rollout_states: Mapping[str, Any], branch_rules: Optional[Mapping[str, Any]],
                                  now: datetime) -> bool:
    apple_label = pinned.apple_label.label
    usable_sets = [workload_set for workload_set in workload_sets
                   if workload_set.is_listed and workload_set.xcode is not None and is_dotted_number(workload_set.version)]
    if not usable_sets:
        return False
    newest_xcode = max(usable_sets, key=lambda workload_set: numeric_key(workload_set.version)).xcode
    target = 'xcode-%d' % major(newest_xcode)
    if not APPLE_LABEL_PATTERN.fullmatch(apple_label) or _read_label_number(target) <= _read_label_number(apple_label):
        return False
    if target in duplicated_labels:
        reason = _ambiguous_rollout_reason(target)
        _add_once(plan.deferred, reason)
        _add_once(plan.notes, reason[0].upper() + reason[1:] + '.')
        return False
    target_listing = _usable_listing(listings, target)
    if not _readme_lists_label(readme_rows, target) or target_listing is None:
        return False

    pinned_set = pinned.shared_env[WORKLOAD_SET_KEY].value
    choice_there = choose_set(workload_sets, pinned_set, ga_xcode_versions(target_listing), now)
    if choice_there.chosen is None:
        return False
    if choice_here.chosen is not None and numeric_key(choice_there.chosen.version) <= numeric_key(choice_here.chosen.version):
        return False

    target_rollout, _ = _rollout_readiness(target_listing, rollout_states)
    if target_rollout != 'ready':
        image_name = (target_listing.get('image') or {}).get('name') or target
        reason = 'rollout of %s in progress; the move to it waits' % markdown_code(image_name)
        if target_rollout == 'unknown':
            reason = 'the rollout state of %s is unknown; the move to it waits' % markdown_code(image_name)
            _add_thing_once(plan, _rollout_state_unknown_thing(image_name))
        plan.deferred.append(reason)
        plan.notes.append(reason[0].upper() + reason[1:] + '.')
        return False

    source = 'workload-sets+macos-runner-image:%s' % target
    pair_change = _create_pair_change(pinned, choice_there.chosen, target, target_listing)
    changes = [pair_change] if pair_change is not None else []
    changes.extend(_apple_label_changes(pinned, apple_label, target, source))

    rules = branch_rules or {}
    rules_readable = rules.get('status') in (None, 'ok') and rules.get('required_checks') is not None
    renames = _checks_to_rename(rules.get('required_checks') or [], apple_label, target) if rules_readable else []
    key = 'xcode-label:%s:%s' % (apple_label, target)
    plan.changes_for_a_person.append(ChangeForAPerson(
        key=key,
        title='Move the Apple jobs from %s to %s' % (markdown_code(apple_label), markdown_code(target)),
        why="Workload set %s needs Xcode %s, which only %s has as a GA release. The bot doesn't make this change itself." % (
            markdown_code(choice_there.chosen.version), choice_there.chosen.xcode, markdown_code(target)),
        steps=_label_switch_steps(apple_label, target, renames, rules_readable),
        changes=changes,
        patch_file='patches/%s.patch' % key.replace(':', '_')))
    return True
