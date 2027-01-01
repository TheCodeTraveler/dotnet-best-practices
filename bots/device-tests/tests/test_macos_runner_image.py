from __future__ import annotations

import json
import os
import plistlib
import tempfile
import unittest
from typing import Optional

from newest_xcode_and_os import macos_runner_image
from newest_xcode_and_os.errors import RunnerSoftwareError
from newest_xcode_and_os.xcode_changes import ga_xcode_versions

from .helpers import fixture


def write_xcode_app(applications: str, folder: str, version: str, build: str, license_type: Optional[str]) -> None:
    contents = os.path.join(applications, folder, 'Contents')
    os.makedirs(os.path.join(contents, 'Resources'))
    with open(os.path.join(contents, 'version.plist'), 'wb') as file:
        plistlib.dump({'CFBundleShortVersionString': version, 'ProductBuildVersion': build}, file)
    if license_type is not None:
        with open(os.path.join(contents, 'Resources', 'LicenseInfo.plist'), 'wb') as file:
            plistlib.dump({'licenseType': license_type}, file)


def make_applications_folder(applications: str, with_license_for_27_1: bool = True) -> None:
    """The mix a real runner image has: GA apps, a beta and a release candidate that answer to GA names through symlinks."""
    write_xcode_app(applications, 'Xcode_27.2.app', '27.2', '27B52', 'Release')
    write_xcode_app(applications, 'Xcode_27.1.app', '27.1', '27A9275', 'Release' if with_license_for_27_1 else None)
    write_xcode_app(applications, 'Xcode_27.app', '27.0', '27A266a', 'Release')
    write_xcode_app(applications, 'Xcode_27.3_beta.app', '27.3', '27C5020n', 'Beta')
    write_xcode_app(applications, 'Xcode_27.2_Release_Candidate.app', '27.2', '27B50', 'GM')
    write_xcode_app(applications, 'Xcode.app', '27.1', '27A9275', 'Release')
    os.symlink('Xcode_27.3_beta.app', os.path.join(applications, 'Xcode_27.3.app'))
    os.symlink('Xcode_27.2.app', os.path.join(applications, 'Xcode_27.2.0.app'))
    os.makedirs(os.path.join(applications, 'Safari.app'))


class ListXcodeAppsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        make_applications_folder(self.folder.name)

    def test_lists_every_real_xcode_folder_with_license_type_and_symlinks(self) -> None:
        apps = macos_runner_image.list_xcode_apps(self.folder.name)
        by_folder = {app['folder']: app for app in apps}
        self.assertEqual(sorted(by_folder), sorted([
            'Xcode.app', 'Xcode_27.2.app', 'Xcode_27.2_Release_Candidate.app', 'Xcode_27.3_beta.app', 'Xcode_27.1.app',
            'Xcode_27.app']))
        self.assertEqual(by_folder['Xcode_27.2.app']['license_type'], 'Release')
        self.assertEqual(by_folder['Xcode_27.2.app']['symlinks'], ['Xcode_27.2.0.app'])
        self.assertEqual(by_folder['Xcode_27.2.app']['build'], '27B52')
        self.assertEqual(by_folder['Xcode_27.3_beta.app']['license_type'], 'Beta')
        self.assertEqual(by_folder['Xcode_27.3_beta.app']['symlinks'], ['Xcode_27.3.app'])
        self.assertEqual(by_folder['Xcode_27.2_Release_Candidate.app']['license_type'], 'GM')

    def test_symlinks_and_other_apps_are_not_listed(self) -> None:
        folders = [app['folder'] for app in macos_runner_image.list_xcode_apps(self.folder.name)]
        self.assertNotIn('Xcode_27.3.app', folders)
        self.assertNotIn('Xcode_27.2.0.app', folders)
        self.assertNotIn('Safari.app', folders)

    def test_the_unnumbered_xcode_app_is_listed_but_is_not_a_ga_folder_name(self) -> None:
        listing = {'xcode_apps': macos_runner_image.list_xcode_apps(self.folder.name)}
        self.assertIn('Xcode.app', [app['folder'] for app in listing['xcode_apps']])
        self.assertEqual(ga_xcode_versions(listing), {'27.0', '27.1', '27.2'})

    def test_a_missing_license_file_is_listed_without_a_license_type(self) -> None:
        with tempfile.TemporaryDirectory() as applications:
            make_applications_folder(applications, with_license_for_27_1=False)
            by_folder = {app['folder']: app for app in macos_runner_image.list_xcode_apps(applications)}
            self.assertIsNone(by_folder['Xcode_27.1.app']['license_type'])
            self.assertEqual(ga_xcode_versions({'xcode_apps': list(by_folder.values())}), {'27.0', '27.2'})

    def test_a_missing_applications_folder_gives_an_empty_list(self) -> None:
        self.assertEqual(macos_runner_image.list_xcode_apps(os.path.join(self.folder.name, 'nowhere')), [])


