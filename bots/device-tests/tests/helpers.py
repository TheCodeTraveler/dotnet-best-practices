"""Fakes and builders shared by the tests; no test touches the network."""
from __future__ import annotations

import io
import os
import re
import urllib.parse
import zipfile
from typing import Any, Dict, List, Mapping, Optional, Union

from newest_xcode_and_os import runner_labels
from newest_xcode_and_os.data_types import RunnerImageRow
from newest_xcode_and_os.errors import DownloadError
from newest_xcode_and_os.github_client import CaseInsensitiveHeaders

FIXTURES_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
_GRAPHQL_NAME = re.compile(r'(?:query|mutation)\s+(\w+)|\{\s*(\w+)', re.ASCII)


class InOrder(list):
    """Wrap answers in this to have them given one per call; a plain list is itself the answer (a paginated reply)."""


class UnscriptedCall(AssertionError):
    """A test reached something it didn't script; the message says what."""


def fixture(relpath: str) -> bytes:
    with open(os.path.join(FIXTURES_FOLDER, *relpath.split('/')), 'rb') as file:
        return file.read()


def nupkg(members: Mapping[str, Union[bytes, str]]) -> bytes:
    """A deterministic zip in memory, so tests don't depend on the clock."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content.encode('utf-8') if isinstance(content, str) else content)
    return buffer.getvalue()


def _entry_of_the_37_2_package(fixture_name: str, path: str) -> str:
    text = fixture(fixture_name).decode('utf-8')
    original = re.search(r'  <remotePackage path="%s">.*?</remotePackage>\n' % re.escape(path), text, re.S)
    if original is None:
        raise AssertionError('%s has no package %s' % (fixture_name, path))
    return original.group(0)


def system_image_entry(path: str, api_level: str, codename: Optional[str] = None, obsolete: bool = False) -> str:
    """Clones the real android-37.2 entry, so a synthetic level has every element the parser sees in production."""
    original_path = 'system-images;android-37.2;google_apis;x86_64'
    entry = _entry_of_the_37_2_package('android/google_apis-sys-img2-4-2026-12-18.xml', original_path)
    entry = entry.replace('path="%s"' % original_path, 'path="%s"' % path, 1)
    entry = entry.replace('<api-level>37.2</api-level>', '<api-level>%s</api-level>' % api_level, 1)
    if codename is not None:
        entry = entry.replace('<api-level>%s</api-level>\n' % api_level,
                              '<api-level>%s</api-level>\n      <codename>%s</codename>\n' % (api_level, codename), 1)
    if obsolete:
        entry = entry.replace('<remotePackage path=', '<remotePackage obsolete="true" path=', 1)
    return entry


def platform_entry(level: str) -> str:
    entry = _entry_of_the_37_2_package('android/repository2-3-2026-12-18.xml', 'platforms;android-37.2')
    entry = entry.replace('path="platforms;android-37.2"', 'path="platforms;android-%s"' % level, 1)
    return entry.replace('<api-level>37.2</api-level>', '<api-level>%s</api-level>' % level, 1)


def system_images_index(*extra_entries: str) -> bytes:
    """The captured index of 2026-12-18, with more packages in it."""
    text = fixture('android/google_apis-sys-img2-4-2026-12-18.xml').decode('utf-8')
    return text.replace('</sys-img:sdk-sys-img>', ''.join(extra_entries) + '</sys-img:sdk-sys-img>').encode('utf-8')


def platforms_index(*extra_entries: str) -> bytes:
    text = fixture('android/repository2-3-2026-12-18.xml').decode('utf-8')
    return text.replace('</sdk:sdk-repository>', ''.join(extra_entries) + '</sdk:sdk-repository>').encode('utf-8')


def parse_runner_images_readme(markdown: str) -> List[RunnerImageRow]:
    return runner_labels.parse_runner_images_readme_and_duplicate_labels(markdown)[0]


class FakeDownloader:
    """mapping: url -> bytes, an exception to raise, a callable(url) or an InOrder list."""

    def __init__(self, mapping: Mapping[str, Any]) -> None:
        self.mapping = dict(mapping)
        self.calls: List[Dict[str, Any]] = []
        self.save_dir = None

    def get(self, url: str, *, max_bytes: int = 20_000_000, headers: Optional[Dict[str, str]] = None) -> bytes:
        self.calls.append({'url': url, 'max_bytes': max_bytes, 'headers': dict(headers or {})})
        if url not in self.mapping:
            raise UnscriptedCall('FakeDownloader has no answer for %s' % url)
        answer = self.mapping[url]
        if isinstance(answer, InOrder):
            if not answer:
                raise UnscriptedCall('FakeDownloader answered every call for %s' % url)
            answer = answer.pop(0)
        if callable(answer):
            answer = answer(url)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, str):
            answer = answer.encode('utf-8')
        if len(answer) > max_bytes:
            raise DownloadError(url, None, '%s is larger than %d bytes' % (url, max_bytes))
        return answer

    def urls_requested(self) -> List[str]:
        return [call['url'] for call in self.calls]


class RecordedCall:
    def __init__(self, token_name: str, method: str, path: str, params: Any, body: Any, operation: Optional[str],
                 is_write: bool) -> None:
        self.token_name = token_name
        self.method = method
        self.path = path
        self.params = params
        self.body = body
        self.operation = operation
        self.is_write = is_write

    def __repr__(self) -> str:
        return 'RecordedCall(%s %s %s %s)' % (self.token_name, self.method, self.operation or self.path, self.is_write)


class FakeGitHub:
    """Answers from a script and records every call with the token that made it.

    responses is keyed by 'METHOD path' (for example 'GET /user'), or by a GraphQL operation name with the
    key 'graphql NAME'. A value is an answer, an exception to raise, a callable(body) or an InOrder list
    answered one per call. REST answers are (status, headers, json) tuples or a bare json value (status 200); GraphQL answers
    are the data object. Give two fakes one journal to assert the order of write calls across tokens.
    """

    def __init__(self, responses: Mapping[str, Any], token_name: str = 'GITHUB_TOKEN',
                 journal: Optional[List[RecordedCall]] = None) -> None:
        self.responses = dict(responses)
        self.token_name = token_name
        self.journal = journal if journal is not None else []
        self.calls: List[RecordedCall] = []

    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        return self._rest('GET', path, params, None, False)

    def paginate(self, path: str, params: Optional[Dict[str, Any]] = None) -> List[Any]:
        _, _, data = self._rest('GET', path, params, None, False)
        return data

    def post(self, path: str, body: Optional[Any] = None) -> Any:
        return self._rest('POST', path, None, body, True)

    def patch(self, path: str, body: Optional[Any] = None) -> Any:
        return self._rest('PATCH', path, None, body, True)

    def put(self, path: str, body: Optional[Any] = None) -> Any:
        return self._rest('PUT', path, None, body, True)

    def graphql(self, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        match = _GRAPHQL_NAME.search(query)
        name = (match.group(1) or match.group(2)) if match else 'graphql'
        is_write = query.lstrip().startswith('mutation')
        self._record('POST', '/graphql', None, {'query': query, 'variables': variables or {}}, name, is_write)
        return self._answer('graphql ' + name, {'query': query, 'variables': variables or {}})

    def write_calls(self) -> List[RecordedCall]:
        return [call for call in self.calls if call.is_write]

    def calls_to(self, method: str, path: str) -> List[RecordedCall]:
        return [call for call in self.calls if call.method == method and call.path == path]

    def _rest(self, method: str, path: str, params: Optional[Dict[str, Any]], body: Any, is_write: bool) -> Any:
        self._record(method, path, params, body, None, is_write)
        key = '%s %s' % (method, path)
        if params and key not in self.responses:
            key = '%s %s?%s' % (method, path, urllib.parse.urlencode(params))
        answer = self._answer(key, body)
        if isinstance(answer, tuple) and len(answer) == 3:
            return answer[0], CaseInsensitiveHeaders(answer[1]), answer[2]
        return 200, CaseInsensitiveHeaders({}), answer

    def _record(self, method: str, path: str, params: Any, body: Any, operation: Optional[str], is_write: bool) -> None:
        call = RecordedCall(self.token_name, method, path, params, body, operation, is_write)
        self.calls.append(call)
        self.journal.append(call)

    def _answer(self, key: str, body: Any) -> Any:
        if key not in self.responses:
            raise UnscriptedCall('FakeGitHub (%s) has no answer for %s' % (self.token_name, key))
        answer = self.responses[key]
        if isinstance(answer, InOrder):
            if not answer:
                raise UnscriptedCall('FakeGitHub (%s) answered every call for %s' % (self.token_name, key))
            answer = answer.pop(0)
        if callable(answer) and not isinstance(answer, BaseException):
            answer = answer(body)
        if isinstance(answer, BaseException):
            raise answer
        return answer
