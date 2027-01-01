"""Reads the jobs of device-tests.yml and the versions in it and in shared.env, line by line, without a YAML library.

The reader fails loudly (PinnedVersionsFormatError) instead of guessing: a layout it doesn't understand is a source problem a person
fixes, never an input for an edit. Line numbers are 1-based everywhere, as in the editor and the validator.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, NamedTuple, Optional, Tuple

from .data_types import AndroidLeg, AppleLabel, EnvValue, LabelOccurrence, PinnedVersions, RunnerLabelOccurrence
from .errors import PinnedVersionsFormatError
from .markers import PIN_FILES
from .version_numbers import AndroidLevel, parse_android_level, parse_workload_set_band

SHARED_ENV_FILE = PIN_FILES[0]
DEVICE_TESTS_FILE = PIN_FILES[1]

ANDROID_JOB = 'device_tests_android_runtime'
IOS_JOB = 'device_tests_ios'
MAC_CATALYST_JOB = 'device_tests_maccatalyst'
WINDOWS_JOB = 'device_tests_windows'
APPLE_JOBS = (IOS_JOB, MAC_CATALYST_JOB)
LAYER_JOBS = (ANDROID_JOB,) + APPLE_JOBS + (WINDOWS_JOB,)

# Its check is required and fails when any job it needs fails, so CI judges a change to one of those jobs before it merges.
REQUIRED_DEVICE_TESTS_JOB = 'device_tests'
REQUIRED_CHECK_NAME = 'Device Tests'  # that job's name, which the ruleset requires

DEFAULT_ANDROID_TARGET = 'google_apis'
SIXTEEN_KB_TARGET = 'google_apis_ps16k'

WORKLOAD_SET_KEY = 'DeviceTests_WorkloadSet_Version'
XCODE_VERSION_KEY = 'DeviceTests_Xcode_Version'
REQUIRED_ENV_KEYS = (WORKLOAD_SET_KEY, XCODE_VERSION_KEY)

_JOBS_HEADER = re.compile(r'^jobs:\s*$')
_JOB_HEADER = re.compile(r'^    ([A-Za-z0-9_-]+):\s*$')
_INCLUDE_HEADER = re.compile(r'^\s+include:\s*$')
_DASH_PREFIX = re.compile(r'^(\s*-\s+)')
_KEY_AND_VALUE = re.compile(r'^\s*([A-Za-z0-9_-]+):[ \t]*(.*?)\s*$')
_SINGLE_QUOTED = re.compile(r"^'((?:[^']|'')*)'\s*(?:#.*)?$")
_TRAILING_COMMENT = re.compile(r'\s+#.*$')
_ANDROID_LEVEL_TEXT = re.compile(r'\d+(?:\.\d+)?', re.ASCII)
_XCODE_VERSION = re.compile(r'\d+\.\d+', re.ASCII)
_APPLE_LABEL = re.compile(r'(?:xcode|macos)-\d+', re.ASCII)
_RUNS_ON_VALUE = re.compile(r'^\s*runs-on:[ \t]*(.+?)\s*$')
_UBUNTU_LABEL = re.compile(r'ubuntu-(\d+)\.(\d+)', re.ASCII)
_WINDOWS_LABEL = re.compile(r'windows-(\d{4})', re.ASCII)
_DEVICE_TESTS_NEEDS = re.compile(r'^        needs:[ \t]*\[([^\]]*)\][ \t]*(?:#.*)?$', re.ASCII)
_NEEDS_OF_A_JOB = re.compile(r'^        needs:[ \t]*(.*?)[ \t]*(?:#.*)?$', re.ASCII)
_IF_OF_A_JOB = re.compile(r'^        if:')
_CONTINUE_ON_ERROR_OF_A_JOB = re.compile(r'^        continue-on-error:')
JOB_ID = re.compile(r'[A-Za-z0-9_-]+', re.ASCII)
MOVABLE_RUNS_ON_LINE = re.compile(r'^(?P<key>        runs-on:[ \t]*)(?P<label>[a-z0-9.-]+)(?P<rest>[ \t]*)$', re.ASCII)
_RUNNER_FAMILIES = (
    ('ubuntu', _UBUNTU_LABEL),
    ('windows', _WINDOWS_LABEL),
    ('macos', re.compile(r'macos-\d+', re.ASCII)),
    ('xcode', re.compile(r'xcode-\d+', re.ASCII)),
)
_UNSUPPORTED_SCALAR_START = '"[{|>&*!%@`'


class UbuntuOrWindowsLabel(NamedTuple):
    family: str
    number: Tuple[int, ...]


@dataclass
class MatrixEntry:
    """One '-' item of a matrix include list; end is its last content line, before the next entry's leading comments."""

    start: int
    end: int
    leading_comment_start: int
    values: Dict[str, str] = field(default_factory=dict)
    value_lines: Dict[str, int] = field(default_factory=dict)
    quoted: Dict[str, bool] = field(default_factory=dict)


