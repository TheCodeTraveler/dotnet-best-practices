"""Lists the Xcode apps of a macOS runner image, discovering them the way maxim-lobanov/setup-xcode does so the bot and CI agree."""
from __future__ import annotations

import json
import os
import plistlib
import re
import xml.parsers.expat
from typing import Any, Dict, List, Mapping, Optional

from .errors import RunnerSoftwareError

XCODE_APP_NAME = re.compile(r'^Xcode.*\.app$')
IMAGE_LINE = re.compile(r'^Image:\s*(.+?)\s*$', re.MULTILINE)
VERSION_LINE = re.compile(r'^Version:\s*(.+?)\s*$', re.MULTILINE)

def _read_plist(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, 'rb') as file:
            data = plistlib.load(file)
    except (OSError, ValueError, AttributeError, TypeError, plistlib.InvalidFileException, xml.parsers.expat.ExpatError):
        return None
    return data if isinstance(data, dict) else None


def _symlinks_pointing_at(apps_dir: str, folder: str) -> List[str]:
    names = []
    for name in sorted(os.listdir(apps_dir)):
        path = os.path.join(apps_dir, name)
        if not os.path.islink(path):
            continue
        if os.path.basename(os.path.realpath(path)) == folder:
            names.append(name)
    return names


def list_xcode_apps(apps_dir: str = '/Applications', problems: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Only real folders count: a beta answers to Xcode_27.3.app through a symlink, and setup-xcode ignores symlinks too."""
    try:
        names = sorted(os.listdir(apps_dir))
    except OSError as error:
        _report(problems, 'could not list %s: %s' % (apps_dir, error))
        return []
    apps = []
    for folder in names:
        path = os.path.join(apps_dir, folder)
        if not XCODE_APP_NAME.match(folder) or os.path.islink(path) or not os.path.isdir(path):
            continue
        version_plist = _read_plist(os.path.join(path, 'Contents', 'version.plist')) or {}
        license_plist = _read_plist(os.path.join(path, 'Contents', 'Resources', 'LicenseInfo.plist')) or {}
        apps.append({
            'folder': folder,
            'version': version_plist.get('CFBundleShortVersionString'),
            'build': version_plist.get('ProductBuildVersion'),
            'license_type': license_plist.get('licenseType'),
            'symlinks': _symlinks_pointing_at(apps_dir, folder),
        })
    return apps


def _report(problems: Optional[List[str]], message: str) -> None:
    """An empty list from a failed listing would look like "nothing installed"."""
    if problems is not None:
        problems.append(message)


def read_runner_image(home: str, environ: Mapping[str, str]) -> Dict[str, str]:
    """The image name is the key of the rollout state, so only imagedata.json can give it."""
    imagedata_path = os.path.join(home, 'imagedata.json')
    try:
        with open(imagedata_path, 'r', encoding='utf-8') as file:
            groups = json.load(file)
    except (OSError, ValueError):
        groups = None
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict) or group.get('group') != 'Runner Image':
                continue
            detail = str(group.get('detail', ''))
            name = IMAGE_LINE.search(detail)
            version = VERSION_LINE.search(detail)
            if name and version:
                return {'name': name.group(1), 'version': version.group(1)}
    environment_version = environ.get('ImageVersion')
    if environment_version:
        return {'name': environ.get('ImageOS', ''), 'version': environment_version}
    raise RunnerSoftwareError(
        'no runner image information: %s is missing or has no "Runner Image" group, and ImageVersion is not set'
        % imagedata_path)


def inspect_macos_runner_image(label: str, apps_dir: str = '/Applications', home: Optional[str] = None,
                               environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Lists the apps even when the image information is missing, so a local run still shows what it found."""
    home = home if home is not None else os.path.expanduser('~')
    environ = environ if environ is not None else os.environ
    problems: List[str] = []
    listing: Dict[str, Any] = {
        'status': 'ok',
        'label': label,
        'image': {'name': None, 'version': None},
        'xcode_apps': list_xcode_apps(apps_dir, problems),
    }
    try:
        listing['image'] = read_runner_image(home, environ)
    except RunnerSoftwareError as error:
        problems.append(str(error))
    if problems:
        listing['status'] = 'error'
        listing['error'] = '; '.join(problems)
    return listing
