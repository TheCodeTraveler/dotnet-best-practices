"""Decides whether a pull request's edit of a pin file is one the bot is allowed to make on its own.

The bot checks its own plan with this, and the approval step checks the pushed commit with it again, so a hand edit or a bug in the
editor can't get approved. The bot only replaces lines, so a line that is added or deleted is never its work.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from .errors import PinnedVersionsFormatError
from .markers import PIN_FILES
from .pinned_versions import (ANDROID_JOB, DEVICE_TESTS_FILE, MOVABLE_RUNS_ON_LINE, REQUIRED_DEVICE_TESTS_JOB, SHARED_ENV_FILE,
                              WORKLOAD_SET_KEY, XCODE_VERSION_KEY, is_a_newer_label_of_the_same_family, parse_ubuntu_or_windows_label,
                              read_apple_label, read_device_test_jobs, read_movable_runs_on_lines, read_newest_android_entry,
                              split_into_lines)
from .version_numbers import GA_WORKLOAD_SET_PATTERN, major, major_minor, numeric_key, parse_android_level

ChangedLine = Tuple[int, str, str]  # its number, what it was and what it is now, without line endings

_XCODE_VERSION_LINE = re.compile(r'^(%s)=[0-9]+\.[0-9]+$' % XCODE_VERSION_KEY, re.ASCII)
_WORKLOAD_SET_LINE = re.compile(r'^(%s)=(%s)$' % (WORKLOAD_SET_KEY, GA_WORKLOAD_SET_PATTERN), re.ASCII)
_ENV_LINE = re.compile(r'^([A-Za-z0-9_]+)=(.*)$', re.ASCII)
_SHARED_ENV_EDIT_RULE = 'only a workload set or Xcode value may change in shared.env'
_APPLE_LABEL_NUMBER = re.compile(r'(?:xcode|macos)-(\d+)', re.ASCII)
_XCODE_LABEL_NUMBER = re.compile(r'xcode-(\d+)', re.ASCII)
_API_LEVEL_LINE = re.compile(r"^(?P<key>\s+(?:-\s+)?api-level:[ \t]*)'(?P<level>\d+(?:\.\d+)?)'(?P<rest>[ \t]*(?:#.*)?)$", re.ASCII)


def _problem(path: str, line: int, reason: str) -> str:
    return '%s line %d: %s' % (path, line, reason)


def _find_shared_env_line_problem(base_line: str, head_line: str) -> Optional[str]:
    """Both sides must hold the same kind of value; a preview set value on either side is a person's change."""
    for pattern in (_XCODE_VERSION_LINE, _WORKLOAD_SET_LINE):
        if pattern.match(base_line) is not None and pattern.match(head_line) is not None:
            return None
    if any(_is_preview_workload_set_line(line) for line in (base_line, head_line)):
        return '%s (a preview workload set is never changed by the bot)' % _SHARED_ENV_EDIT_RULE
    return '%s (a workload set is like 11.0.100 or 11.0.101.1; an Xcode is X.Y)' % _SHARED_ENV_EDIT_RULE


def _is_preview_workload_set_line(line: str) -> bool:
    key, _, value = line.partition('=')
    return key == WORKLOAD_SET_KEY and ('-preview.' in value or '-rc.' in value)