class JobBlock(NamedTuple):
    first_line: int
    last_line: int


class ParsedScalar(NamedTuple):
    value: str
    was_single_quoted: bool


class MatrixInclude(NamedTuple):
    include_line: int
    dash_prefix: str
    entries: List[MatrixEntry]


class AndroidLegsRead(NamedTuple):
    legs: List[AndroidLeg]
    include_line: int
    dash_prefix: str


class DeviceTestJobs(NamedTuple):
    judged: List[str]  # every job whose failure always fails device_tests
    missing: List[str]  # jobs of the layer that the workflow doesn't have
    not_judged: Dict[str, str]  # jobs of the layer that it has but whose failure device_tests can miss, with the reason

    def can_update(self, job_id: str) -> bool:
        return job_id not in self.missing and job_id not in self.not_judged

    def list_apple_jobs_to_update(self) -> List[str]:
        """Both jobs build with the one Xcode of shared.env, so one that CI can't judge holds that Xcode for both."""
        if any(job_id in self.not_judged for job_id in APPLE_JOBS):
            return []
        return [job_id for job_id in APPLE_JOBS if job_id not in self.missing]


def split_into_lines(text: str) -> List[str]:
    """Lines without their endings; splits on the line feed only, so numbering matches the editor's."""
    lines = [line[:-1] if line.endswith('\r') else line for line in text.split('\n')]
    if lines and lines[-1] == '':
        lines.pop()
    return lines


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def _is_blank(line: str) -> bool:
    return line.strip() == ''


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith('#')


def find_job_block(lines: List[str], job_id: str) -> JobBlock:
    """The block ends before blank lines and comments that belong to the next job."""
    jobs_index = None
    for index, line in enumerate(lines):
        if _JOBS_HEADER.match(line):
            jobs_index = index
            break
    if jobs_index is None:
        raise PinnedVersionsFormatError("the workflow file has no 'jobs:' line at column 0")
    header_index = None
    section_end = len(lines)
    for index in range(jobs_index + 1, len(lines)):
        line = lines[index]
        if not _is_blank(line) and not _is_comment(line) and _indent_of(line) == 0:
            section_end = index
            break
        match = _JOB_HEADER.match(line)
        if match is not None and match.group(1) == job_id:
            header_index = index
    if header_index is None:
        raise PinnedVersionsFormatError("the workflow file has no job '%s'" % job_id)
    block_end = section_end
    for index in range(header_index + 1, section_end):
        line = lines[index]
        if not _is_blank(line) and not _is_comment(line) and _indent_of(line) <= 4:
            block_end = index
            break
    while block_end - 1 > header_index and (
            _is_blank(lines[block_end - 1]) or (_is_comment(lines[block_end - 1]) and _indent_of(lines[block_end - 1]) <= 4)):
        block_end -= 1
    return JobBlock(header_index + 1, block_end)


def _parse_scalar(raw: str, line_number: int, where: str) -> ParsedScalar:
    raw = raw.strip()
    if raw == '':
        raise PinnedVersionsFormatError('%s line %d: the value is empty or a nested block' % (where, line_number))
    if raw.startswith("'"):
        match = _SINGLE_QUOTED.match(raw)
        if match is None:
            raise PinnedVersionsFormatError('%s line %d: the single-quoted value is malformed' % (where, line_number))
        return ParsedScalar(match.group(1).replace("''", "'"), True)
    if raw[0] in _UNSUPPORTED_SCALAR_START:
        raise PinnedVersionsFormatError(
            '%s line %d: only plain and single-quoted values are supported, found %s' % (where, line_number, raw))
    return ParsedScalar(_TRAILING_COMMENT.sub('', raw), False)