class RunnerImageInformationTests(unittest.TestCase):
    def test_imagedata_gives_the_name_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, 'imagedata.json'), 'wb') as file:
                file.write(fixture('macos-runner-image/imagedata.json'))
            image = macos_runner_image.read_runner_image(home, {})
        self.assertEqual(image, {'name': 'xcode-27-arm64', 'version': '20261104.0337.1'})

    def test_the_environment_is_the_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            image = macos_runner_image.read_runner_image(home, {'ImageVersion': '20261117.0516.1', 'ImageOS': 'macos26'})
        self.assertEqual(image, {'name': 'macos26', 'version': '20261117.0516.1'})

    def test_no_image_information_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(RunnerSoftwareError):
                macos_runner_image.read_runner_image(home, {})

    def test_an_imagedata_file_without_the_runner_image_group_falls_back_to_the_environment(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, 'imagedata.json'), 'w', encoding='utf-8') as file:
                json.dump([{'group': 'Operating System', 'detail': 'macOS'}], file)
            with self.assertRaises(RunnerSoftwareError):
                macos_runner_image.read_runner_image(home, {})


class InspectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.applications = tempfile.TemporaryDirectory()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.applications.cleanup)
        self.addCleanup(self.home.cleanup)
        make_applications_folder(self.applications.name)

    def inspect(self, label: str = 'xcode-27', apps_dir: Optional[str] = None) -> dict:
        return macos_runner_image.inspect_macos_runner_image(
            label, apps_dir=apps_dir or self.applications.name, home=self.home.name, environ={})

    def write_imagedata(self) -> None:
        with open(os.path.join(self.home.name, 'imagedata.json'), 'wb') as file:
            file.write(fixture('macos-runner-image/imagedata.json'))

    def test_a_complete_image_reports_ok(self) -> None:
        # Arrange
        self.write_imagedata()

        # Act
        listing = self.inspect()

        # Assert
        self.assertEqual(sorted(listing), ['image', 'label', 'status', 'xcode_apps'])
        self.assertEqual((listing['status'], listing['label']), ('ok', 'xcode-27'))
        self.assertEqual(listing['image'], {'name': 'xcode-27-arm64', 'version': '20261104.0337.1'})
        self.assertEqual(len(listing['xcode_apps']), 6)

    def test_missing_imagedata_is_an_error_but_the_apps_stay(self) -> None:
        # Act
        listing = self.inspect('local')

        # Assert
        self.assertEqual(listing['status'], 'error')
        self.assertIn('imagedata.json', listing['error'])
        self.assertEqual(len(listing['xcode_apps']), 6)

    def test_an_unreadable_applications_folder_is_an_error(self) -> None:
        # Arrange
        self.write_imagedata()

        # Act
        listing = self.inspect(apps_dir=os.path.join(self.applications.name, 'nowhere'))

        # Assert
        self.assertEqual(listing['status'], 'error')
        self.assertIn('could not list', listing['error'])

    def test_the_listing_survives_a_json_round_trip(self) -> None:
        listing = self.inspect('local')
        self.assertEqual(json.loads(json.dumps(listing)), listing)


if __name__ == '__main__':
    unittest.main()
