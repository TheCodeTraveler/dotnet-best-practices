"""Reads Google's Android system image index and moves the newest Android of the device tests to the newest released one."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from typing import Any, Dict, Iterable, List, Optional, Set

from . import markers
from .data_types import FamilyPlan, PinnedVersions, SafeChange, SourceProblem
from .errors import AndroidIndexFormatError
from .version_numbers import AndroidLevel, parse_android_level

# The index that cmdline-tools 20.0 reads, which is the version the emulator action installs; -5 is unreadable to 20.0 and
# -1/-2 stopped at API 34.
SYSTEM_IMAGES_URL = 'https://dl.google.com/android/repository/sys-img/google_apis/sys-img2-4.xml'
# The emulator action also installs platforms;android-<level>, with the same text as in the image, so 38 doesn't stand for 38.0.
PLATFORMS_URL = 'https://dl.google.com/android/repository/repository2-3.xml'

FAMILY = 'android'
SOURCE_NAME = 'android-system-images'
# One entry moves, so a level that a person rejected stays rejected whichever entry is the newest tonight.
ANDROID_PIN = 'android-api-level'
DEVICE_TESTS_FILE = markers.PIN_FILES[1]
_INDEX_SIZE_LIMIT_IN_BYTES = 20_000_000

# The emulator step of the layer boots google_apis, so a level that has only a google_apis_ps16k (16 KB) image waits.
_STABLE_IMAGE_PATH = re.compile(r'system-images;android-(\d+(?:\.\d+)?);google_apis;x86_64', re.ASCII)
_PLATFORM_PATH = re.compile(r'platforms;android-(\d+(?:\.\d+)?)', re.ASCII)


def _local_name(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _remote_packages(data: bytes, expected_root: str) -> List[ElementTree.Element]:
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise AndroidIndexFormatError('the Android index is not valid XML: %s' % error)
    if _local_name(root.tag) != expected_root:
        raise AndroidIndexFormatError(
            'the Android index starts with <%s>, expected <%s>' % (_local_name(root.tag), expected_root))
    packages = [child for child in root if _local_name(child.tag) == 'remotePackage']
    if not packages:
        raise AndroidIndexFormatError('the Android index <%s> has no remotePackage' % expected_root)
    return packages


def _codename_of(package: ElementTree.Element) -> Optional[str]:
    for details in package:
        if _local_name(details.tag) != 'type-details':
            continue
        for element in details:
            if _local_name(element.tag) == 'codename':
                text = (element.text or '').strip()
                return text or None
    return None


def _is_obsolete(package: ElementTree.Element) -> bool:
    return package.get('obsolete', '').strip().lower() == 'true'


def _released_levels(data: bytes, expected_root: str, path_pattern: re.Pattern) -> Set[str]:
    """A preview has a codename, or a path that names more than a level, such as 38.0-beta1, 36-ext19 or CANARY."""
    levels = set()
    for package in _remote_packages(data, expected_root):
        match = path_pattern.fullmatch(package.get('path', ''))
        if match is not None and _codename_of(package) is None and not _is_obsolete(package):
            levels.add(match.group(1))
    return levels


def parse_system_images(data: bytes) -> Set[str]:
    return _released_levels(data, 'sdk-sys-img', _STABLE_IMAGE_PATH)


def parse_platforms(data: bytes) -> Set[str]:
    return _released_levels(data, 'sdk-repository', _PLATFORM_PATH)


def read_android_index(downloader: Any) -> Dict[str, Any]:
    images = parse_system_images(downloader.get(SYSTEM_IMAGES_URL, max_bytes=_INDEX_SIZE_LIMIT_IN_BYTES))
    platforms = parse_platforms(downloader.get(PLATFORMS_URL, max_bytes=_INDEX_SIZE_LIMIT_IN_BYTES))
    return {'status': 'ok', 'images': sorted(images), 'platforms': sorted(platforms)}


def _newest(level_texts: Iterable[str]) -> Optional[AndroidLevel]:
    """When the index spells one level two ways (38 and 38.0), the dotted spelling wins so a run never depends on set order."""
    return max(map(parse_android_level, level_texts), key=lambda level: (level, '.' in level.text), default=None)


def describe_android_move(old: str, new: str) -> str:
    return 'Move the newest Android from API %s to %s' % (old, new)


def _plan_with_problem(message: str) -> FamilyPlan:
    plan = FamilyPlan(family=FAMILY)
    plan.source_problems.append(SourceProblem(
        key='source:' + SOURCE_NAME, source=SOURCE_NAME, message=message, family=FAMILY))
    return plan


def plan_android_changes(pinned: PinnedVersions, android_json: Dict[str, Any]) -> FamilyPlan:
    plan = FamilyPlan(family=FAMILY)
    entry = pinned.newest_android_entry
    if entry is None:
        return plan
    if android_json.get('status') != 'ok':
        return _plan_with_problem(str(android_json.get('error') or 'the Android system image index could not be read'))
    images, platforms = set(android_json['images']), set(android_json['platforms'])
    newest_image = _newest(images)
    if newest_image is None:
        return _plan_with_problem('the index lists no released Android system image')
    if newest_image < entry.level:
        return _plan_with_problem(
            'the index looks truncated or frozen: its newest released image is %s but the device tests already use %s'
            % (newest_image.text, entry.level.text))
    target = _newest(images & platforms)
    newest_released = _newest(images | platforms)
    if newest_released > entry.level and (target is None or newest_released > target):
        missing = 'platforms package' if newest_released.text in images else '`google_apis` image for x86_64'
        plan.notes.append('Android %s waits for its %s.' % (newest_released.text, missing))
    if target is not None and target > entry.level:
        plan.safe_changes.append(SafeChange(
            family=FAMILY, kind='replace-api-level', file=DEVICE_TESTS_FILE, line=entry.line, old=entry.level.text,
            new=target.text, pin=ANDROID_PIN, description=describe_android_move(entry.level.text, target.text),
            source=SOURCE_NAME))
    return plan