def _parse_entry_line(entry: MatrixEntry, line: str, line_number: int, where: str) -> None:
    text = _DASH_PREFIX.sub('', line, count=1) if line.lstrip().startswith('-') else line
    match = _KEY_AND_VALUE.match(text)
    if match is None:
        raise PinnedVersionsFormatError('%s line %d: expected "key: value" but found %s' % (where, line_number, line.strip()))
    key = match.group(1)
    if key in entry.values:
        raise PinnedVersionsFormatError('%s line %d: the key %s appears twice in one entry' % (where, line_number, key))
    value, quoted = _parse_scalar(match.group(2), line_number, where)
    entry.values[key] = value
    entry.value_lines[key] = line_number
    entry.quoted[key] = quoted


def read_matrix_include(lines: List[str], block: Tuple[int, int], where: str = 'the matrix') -> MatrixInclude:
    first, last = block
    include_lines = [number for number in range(first, last + 1) if _INCLUDE_HEADER.match(lines[number - 1])]
    if len(include_lines) != 1:
        raise PinnedVersionsFormatError(
            '%s: expected exactly one "include:" line with a list below it, found %d' % (where, len(include_lines)))
    include_line = include_lines[0]

    next_line_index = include_line
    while next_line_index < last and (_is_blank(lines[next_line_index]) or _is_comment(lines[next_line_index])):
        next_line_index += 1
    if next_line_index >= last or not lines[next_line_index].lstrip().startswith('-'):
        raise PinnedVersionsFormatError('%s: the include list has no entries' % where)
    first_entry_line = lines[next_line_index]
    dash_column = _indent_of(first_entry_line)
    prefix_match = _DASH_PREFIX.match(first_entry_line)
    if prefix_match is None:
        raise PinnedVersionsFormatError('%s line %d: the entry must start with "- "' % (where, next_line_index + 1))
    dash_prefix = prefix_match.group(1)

    entries: List[MatrixEntry] = []
    current: Optional[MatrixEntry] = None
    pending_comment_start: Optional[int] = None
    last_content_line = 0
    while next_line_index < last:
        line = lines[next_line_index]
        number = next_line_index + 1
        next_line_index += 1
        if _is_blank(line):
            continue
        indent = _indent_of(line)
        if _is_comment(line):
            if indent < dash_column:
                break
            if indent == dash_column or pending_comment_start is not None:
                if pending_comment_start is None:
                    pending_comment_start = number
            else:
                last_content_line = number
            continue
        if indent < dash_column:
            break
        if indent == dash_column:
            if not line.lstrip().startswith('-'):
                break
            if current is not None:
                current.end = last_content_line
            current = MatrixEntry(start=number, end=number,
                                  leading_comment_start=pending_comment_start or number)
            entries.append(current)
            pending_comment_start = None
        else:
            pending_comment_start = None
        if current is None:
            raise PinnedVersionsFormatError('%s line %d: unexpected line before the first entry' % (where, number))
        _parse_entry_line(current, line, number, where)
        last_content_line = number
    if current is not None:
        current.end = last_content_line
    return MatrixInclude(include_line, dash_prefix, entries)


def _android_level_of(entry: MatrixEntry, where: str) -> AndroidLevel:
    if 'api-level' not in entry.values:
        raise PinnedVersionsFormatError('%s line %d: the entry has no api-level' % (where, entry.start))
    line = entry.value_lines['api-level']
    if not entry.quoted['api-level']:
        raise PinnedVersionsFormatError(
            "%s line %d: api-level must be single-quoted, as in api-level: '37.0'" % (where, line))
    text = entry.values['api-level']
    if _ANDROID_LEVEL_TEXT.fullmatch(text) is None:
        raise PinnedVersionsFormatError('%s line %d: %r is not an Android API level' % (where, line, text))
    return parse_android_level(text)


def read_android_legs(device_tests_text: str) -> AndroidLegsRead:
    """No entries when the bot leaves Android alone: the job is missing or CI can't judge it."""
    where = '%s job %s' % (DEVICE_TESTS_FILE, ANDROID_JOB)
    lines = split_into_lines(device_tests_text)
    if not read_device_test_jobs(lines).can_update(ANDROID_JOB):
        return AndroidLegsRead([], 0, '')
    include_line, dash_prefix, entries = read_matrix_include(lines, find_job_block(lines, ANDROID_JOB), where)
    legs = []
    for entry in entries:
        legs.append(AndroidLeg(level=_android_level_of(entry, where),
                               target=entry.values.get('target', DEFAULT_ANDROID_TARGET),
                               api_level_line=entry.value_lines['api-level'],
                               entry_start=entry.start, entry_end=entry.end,
                               leading_comment_start=entry.leading_comment_start))
    if not legs:
        raise PinnedVersionsFormatError('%s: the include list has no entries' % where)
    _reject_duplicate_legs(legs, where)
    return AndroidLegsRead(legs, include_line, dash_prefix)


