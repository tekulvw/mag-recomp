"""A release's source policy, never directory contents, determines its platform set."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mag_installer import releasing, release_policy
from mag_installer.model import InstallerError
import test_release_installer as fixtures
REVISION = fixtures.REVISION


class ReleasePlatformPolicyTests(unittest.TestCase):
    def fixture(self, directory, policy='windows-v212'):
        helper = fixtures.ReleaseTests()
        root = helper.kit_root(directory, 'windows-x86_64')
        profile = directory / 'profiles/installer-release.json'
        profile.parent.mkdir()
        profile.write_text(json.dumps({'schema_version': 1, 'policy': policy}))
        manifest = root / releasing.KIT_MANIFEST
        data = json.loads(manifest.read_text())
        data['retail_target'] = 'retail-v2.12'
        manifest.write_text(json.dumps(data))
        output = directory / 'assets'
        output.mkdir()
        return helper, root, profile, output

    def package(self, helper, directory, source, output, host='windows-x86_64', preview=False):
        with patch.dict(os.environ, {'GITHUB_REPOSITORY': releasing.REPOSITORY}):
            payload = directory / ('payload-' + host)
            if not payload.exists():
                payload = helper.payload(directory, host, 'preview-policy' if preview else 'v1.2.3')
            return releasing.package_payload(payload, output,
                'preview-policy' if preview else 'v1.2.3', host, 'preview' if preview else 'release',
                REVISION, source, smoke_verified=True)

    def test_historical_source_and_manifest_keep_the_complete_legacy_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(release_policy.source_policy(Path(tmp) / 'installer'), 'legacy-all')
        self.assertEqual(release_policy.manifest_policy({'schema_version': 1}), 'legacy-all')
        for record in (
            {'schema_version': True},
            {'schema_version': 1, 'targets': ['windows-x86_64']},
            {'schema_version': 2, 'kind': 'release', 'platform_policy': 'unknown', 'targets': []},
            {'schema_version': 2, 'kind': 'release', 'platform_policy': 'windows-v212', 'targets': []},
            {'schema_version': 2, 'kind': 'release', 'platform_policy': 'windows-v212',
             'targets': ['windows-x86_64', 'windows-x86_64']},
            {'schema_version': 2, 'kind': 'preview', 'platform_policy': 'windows-v212',
             'targets': ['windows-x86_64']},
        ):
            with self.subTest(record=record), self.assertRaises(release_policy.PolicyError):
                release_policy.manifest_policy(record)

    def test_verifier_refuses_a_wrong_kit_even_if_packaging_was_bypassed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, profile, output = self.fixture(directory, 'legacy-all')
            manifest = root / releasing.KIT_MANIFEST
            data = json.loads(manifest.read_text()); data['retail_target'] = 'retail-v1.0'
            manifest.write_text(json.dumps(data))
            self.package(helper, directory, root, output)
            profile.write_text(json.dumps({'schema_version': 1, 'policy': 'windows-v212'}))
            with self.assertRaisesRegex(InstallerError, 'retail target'):
                releasing.verify_set(output, root, 'v1.2.3', REVISION)

    def test_native_build_refuses_wrong_kit_before_packager_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            _, root, _, output = self.fixture(directory)
            manifest = root / releasing.KIT_MANIFEST
            data = json.loads(manifest.read_text()); data['retail_target'] = 'retail-v1.0'
            manifest.write_text(json.dumps(data))
            with patch.dict(os.environ, {'GITHUB_REPOSITORY': releasing.REPOSITORY, 'INSTALLER_SOURCE_REVISION': REVISION}), \
                    patch.object(releasing, 'host_key', return_value='windows-x86_64'), \
                    patch.object(releasing, '_check_tk_runtime', side_effect=AssertionError('started tools')):
                with self.assertRaisesRegex(InstallerError, 'retail target'):
                    releasing.build(root, output / 'build', 'v1.2.3')

    def test_legacy_release_refuses_v212_kits_and_single_artifact_verification_does_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, profile, output = self.fixture(directory)
            artifact = self.package(helper, directory, root, output)
            profile.unlink()  # historical source has the exact legacy release contract
            with self.assertRaisesRegex(InstallerError, 'retail target'):
                releasing.verify_artifact(artifact, root)
            with self.assertRaisesRegex(InstallerError, 'retail target'):
                self.package(helper, directory, root, directory / 'other')

    def test_windows_only_release_set_is_selected_by_source_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, _, output = self.fixture(directory)
            self.package(helper, directory, root, output)
            with patch.dict(os.environ, {'GITHUB_REPOSITORY': releasing.REPOSITORY}):
                result = releasing.verify_set(output, root, 'v1.2.3', REVISION)
            self.assertEqual(result['schema_version'], 2)
            self.assertEqual(result['platform_policy'], 'windows-v212')
            self.assertEqual(result['targets'], ['windows-x86_64'])
            self.assertEqual(len(result['files']), 3)  # archive, companion and combined sums

    def test_windows_release_refuses_the_legacy_game_kit(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, _, output = self.fixture(directory)
            manifest = root / releasing.KIT_MANIFEST
            data = json.loads(manifest.read_text()); data['retail_target'] = 'retail-v1.0'
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(InstallerError, 'retail target'):
                self.package(helper, directory, root, output)

    def test_unknown_or_linked_source_policy_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, profile, output = self.fixture(directory, 'unknown')
            with self.assertRaisesRegex(InstallerError, 'policy'):
                self.package(helper, directory, root, output)
            actual = profile.with_suffix('.saved'); profile.rename(actual)
            try: profile.symlink_to(actual)
            except OSError: return
            with self.assertRaisesRegex(InstallerError, 'policy'):
                self.package(helper, directory, root, output)

    def test_extra_platform_cannot_expand_a_windows_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, _, output = self.fixture(directory)
            self.package(helper, directory, root, output)
            (output/'unexpected-linux.tar.gz').write_bytes(b'synthetic extra')
            with self.assertRaises(InstallerError): releasing.verify_set(output, root, 'v1.2.3', REVISION)

    def test_preview_still_requires_all_three_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helper, root, _, output = self.fixture(directory)
            self.package(helper, directory, root, output, preview=True)
            with self.assertRaises(InstallerError): releasing.verify_set(output, root, preview=True)
            for host in ('macos-arm64', 'linux-x86_64'):
                source = helper.kit_root(directory, host)
                self.package(helper, directory, source, output, host, preview=True)
            result = releasing.verify_set(output, root, preview=True)
            self.assertEqual(result['schema_version'], 1)
            self.assertNotIn('platform_policy', result)