def _read_env_values(text: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in split_into_lines(text):
        match = _ENV_LINE.match(line)
        if match is not None and match.group(1) not in values:
            values[match.group(1)] = match.group(2)
    return values


def _find_workload_set_rule_problems(path: str, base_text: str, head_text: str, line: int) -> List[str]:
    """A set only rises and stays in its .NET major.minor."""
    old, new = _read_env_values(base_text)[WORKLOAD_SET_KEY], _read_env_values(head_text)[WORKLOAD_SET_KEY]
    if numeric_key(new) <= numeric_key(old):
        return [_problem(path, line, 'a workload set may only rise (%s to %s)' % (old, new))]
    if major_minor(new) != major_minor(old):
        return [_problem(path, line, 'a workload set may not move to another .NET major.minor (%s to %s); '
                                     'that is a person\'s change' % (old, new))]
    return []


def _find_other_change_to_a_runs_on_line(base_match: Optional['re.Match[str]'], head_match: Optional['re.Match[str]']) -> Optional[str]:
    if base_match is None or head_match is None or base_match.group('key') != head_match.group('key') \
            or base_match.group('rest') != head_match.group('rest'):
        return 'a runs-on line may change only its label'
    return None


def _find_runner_label_move_problem(base_line: str, head_line: str) -> Optional[str]:
    base_match = MOVABLE_RUNS_ON_LINE.fullmatch(base_line)
    head_match = MOVABLE_RUNS_ON_LINE.fullmatch(head_line)
    reason = _find_other_change_to_a_runs_on_line(base_match, head_match)
    if reason is not None:
        return reason
    base_label = base_match.group('label')
    head_label = head_match.group('label')
    parsed_head = parse_ubuntu_or_windows_label(head_label)
    if parsed_head is None:
        return '%s is not an ubuntu-NN.NN or windows-NNNN label' % head_label
    parsed_base = parse_ubuntu_or_windows_label(base_label)
    if parsed_base is None or parsed_base.family != parsed_head.family:
        return 'a runner label may not move to another family (%s to %s)' % (base_label, head_label)
    if not is_a_newer_label_of_the_same_family(base_label, head_label):
        return 'a runner label may only move to a newer one (%s to %s)' % (base_label, head_label)
    return None


def _find_apple_label_move_problem(base_line: str, head_line: str) -> Optional[str]:
    base_match = MOVABLE_RUNS_ON_LINE.fullmatch(base_line)
    head_match = MOVABLE_RUNS_ON_LINE.fullmatch(head_line)
    reason = _find_other_change_to_a_runs_on_line(base_match, head_match)
    if reason is not None:
        return reason
    base_label = base_match.group('label')
    head_label = head_match.group('label')
    base_number = _APPLE_LABEL_NUMBER.fullmatch(base_label)
    head_number = _XCODE_LABEL_NUMBER.fullmatch(head_label)
    if base_number is None or head_number is None or int(head_number.group(1)) <= int(base_number.group(1)):
        return 'an Apple label may only move to a newer xcode-NN label (%s to %s)' % (base_label, head_label)
    return None


def _find_api_level_move_problem(base_line: str, head_line: str) -> Optional[str]:
    base_match = _API_LEVEL_LINE.match(base_line)
    head_match = _API_LEVEL_LINE.match(head_line)
    if base_match is None or head_match is None or base_match.group('key') != head_match.group('key') \
            or base_match.group('rest') != head_match.group('rest'):
        return 'an api-level line may change only its level, which stays in single quotes'
    if parse_android_level(head_match.group('level')) <= parse_android_level(base_match.group('level')):
        return 'the newest Android level may only rise (%s to %s)' % (base_match.group('level'), head_match.group('level'))
    return None


def _device_tests_problems(path: str, base_text: str, changed: List[ChangedLine]) -> List[str]:
    try:
        movable_runs_on_lines = read_movable_runs_on_lines(base_text)
        newest_android = read_newest_android_entry(base_text)
        apple_label = read_apple_label(base_text)
    except PinnedVersionsFormatError as error:
        return [_problem(path, 1, 'the file before the edit can\'t be read: %s' % error)]
    apple_lines = set() if apple_label is None else {occurrence.line for occurrence in apple_label.occurrences}
    problems = []
    for number, base_line, head_line in changed:
        if number in apple_lines:
            reason = _find_apple_label_move_problem(base_line, head_line)
        elif number in movable_runs_on_lines:
            reason = _find_runner_label_move_problem(base_line, head_line)
        elif newest_android is not None and number == newest_android.line:
            reason = _find_api_level_move_problem(base_line, head_line)
        else:
            reason = ('only the api-level line of the newest Android in %s, or the runs-on label of a job whose failure always '
                      'fails %s, may change' % (ANDROID_JOB, REQUIRED_DEVICE_TESTS_JOB))
        if reason is not None:
            problems.append(_problem(path, number, reason))
    return problems


def _shared_env_problems(path: str, base_text: str, head_text: str, changed: List[ChangedLine]) -> List[str]:
    problems = []
    for number, base_line, head_line in changed:
        reason = _find_shared_env_line_problem(base_line, head_line)
        if reason is not None:
            problems.append(_problem(path, number, reason))
    if problems:
        return problems
    for number, _, head_line in changed:
        if _WORKLOAD_SET_LINE.match(head_line) is not None:
            return _find_workload_set_rule_problems(path, base_text, head_text, number)
    return []


def validate_file_change(path: str, base_text: str, head_text: str) -> List[str]:
    if path not in PIN_FILES:
        return ['%s is not one of the files the bot may edit (%s)' % (path, ', '.join(PIN_FILES))]
    base_lines = base_text.split('\n')
    head_lines = head_text.split('\n')
    if len(base_lines) != len(head_lines):
        return ['%s: a line was %s, and the bot only replaces lines' % (
            path, 'added' if len(head_lines) > len(base_lines) else 'deleted')]

    changed: List[ChangedLine] = []
    for number, (base_line, head_line) in enumerate(zip(base_lines, head_lines), start=1):
        if base_line == head_line:
            continue
        if base_line.endswith('\r') != head_line.endswith('\r'):
            return [_problem(path, number, 'a changed line has a different line ending')]
        end = -1 if base_line.endswith('\r') else None
        changed.append((number, base_line[:end], head_line[:end]))

    if path == DEVICE_TESTS_FILE:
        return _device_tests_problems(path, base_text, changed)
    return _shared_env_problems(path, base_text, head_text, changed)


def _find_problem_with_judging_shared_env(device_tests_text: str) -> Optional[str]:
    try:
        apple_jobs = read_device_test_jobs(split_into_lines(device_tests_text)).list_apple_jobs_to_update()
    except PinnedVersionsFormatError as error:
        return 'the jobs that judge it can\'t be read: %s' % error
    return None if apple_jobs else 'CI doesn\'t judge the Apple jobs, so it can\'t judge this edit'


def _find_apple_label_problem(base_texts: Dict[str, str], head_texts: Dict[str, str]) -> Optional[str]:
    """The label and the pair in shared.env work only together, and on every Apple job at once."""
    try:
        old = read_apple_label(base_texts.get(DEVICE_TESTS_FILE, ''))
        if old is None:
            return None
        new = read_apple_label(head_texts[DEVICE_TESTS_FILE])
    except PinnedVersionsFormatError as error:
        return 'the Apple jobs can\'t be read: %s' % error
    if new.label == old.label:
        return None
    if base_texts.get(SHARED_ENV_FILE) == head_texts.get(SHARED_ENV_FILE):
        return 'the Apple jobs may move to %s only together with the workload set and Xcode' % new.label
    xcode = _read_env_values(head_texts[SHARED_ENV_FILE])[XCODE_VERSION_KEY]
    if new.label != 'xcode-%d' % major(xcode):
        return 'the Apple jobs may not move to %s with Xcode %s' % (new.label, xcode)
    return None


def validate_changes(base_texts: Dict[str, str], head_texts: Dict[str, str]) -> List[str]:
    problems: List[str] = []
    for path in sorted(set(base_texts) | set(head_texts)):
        if path not in base_texts or path not in head_texts:
            problems.append('%s was added or removed' % path)
            continue
        problems.extend(validate_file_change(path, base_texts[path], head_texts[path]))
    if base_texts.get(SHARED_ENV_FILE) != head_texts.get(SHARED_ENV_FILE):
        reason = _find_problem_with_judging_shared_env(base_texts.get(DEVICE_TESTS_FILE, ''))
        if reason is not None:
            problems.append(_problem(SHARED_ENV_FILE, 1, reason))
    if not problems and DEVICE_TESTS_FILE in head_texts:
        reason = _find_apple_label_problem(base_texts, head_texts)
        if reason is not None:
            problems.append(_problem(DEVICE_TESTS_FILE, 1, reason))
    return problems