def _reject_duplicate_legs(legs: List[AndroidLeg], where: str) -> None:
    seen_levels: Dict[Tuple[int, int], int] = {}
    seen_majors: Dict[Tuple[int, str], int] = {}
    for leg in legs:
        key = (leg.level.major, leg.level.minor)
        if key in seen_levels:
            raise PinnedVersionsFormatError(
                '%s line %d: API level %s appears twice (also on line %d)' % (where, leg.api_level_line, leg.level.text,
                                                                              seen_levels[key]))
        seen_levels[key] = leg.api_level_line
        if leg.target in (DEFAULT_ANDROID_TARGET, SIXTEEN_KB_TARGET):
            major_key = (leg.level.major, leg.target)
            if major_key in seen_majors:
                raise PinnedVersionsFormatError(
                    '%s line %d: two legs of Android %d use the target %s (also line %d)'
                    % (where, leg.api_level_line, leg.level.major, leg.target, seen_majors[major_key]))
            seen_majors[major_key] = leg.api_level_line


def _read_runs_on_label(lines: List[str], job_id: str) -> Tuple[int, str]:
    first, last = find_job_block(lines, job_id)
    numbers = [number for number in range(first, last + 1) if lines[number - 1].startswith('        runs-on:')]
    if len(numbers) != 1:
        raise PinnedVersionsFormatError(
            '%s job %s: expected one runs-on line, found %d' % (DEVICE_TESTS_FILE, job_id, len(numbers)))
    match = MOVABLE_RUNS_ON_LINE.fullmatch(lines[numbers[0] - 1])
    if match is None:
        raise PinnedVersionsFormatError(
            '%s line %d: runs-on of job %s must be a plain label, without quotes or a comment'
            % (DEVICE_TESTS_FILE, numbers[0], job_id))
    return numbers[0], match.group('label')


def _read_apple_label(lines: List[str], apple_jobs: List[str]) -> Optional[AppleLabel]:
    if not apple_jobs:
        return None
    occurrences = []
    labels = []
    for job_id in apple_jobs:
        number, label = _read_runs_on_label(lines, job_id)
        occurrences.append(LabelOccurrence(DEVICE_TESTS_FILE, number, job_id))
        labels.append(label)
    if len(set(labels)) != 1:
        raise PinnedVersionsFormatError(
            'the Apple jobs must all use one label, found %s' % ', '.join(sorted(set(labels))))
    if _APPLE_LABEL.fullmatch(labels[0]) is None:
        raise PinnedVersionsFormatError('the Apple label %s doesn\'t look like xcode-NN or macos-NN' % labels[0])
    return AppleLabel(label=labels[0], occurrences=occurrences)


def parse_ubuntu_or_windows_label(label: str) -> Optional[UbuntuOrWindowsLabel]:
    for family, pattern in (('ubuntu', _UBUNTU_LABEL), ('windows', _WINDOWS_LABEL)):
        match = pattern.fullmatch(label)
        if match is not None:
            return UbuntuOrWindowsLabel(family, tuple(int(part) for part in match.groups()))
    return None


def is_a_newer_label_of_the_same_family(old: str, new: str) -> bool:
    old_label = parse_ubuntu_or_windows_label(old)
    new_label = parse_ubuntu_or_windows_label(new)
    return old_label is not None and new_label is not None and old_label.family == new_label.family \
        and new_label.number > old_label.number


def read_jobs_that_device_tests_needs(lines: List[str]) -> List[str]:
    first, last = find_job_block(lines, REQUIRED_DEVICE_TESTS_JOB)
    where = '%s job %s' % (DEVICE_TESTS_FILE, REQUIRED_DEVICE_TESTS_JOB)
    needs_lines = [_DEVICE_TESTS_NEEDS.match(lines[number - 1]) for number in range(first, last + 1)]
    needs_matches = [match for match in needs_lines if match is not None]
    if len(needs_matches) != 1:
        raise PinnedVersionsFormatError('%s: expected one needs: [ ... ] line, found %d' % (where, len(needs_matches)))
    job_ids = [job_id.strip() for job_id in needs_matches[0].group(1).split(',')]
    for job_id in job_ids:
        if JOB_ID.fullmatch(job_id) is None:
            raise PinnedVersionsFormatError('%s: %r in the needs: list is not a job id' % (where, job_id))
        find_job_block(lines, job_id)
    return job_ids


