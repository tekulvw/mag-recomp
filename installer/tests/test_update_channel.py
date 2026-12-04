"""Which builds get the launcher's update check (player_build.update_channel) and what packaging
writes for it (native_package.update_settings). Synthetic: made-up keys, no game files."""
import base64
import json
from pathlib import Path
import tempfile
import unittest

from mag_installer import player_build
from mag_installer.model import InstallerError
from mag_installer.native_package import update_environment, update_settings, _LAUNCHER
from mag_installer.native_package_linux import _SUPERVISOR as LINUX_SUPERVISOR
from mag_installer.native_package_windows import _SUPERVISOR as WINDOWS_SUPERVISOR

RELEASE = {'kind': 'release', 'source_repository': 'tekulvw/mag-recomp', 'version': 'v0.16.0'}
PREVIEW = {'kind': 'preview', 'source_repository': 'tekulvw/mag-recomp', 'version': 'preview-12'}


def key(seed):
    # The shape of a minisign public key line: "Ed", an 8-byte key id and a 32-byte key (made up).
    return base64.b64encode(b'Ed' + bytes([seed]) * 40).decode()


class UpdateChannelTests(unittest.TestCase):
    def source(self, keys):
        folder = Path(self.tmp.name) / 'source'
        (folder / 'profiles').mkdir(parents=True, exist_ok=True)
        records = [{'id': '0' * 16, 'role': role, 'public_key': k} for role, k in zip(('release', 'recovery'), keys)]
        (folder / 'profiles/update-signing.json').write_text(
            json.dumps({'schema_version': 1, 'repository': 'tekulvw/mag-recomp', 'keys': records}))
        return folder

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_only_release_installers_with_keys(self):
        signed = self.source([key(1), key(2)])
        self.assertEqual(player_build.update_channel(signed, {}, RELEASE),
                         {'repository': 'tekulvw/mag-recomp', 'api': 'https://api.github.com', 'keys': [key(1), key(2)]})
        # No keys listed yet (the repository as shipped): inert everywhere.
        self.assertIsNone(player_build.update_channel(self.source([]), {}, RELEASE))
        # Preview installers, installers run from source, and other repositories' builds: none.
        self.assertIsNone(player_build.update_channel(signed, {}, PREVIEW))
        self.assertIsNone(player_build.update_channel(signed, {}, None))
        self.assertIsNone(player_build.update_channel(signed, {}, {**RELEASE, 'source_repository': 'someone/fork'}))
        self.assertIsNone(player_build.update_channel(Path(self.tmp.name) / 'missing', {}, RELEASE))

    def test_the_repository_file_ships_without_keys(self):
        # profiles/update-signing.json lists no keys until the user adds theirs, so no build checks.
        profile = Path(__file__).resolve().parents[2] / 'profiles/update-signing.json'
        if profile.exists():
            self.assertIsNone(player_build.update_channel(profile.parents[1], {}, RELEASE))

    def test_malformed_keys_stop_the_build(self):
        for bad in ('not base64!', base64.b64encode(b'Ex' + bytes(40)).decode(), base64.b64encode(b'Ed' + bytes(10)).decode()):
            with self.assertRaises(InstallerError):
                player_build.update_channel(self.source([bad]), {}, RELEASE)

    def test_a_test_channel_for_labs(self):
        channel = Path(self.tmp.name) / 'channel.json'
        channel.write_text(json.dumps({'api': 'http://127.0.0.1:8080', 'keys': [key(3)]}))
        environ = {'MAG_UPDATE_TEST_CHANNEL': str(channel)}
        for provenance in (PREVIEW, None):
            self.assertEqual(player_build.update_channel(self.source([]), environ, provenance),
                             {'repository': 'tekulvw/mag-recomp', 'api': 'http://127.0.0.1:8080', 'channel': 'test', 'keys': [key(3)]})
        with self.assertRaises(InstallerError):  # a release installer refuses it
            player_build.update_channel(self.source([key(1)]), environ, RELEASE)
        for api in ('https://api.github.com', 'http://example.invalid:80', 'http://127.0.0.1:8080/path', 'ftp://127.0.0.1'):
            channel.write_text(json.dumps({'api': api, 'keys': [key(3)]}))
            with self.assertRaises(InstallerError, msg=api):
                player_build.update_channel(self.source([]), environ, PREVIEW)
        channel.write_text(json.dumps({'api': 'http://localhost:9', 'keys': []}))
        with self.assertRaises(InstallerError):
            player_build.update_channel(self.source([]), environ, PREVIEW)

    def test_packaging_writes_the_block_only_when_given(self):
        workspace = Path(self.tmp.name) / 'workspace'
        workspace.mkdir()
        (workspace / '.release-please-manifest.json').write_text('{".": "0.15.1"}')
        self.assertIsNone(update_settings({'host': 'linux-x86_64'}, workspace, 'linux-x86_64'))
        block = {'repository': 'tekulvw/mag-recomp', 'api': 'https://api.github.com', 'keys': [key(1)]}
        settings = update_settings({'updates': block}, workspace, 'windows-x86_64')
        self.assertEqual(settings, {**block, 'platform': 'windows-x86_64', 'version': '0.15.1'})
        self.assertEqual(json.loads(update_environment(settings)), settings)
        self.assertNotIn(' ', update_environment(settings))

    def test_supervisors_pass_it_to_setup_only(self):
        # Each supervisor sets MAG_UPDATE_CONFIG for the settings window when setup opens, and passes
        # MAG_UPDATE_CHECK=0 on; without a block (preview and developer builds) it is never set.
        self.assertIn('if(!skipSetup&&mag::update::parse_config(MAG_UPDATE_CONFIG,updateConfig,updateError))', _LAUNCHER)
        self.assertIn('env[@"MAG_UPDATE_CONFIG"]=[NSString stringWithUTF8String:MAG_UPDATE_CONFIG]', _LAUNCHER)
        self.assertNotIn('m[@"updates"]', _LAUNCHER)
        self.assertIn('env[@"MAG_UPDATE_CHECK"]=@"0"', _LAUNCHER)
        self.assertIn('#ifdef MAG_UPDATE_CONFIG\n        /* The update check, for setup only', WINDOWS_SUPERVISOR)
        self.assertIn('set_env(L"MAG_UPDATE_CHECK", L"0")', WINDOWS_SUPERVISOR)
        self.assertIn('#ifdef MAG_UPDATE_CONFIG\n  // The update check, for setup only', LINUX_SUPERVISOR)


if __name__ == '__main__':
    unittest.main()
