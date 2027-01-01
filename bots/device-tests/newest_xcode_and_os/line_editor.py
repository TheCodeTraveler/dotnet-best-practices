"""Applies safe changes to the pin files by editing single lines, and renders the result as a patch.

Every byte a change doesn't touch stays as it was: line endings, the final newline and non-ASCII comments. A change whose
line doesn't hold the value the planner saw is a bug in the plan, so it raises ValueError instead of editing something else.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from typing import Dict, Iterable, List, Tuple

from .data_types import SafeChange
from .pinned_versions import WORKLOAD_SET_KEY, XCODE_VERSION_KEY
from .version_numbers import parse_workload_set_with_xcode

_NO_NEWLINE_NOTE = '\\ No newline at end of file\n'


def _split_keeping_endings(text: str) -> List[str]:
    """Splits on the line feed only, like the reader, so line numbers agree."""
    parts = text.split('\n')
    lines = [part + '\n' for part in parts[:-1]]
    if parts[-1] != '':
        lines.append(parts[-1])
    return lines


def _without_ending(line: str) -> str:
    return line.rstrip('\n').rstrip('\r') if line.endswith('\n') else line


def _ending_of(line: str) -> str:
    if line.endswith('\r\n'):
        return '\r\n'
    return '\n' if line.endswith('\n') else ''


def _check_the_line_is_inside_the_file(lines: List[str], change: SafeChange) -> None:
    if change.line < 1 or change.line > len(lines):
        raise ValueError('%s: line %d is outside the file (%d lines)' % (change.file, change.line, len(lines)))


def _line_at(lines: List[str], change: SafeChange) -> str:
    _check_the_line_is_inside_the_file(lines, change)
    return lines[change.line - 1]


def _find_xcode_line(lines: List[str], change: SafeChange) -> int:
    """The Xcode line is found by its key, because only the set line's number is in the change."""
    numbers = [number for number, line in enumerate(lines, start=1) if line.startswith(XCODE_VERSION_KEY + '=')]
    if len(numbers) != 1:
        raise ValueError('%s: expected exactly one %s line but found %d' % (change.file, XCODE_VERSION_KEY, len(numbers)))
    return numbers[0]


def _read_pair_of(change: SafeChange) -> Tuple[str, str, str, str]:
    old_pair = parse_workload_set_with_xcode(change.old or '')
    new_pair = parse_workload_set_with_xcode(change.new or '')
    if old_pair is None or new_pair is None:
        raise ValueError('%s line %d: %r to %r is not a workload set with its Xcode'
                         % (change.file, change.line, change.old, change.new))
    return old_pair + new_pair


def _check_the_change_is_of_the_workload_set(change: SafeChange) -> None:
    if change.pin != 'env:' + WORKLOAD_SET_KEY:
        raise ValueError('%s line %d: %r is not the workload set key' % (change.file, change.line, change.pin))


def _list_lines_replaced_by_workload_set_and_xcode(lines: List[str], change: SafeChange) -> List[int]:
    _check_the_change_is_of_the_workload_set(change)
    return [change.line, _find_xcode_line(lines, change)]


def _replace_one_line(lines: List[str], file: str, number: int, key: str, old: str, new: str) -> None:
    line = lines[number - 1]
    expected = '%s=%s' % (key, old)
    if _without_ending(line) != expected:
        raise ValueError('%s line %d: expected %r but the line is %r' % (file, number, expected, _without_ending(line)))
    lines[number - 1] = '%s=%s%s' % (key, new, _ending_of(line))


def _replace_workload_set_and_xcode(lines: List[str], change: SafeChange) -> None:
    _check_the_line_is_inside_the_file(lines, change)
    _check_the_change_is_of_the_workload_set(change)
    old_set, old_xcode, new_set, new_xcode = _read_pair_of(change)
    xcode_number = _find_xcode_line(lines, change)
    _replace_one_line(lines, change.file, change.line, WORKLOAD_SET_KEY, old_set, new_set)
    _replace_one_line(lines, change.file, xcode_number, XCODE_VERSION_KEY, old_xcode, new_xcode)


def _replace_api_level(lines: List[str], change: SafeChange) -> None:
    line = _line_at(lines, change)
    level = re.compile(r"(api-level:[ \t]*)'%s'" % re.escape(change.old or ''))
    if len(level.findall(line)) != 1:
        raise ValueError('%s line %d: expected the API level %s once but the line is %r'
                         % (change.file, change.line, change.old, _without_ending(line)))
    lines[change.line - 1] = level.sub(lambda match: "%s'%s'" % (match.group(1), change.new), line, count=1)


def _replace_runner_label(lines: List[str], change: SafeChange) -> None:
    line = _line_at(lines, change)
    label = re.compile(r'(?<![\w.-])' + re.escape(change.old or '') + r'(?![\w.-])', re.ASCII)
    occurrences = label.findall(line)
    if len(occurrences) != 1:
        raise ValueError('%s line %d: expected the label %s once but found it %d times in %r'
                         % (change.file, change.line, change.old, len(occurrences), _without_ending(line)))
    lines[change.line - 1] = label.sub(change.new or '', line, count=1)


_REPLACERS = {
    'set-workload-set-and-xcode': _replace_workload_set_and_xcode,
    'replace-api-level': _replace_api_level,
    'replace-runner-label': _replace_runner_label,
}


def _list_lines_replaced_by(lines: List[str], change: SafeChange) -> List[int]:
    if change.kind == 'set-workload-set-and-xcode':
        return _list_lines_replaced_by_workload_set_and_xcode(lines, change)
    return [change.line]


def apply_changes(text: str, changes: Iterable[SafeChange]) -> str:
    changes = list(changes)
    lines = _split_keeping_endings(text)

    replaced_lines: Dict[int, SafeChange] = {}
    for change in changes:
        if change.kind not in _REPLACERS:
            raise ValueError('unknown change kind %r' % change.kind)
        for number in _list_lines_replaced_by(lines, change):
            if number in replaced_lines:
                raise ValueError('%s line %d is replaced by two changes (%s and %s)'
                                 % (change.file, number, replaced_lines[number].pin, change.pin))
            replaced_lines[number] = change
    for change in changes:
        _REPLACERS[change.kind](lines, change)
    return ''.join(lines)


def apply_changes_to_texts(texts: Dict[str, str], changes: Iterable[SafeChange]) -> Dict[str, str]:
    changes = list(changes)
    for change in changes:
        if change.file not in texts:
            raise ValueError('no text was given for %s' % change.file)
    return {path: apply_changes(text, [change for change in changes if change.file == path])
            for path, text in texts.items()}


def git_blob_id(text: str) -> str:
    data = text.encode('utf-8')
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def unified_diff(path: str, before: str, after: str) -> str:
    """A patch that `git apply` accepts; the blob ids on the index line let `git apply -3` fall back to a three-way merge."""
    if before == after:
        return ''
    body = []
    for line in difflib.unified_diff(_split_keeping_endings(before), _split_keeping_endings(after),
                                     fromfile='a/%s' % path, tofile='b/%s' % path, n=3):
        body.append(line if line.endswith('\n') else line + '\n' + _NO_NEWLINE_NOTE)
    header = 'diff --git a/%s b/%s\nindex %s..%s 100644\n' % (path, path, git_blob_id(before), git_blob_id(after))
    return header + ''.join(body)