def _has_job(lines: List[str], job_id: str) -> bool:
    """A job that is there but written another way must not pass for a missing one, which the bot silently leaves alone."""
    header = re.compile(r'^    [\'"]?%s[\'"]?[ \t]*:' % re.escape(job_id))
    if not any(header.match(line) for line in lines):
        return False
    if not any(_JOB_HEADER.match(line) and line.strip() == job_id + ':' for line in lines):
        raise PinnedVersionsFormatError(
            '%s: write the header of job %s as "    %s:" with nothing after it' % (DEVICE_TESTS_FILE, job_id, job_id))
    return True


def _read_needs_of_job(block: List[str]) -> Optional[List[str]]:
    """None when the needs are not one job id or a list on one line."""
    values = [match.group(1) for match in map(_NEEDS_OF_A_JOB.match, block) if match is not None]
    if not values:
        return []
    value = values[0][1:-1] if values[0].startswith('[') and values[0].endswith(']') else values[0]
    job_ids = [job_id.strip() for job_id in value.split(',')]
    return job_ids if all(JOB_ID.fullmatch(job_id) for job_id in job_ids) else None


def _find_why_device_tests_can_miss_a_failure(lines: List[str], needed: List[str]) -> Dict[str, str]:
    """device_tests passes when a job that it needs is skipped, and a job is skipped by its own `if` or when a job before it fails."""
    reasons: Dict[str, str] = {}
    needs_of_job: Dict[str, List[str]] = {}
    for job_id in needed:
        first, last = find_job_block(lines, job_id)
        block = lines[first - 1:last]
        needs = _read_needs_of_job(block)
        needs_of_job[job_id] = needs or []
        if any(_IF_OF_A_JOB.match(line) for line in block):
            reasons[job_id] = 'it has an `if`, and `device_tests` passes when a job is skipped'
        elif any(_CONTINUE_ON_ERROR_OF_A_JOB.match(line) for line in block):
            reasons[job_id] = 'its `continue-on-error` hides a failure'
        elif needs is None:
            reasons[job_id] = "its `needs` isn't a list on one line"
    for _ in needed:
        for job_id in needed:
            missed = [other for other in needs_of_job[job_id] if other not in needed or other in reasons]
            if missed and job_id not in reasons:
                reasons[job_id] = 'it needs the job `%s`, and `device_tests` can miss a failure of that one' % missed[0]
    return reasons


def read_device_test_jobs(lines: List[str]) -> DeviceTestJobs:
    present = [job_id for job_id in LAYER_JOBS if _has_job(lines, job_id)]
    needed = read_jobs_that_device_tests_needs(lines)
    reasons = _find_why_device_tests_can_miss_a_failure(lines, needed)
    reasons.update({job_id: "`device_tests` doesn't need it" for job_id in present if job_id not in needed})
    return DeviceTestJobs(judged=[job_id for job_id in needed if job_id not in reasons],
                          missing=[job_id for job_id in LAYER_JOBS if job_id not in present],
                          not_judged={job_id: reasons[job_id] for job_id in present if job_id in reasons})


def _read_runner_labels(lines: List[str]) -> Tuple[Dict[str, List[str]], List[RunnerLabelOccurrence]]:
    families: Dict[str, List[str]] = {name: [] for name, _ in _RUNNER_FAMILIES}
    occurrences: List[RunnerLabelOccurrence] = []
    judged_jobs = read_device_test_jobs(lines).judged
    job_id = ''
    is_in_jobs = False
    for number, line in enumerate(lines, start=1):
        if _is_comment(line):
            continue
        if _JOBS_HEADER.match(line):
            is_in_jobs = True
        elif not _is_blank(line) and _indent_of(line) == 0:
            is_in_jobs = False
            job_id = ''
        job_match = _JOB_HEADER.match(line) if is_in_jobs else None
        if job_match is not None:
            job_id = job_match.group(1)
        elif is_in_jobs and not _is_blank(line) and _indent_of(line) <= 4:
            # A job header written some other way (comment, quotes, anchor) must not leave its lines credited to the job above.
            job_id = ''

        match = _RUNS_ON_VALUE.match(line)
        if match is None or '${{' in match.group(1):
            continue
        label = _TRAILING_COMMENT.sub('', match.group(1)).strip().strip('\'"')
        for name, pattern in _RUNNER_FAMILIES:
            if pattern.fullmatch(label) is not None and label not in families[name]:
                families[name].append(label)
        if parse_ubuntu_or_windows_label(label) is not None:
            movable_match = MOVABLE_RUNS_ON_LINE.fullmatch(line)
            is_movable = job_id in judged_jobs and movable_match is not None and movable_match.group('label') == label
            occurrences.append(RunnerLabelOccurrence(DEVICE_TESTS_FILE, number, job_id, label, is_movable))

    movable_per_job: Dict[str, int] = {}
    for occurrence in occurrences:
        if occurrence.is_movable:
            movable_per_job[occurrence.job_id] = movable_per_job.get(occurrence.job_id, 0) + 1
            if movable_per_job[occurrence.job_id] > 1:
                raise PinnedVersionsFormatError('%s job %s: expected at most one runs-on line, found %d'
                                                % (occurrence.file, occurrence.job_id, movable_per_job[occurrence.job_id]))
    return families, occurrences


def read_movable_runs_on_lines(device_tests_text: str) -> Dict[int, RunnerLabelOccurrence]:
    _, occurrences = _read_runner_labels(split_into_lines(device_tests_text))
    return {occurrence.line: occurrence for occurrence in occurrences if occurrence.is_movable}


def _read_shared_env(shared_env_text: str) -> Dict[str, EnvValue]:
    values: Dict[str, EnvValue] = {}
    for number, line in enumerate(split_into_lines(shared_env_text), start=1):
        if line.strip() == '' or line.lstrip().startswith('#'):
            continue
        if '=' not in line:
            raise PinnedVersionsFormatError('%s line %d: expected NAME=value' % (SHARED_ENV_FILE, number))
        key, value = line.split('=', 1)
        if key in REQUIRED_ENV_KEYS and key in values:
            raise PinnedVersionsFormatError(
                '%s line %d: %s appears twice (also on line %d)' % (SHARED_ENV_FILE, number, key, values[key].line))
        values[key] = EnvValue(value=value, line=number)
    for key in REQUIRED_ENV_KEYS:
        if key not in values:
            raise PinnedVersionsFormatError('%s has no %s' % (SHARED_ENV_FILE, key))
    if _XCODE_VERSION.fullmatch(values[XCODE_VERSION_KEY].value) is None:
        raise PinnedVersionsFormatError('%s line %d: %s must look like 27.2'
                                        % (SHARED_ENV_FILE, values[XCODE_VERSION_KEY].line, XCODE_VERSION_KEY))
    workload_set = values[WORKLOAD_SET_KEY]
    try:
        parse_workload_set_band(workload_set.value)
    except ValueError:
        raise PinnedVersionsFormatError(
            '%s line %d: %s must look like 11.0.101.1 or 12.0.100-preview.1.25555.1, found %r'
            % (SHARED_ENV_FILE, workload_set.line, WORKLOAD_SET_KEY, workload_set.value)) from None
    return values


def read_pinned_versions_from_texts(device_tests: str, shared_env: str) -> PinnedVersions:
    lines = split_into_lines(device_tests)
    jobs = read_device_test_jobs(lines)
    # The shape of every job the bot may edit is checked, even when there is nothing to move tonight.
    for job_id in (ANDROID_JOB, WINDOWS_JOB):
        if jobs.can_update(job_id):
            _read_runs_on_label(lines, job_id)
    runner_labels, label_occurrences = _read_runner_labels(lines)
    android_legs, android_include_line, android_dash_prefix = read_android_legs(device_tests)
    return PinnedVersions(
        shared_env=_read_shared_env(shared_env),
        missing_jobs=jobs.missing,
        not_judged_jobs=jobs.not_judged,
        android_legs=android_legs,
        apple_label=_read_apple_label(lines, jobs.list_apple_jobs_to_update()),
        runner_labels=runner_labels,
        android_include_line=android_include_line,
        android_dash_prefix=android_dash_prefix,
        ubuntu_and_windows_label_occurrences=label_occurrences,
    )


def _read_file(repo_root: str, relative_path: str) -> str:
    with open(os.path.join(repo_root, *relative_path.split('/')), encoding='utf-8', newline='') as file:
        return file.read()


def read_pinned_versions(repo_root: str) -> PinnedVersions:
    return read_pinned_versions_from_texts(
        device_tests=_read_file(repo_root, DEVICE_TESTS_FILE),
        shared_env=_read_file(repo_root, SHARED_ENV_FILE))
