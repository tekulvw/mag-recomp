import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from mag_installer.model import InstallerError
from mag_installer.releasing import check, stage, package_payload, verify_artifact, verify_set, artifact_name, build

ROOT = Path(__file__).resolve().parents[1]
REVISION = 'a' * 40

sys.path.insert(0, str(Path(__file__).resolve().parent))
import minisign_signer as signer  # noqa: E402


class ReleaseTests(unittest.TestCase):
    def test_large_pinned_source_kit_packages_and_verifies_with_a_bounded_budget(self):
        from mag_installer import releasing
        # The reviewed 2.12 kit is about 68 MiB because it carries both runtime roles.
        # These invented bytes cross the former 64 MiB boundary without game data.
        kit = b'synthetic source kit\n' * ((65 * 1024 * 1024) // 21 + 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'assets'
            output.mkdir()
            source = self.kit_root(root, 'windows-x86_64', kit)
            artifact = package_payload(self.payload(root, 'windows-x86_64'), output,
                                       'preview-test', 'windows-x86_64', 'preview', REVISION, source)
            verify_artifact(artifact, ROOT)
            manifest = (source / releasing.KIT_MANIFEST).read_bytes()
            with patch.object(releasing, 'MAX_KIT_BYTES', len(kit) - 1):
                with self.assertRaisesRegex(InstallerError, 'limit'):
                    releasing._kit_record(manifest, kit, 'windows-x86_64')
                with self.assertRaisesRegex(InstallerError, 'limit'):
                    verify_artifact(artifact, ROOT)

    def kit_root(self, root, host, kit_bytes=b'synthetic kit'):
        """A copy of the installer source with a per-host kit, as CI's kit job writes it."""
        stage = root / ('source-' + host)
        shutil.copytree(ROOT, stage, ignore=shutil.ignore_patterns('__pycache__', 'artifacts'))
        (stage / 'release/native-kit.tar.gz').write_bytes(kit_bytes)
        manifest = {'schema_version': 1, 'host': host, 'distribution': 'source-kit',
                    'kit': {'embedded': 'release/native-kit.tar.gz', 'size': len(kit_bytes),
                            'sha256': hashlib.sha256(kit_bytes).hexdigest()}}
        (stage / 'release/player-build.json').write_text(json.dumps(manifest))
        return stage

    def test_source_kit_resource_is_exactly_pinned_and_rejects_other_paths(self):
        from mag_installer.releasing import _extra_resources
        with tempfile.TemporaryDirectory() as temp:
            root = self.kit_root(Path(temp), 'macos-arm64')
            manifest_bytes = (root / 'release/player-build.json').read_bytes()
            self.assertEqual(_extra_resources(root, 'macos-arm64'),
                             {'release/player-build.json': manifest_bytes, 'release/native-kit.tar.gz': b'synthetic kit'})
            with self.assertRaisesRegex(InstallerError, 'another host'):
                _extra_resources(root, 'windows-x86_64')
            (root / 'release/native-kit.tar.gz').write_bytes(b'tampered! kit')
            with self.assertRaises(InstallerError):
                _extra_resources(root)
            manifest = json.loads(manifest_bytes); manifest['kit']['embedded'] = 'game/EBOOT.BIN'
            (root / 'release/player-build.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(InstallerError, 'Unrecognized'):
                _extra_resources(root)
        self.assertEqual(_extra_resources(ROOT), {})  # the checkout's placeholder carries no kit

    def test_set_with_per_host_kits_verifies_against_the_plain_checkout(self):
        # Regression: each host embeds its own kit manifest, and the publishing
        # checkout has only the placeholder; the set must still verify.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); out = root / 'assets'; out.mkdir()
            for host, kit in (('windows-x86_64', b'windows kit'), ('macos-arm64', b'macos kit'), ('linux-x86_64', b'linux kit')):
                package_payload(self.payload(root, host), out, 'preview-test', host, 'preview', REVISION,
                                self.kit_root(root, host, kit))
            manifest = verify_set(out, ROOT, 'preview-test', REVISION, preview=True)
            self.assertEqual(manifest['kind'], 'preview')

    def test_kit_for_another_host_or_tampered_kit_is_refused_in_an_archive(self):
        for case in ('host', 'tampered'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                root = Path(temp); out = root / 'assets'; out.mkdir()
                stage = self.kit_root(root, 'windows-x86_64')
                artifact = package_payload(self.payload(root, 'windows-x86_64'), out, 'preview-test', 'windows-x86_64',
                                           'preview', REVISION, stage)
                verify_artifact(artifact, ROOT)
                changed = root / 'changed'; changed.mkdir(); target = changed / artifact.name
                with zipfile.ZipFile(artifact) as source, zipfile.ZipFile(target, 'w') as destination:
                    for info in source.infolist():
                        data = source.read(info)
                        if case == 'host' and info.filename.endswith('/resources/release/player-build.json'):
                            data = data.replace(b'windows-x86_64', b'macos-arm64')
                        if case == 'tampered' and info.filename.endswith('/resources/release/native-kit.tar.gz'):
                            data = b'tampered! kit'
                        destination.writestr(info, data)
                with self.assertRaises(InstallerError): verify_artifact(target, ROOT)

    def test_release_installer_without_its_kit_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); out = root / 'assets'; out.mkdir()
            with patch.dict(os.environ, {'GITHUB_REPOSITORY': 'tekulvw/mag-recomp'}):
                artifact = package_payload(self.payload(root, 'windows-x86_64'), out, 'v0.1.0', 'windows-x86_64',
                                           'release', REVISION, ROOT, smoke_verified=True)
                with self.assertRaisesRegex(InstallerError, 'must carry its source kit'):
                    verify_artifact(artifact, ROOT)

    def test_native_build_requires_tk_runtime_without_creating_display(self):
        from mag_installer.releasing import _check_tk_runtime
        with patch('mag_installer.releasing.subprocess.run') as run:
            _check_tk_runtime()
            command = run.call_args.args[0]
            self.assertIn('import tkinter', command[-1])
            self.assertNotIn('Tk()', command[-1])
        import subprocess
        with patch('mag_installer.releasing.subprocess.run', side_effect=subprocess.CalledProcessError(1, ['probe'])):
            with self.assertRaisesRegex(InstallerError, 'Tcl/Tk'):
                _check_tk_runtime()

    def test_packager_environment_keeps_only_the_interpreter_library_path(self):
        from mag_installer.releasing import _packager_environment
        scratch = Path('/synthetic/scratch')
        with patch.dict(os.environ, {'LD_LIBRARY_PATH': '/synthetic/python/lib', 'PYTHONPATH': '/elsewhere',
                                     'PYTHONUSERBASE': '/elsewhere'}):
            environment = _packager_environment(scratch)
        self.assertEqual(environment['LD_LIBRARY_PATH'], '/synthetic/python/lib')
        self.assertEqual(environment['PYTHONNOUSERSITE'], '1')
        self.assertEqual(environment['HOME'], str(scratch / 'home'))
        self.assertNotIn('PYTHONPATH', environment)
        self.assertNotIn('PYTHONUSERBASE', environment)
        with patch.dict(os.environ, {}, clear=True):
            self.assertNotIn('LD_LIBRARY_PATH', _packager_environment(scratch))

    def test_frozen_smoke_failure_retains_bounded_decoded_diagnostics(self):
        from mag_installer.releasing import _smoke_command
        import subprocess
        failure = subprocess.CalledProcessError(1, ['fixture', '--help'], output=b'output evidence', stderr=b'x' * 8000 + b'failure evidence')
        with patch('mag_installer.releasing.subprocess.run', side_effect=failure):
            with self.assertRaises(InstallerError) as caught:
                _smoke_command(['fixture', '--help'], timeout=30)
        self.assertIn('output evidence', str(caught.exception))
        self.assertIn('failure evidence', str(caught.exception))
        self.assertIn('exit 1', str(caught.exception))
        self.assertLess(len(str(caught.exception)), 6500)

    def test_macos_app_wraps_cli_binary_and_rejects_wrong_identity(self):
        from mag_installer.releasing import _prepare_launcher, MAC_PLIST
        import plistlib
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'launcher'
            source.write_bytes(b'SYNTHETIC-NOT-EXECUTED')
            payload = root / 'payload'
            binary = _prepare_launcher(source, payload, 'macos-arm64', 'preview-test')
            self.assertEqual(binary.relative_to(payload).as_posix(), 'MAG Installer.app/Contents/MacOS/mag-installer')
            self.assertEqual(binary.read_bytes(), source.read_bytes())
            self.assertEqual(plistlib.loads((payload / MAC_PLIST).read_bytes())['CFBundleExecutable'], binary.name)
            licenses = payload / 'licenses'
            licenses.mkdir()
            for name in ('PYTHON-LICENSE.txt', 'PYINSTALLER-COPYING.txt'):
                (licenses / name).write_text('Fixture notice')
            artifact = package_payload(payload, root / 'out', 'preview-test', 'macos-arm64', 'preview', REVISION, ROOT)
            verify_artifact(artifact, ROOT)
            (payload / MAC_PLIST).write_bytes(b'<plist>wrong identity</plist>')
            with self.assertRaisesRegex(InstallerError, 'metadata'):
                package_payload(payload, root / 'bad', 'preview-test', 'macos-arm64', 'preview', REVISION, ROOT)

    @unittest.skipUnless(sys.platform == 'darwin', 'codesign is macOS-only')
    def test_macos_app_bundle_signature_survives_the_archive(self):
        # A downloaded app whose bundle is unsigned (only the executable's own linker
        # signature) is reported by macOS as damaged. The packager signs the bundle and
        # the archive must carry the seal so the extracted app still verifies.
        from mag_installer.releasing import _prepare_launcher, _sign_mac_app, MAC_APP, MAC_CODE_RESOURCES
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'launcher'
            shutil.copyfile('/usr/bin/true', source)
            payload = root / 'payload'
            _prepare_launcher(source, payload, 'macos-arm64', 'preview-test')
            _sign_mac_app(payload / MAC_APP)
            self.assertTrue((payload / MAC_CODE_RESOURCES).is_file())
            licenses = payload / 'licenses'
            licenses.mkdir()
            for name in ('PYTHON-LICENSE.txt', 'PYINSTALLER-COPYING.txt'):
                (licenses / name).write_text('Fixture notice')
            artifact = package_payload(payload, root / 'out', 'preview-test', 'macos-arm64', 'preview', REVISION, ROOT)
            verify_artifact(artifact, ROOT)
            unpacked = root / 'unpacked'
            subprocess.run(['ditto', '-x', '-k', str(artifact), str(unpacked)], check=True)
            app = next(unpacked.glob('*/' + MAC_APP))
            subprocess.run(['codesign', '--verify', '--strict', str(app)], check=True)

    def payload(self, root, target='macos-arm64', version='preview-test'):
        payload = root / ('payload-' + target)
        payload.mkdir()
        from mag_installer.releasing import _binary_path, _app_plist, MAC_PLIST
        binary = payload / _binary_path(target)
        binary.parent.mkdir(parents=True, exist_ok=True)
        if target.startswith('macos-'):
            (payload / MAC_PLIST).write_bytes(_app_plist(version))
        binary.write_bytes(b'SYNTHETIC ARCHIVE FIXTURE - NEVER EXECUTED')
        binary.chmod(0o755)
        licenses = payload / 'licenses'
        licenses.mkdir()
        (licenses / 'PYTHON-LICENSE.txt').write_text('Synthetic Python license fixture')
        (licenses / 'PYINSTALLER-COPYING.txt').write_text('Synthetic packager license fixture')
        return payload

    def artifact(self, root, target='macos-arm64', version='preview-test', revision=REVISION):
        out = root / 'assets'
        out.mkdir(exist_ok=True)
        return package_payload(self.payload(root, target, version), out, version, target, 'preview', revision, ROOT)

    def test_release_policy_needs_a_release_please_tag_from_this_repository(self):
        self.assertEqual(check('v0.2.0', 'release', 'tekulvw/mag-recomp')['targets'], ['windows-x86_64', 'macos-arm64', 'linux-x86_64'])
        self.assertEqual(check('preview-7', 'preview', 'anyone/fork')['kind'], 'preview')
        for version, repository in [('preview-7', 'tekulvw/mag-recomp'), ('v1', 'tekulvw/mag-recomp'),
                                    ('v0.2.0', 'someone/fork'), ('v0.2.0', 'unknown')]:
            with self.subTest(version=version, repository=repository), self.assertRaises(InstallerError):
                check(version, 'release', repository)
        with self.assertRaises(InstallerError): check('v0.2.0', 'production', 'tekulvw/mag-recomp')

    def test_clean_stage_excludes_untracked_game_cache_and_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source'
            shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns('__pycache__', 'artifacts'))
            for name in ('game/EBOOT.elf', 'cache/compiler.zip', 'tests/private.txt', 'artifacts/local-app'):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'PRIVATE-DECOY')
            destination = stage(source, root / 'clean')
            self.assertTrue((destination / 'scripts/release_installer.py').is_file())
            self.assertTrue((destination / 'scripts/publish_release.py').is_file())
            for path in destination.rglob('*'):
                if path.is_file(): self.assertNotIn(b'PRIVATE-DECOY', path.read_bytes())
            self.assertFalse((destination / 'tests').exists())
            with self.assertRaises(InstallerError): stage(source, destination)

    def test_archive_inventory_modes_hashes_and_no_synthetic_game_claim(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            artifact = self.artifact(root)
            report = verify_artifact(artifact, ROOT)
            self.assertEqual(report['kind'], 'preview')
            self.assertFalse(report['release_ready'])
            self.assertEqual(report['source_revision'], REVISION)
            with zipfile.ZipFile(artifact) as archive:
                self.assertTrue(any(name.endswith('licenses/PYTHON-LICENSE.txt') for name in archive.namelist()))
                binary = next(info for info in archive.infolist() if info.filename.endswith('/mag-installer'))
                self.assertEqual((binary.external_attr >> 16) & 0o777, 0o755)

    def test_archive_member_tampering_and_executable_mode_loss_are_refused(self):
        for mode_only in (False, True):
            with self.subTest(mode_only=mode_only), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                artifact = self.artifact(root)
                (root / 'changed').mkdir()
                changed = root / 'changed' / artifact.name
                with zipfile.ZipFile(artifact) as source, zipfile.ZipFile(changed, 'w') as destination:
                    for info in source.infolist():
                        data = source.read(info)
                        if info.filename.endswith('/mag-installer'):
                            if mode_only: info.external_attr = 0o100644 << 16
                            else: data = b'changed executable'
                        destination.writestr(info, data)
                with self.assertRaises(InstallerError): verify_artifact(changed, ROOT)

    def test_archive_traversal_and_unlisted_member_are_refused(self):
        for name in ('../escape', 'extra.bin'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                artifact = self.artifact(root)
                with zipfile.ZipFile(artifact, 'a') as archive: archive.writestr(name, b'bad')
                with self.assertRaises(InstallerError): verify_artifact(artifact, ROOT)

    def test_exact_preview_set_metadata_and_release_refusal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for target in ('windows-x86_64', 'macos-arm64', 'linux-x86_64'): self.artifact(root, target)
            directory = root / 'assets'
            with self.assertRaises(InstallerError): verify_set(directory, ROOT, 'preview-test', REVISION)
            manifest = verify_set(directory, ROOT, 'preview-test', REVISION, preview=True)
            self.assertEqual(manifest['kind'], 'preview')
            self.assertEqual(len(manifest['files']), 7)
            self.assertTrue((directory / 'SHA256SUMS.txt').is_file())
            self.assertEqual(verify_set(directory, ROOT, 'preview-test', REVISION, preview=True), manifest)
            (directory / 'unexpected.log').write_text('unexpected')
            with self.assertRaises(InstallerError): verify_set(directory, ROOT, 'preview-test', REVISION, preview=True)

    def test_set_refuses_missing_target_wrong_tag_revision_and_altered_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for target in ('windows-x86_64', 'macos-arm64', 'linux-x86_64'): self.artifact(root, target)
            directory = root / 'assets'
            for version, revision in [('wrong-tag', REVISION), ('preview-test', 'b' * 40)]:
                with self.subTest(version=version, revision=revision), self.assertRaises(InstallerError):
                    verify_set(directory, ROOT, version, revision, preview=True)
            verify_set(directory, ROOT, 'preview-test', REVISION, preview=True)
            (directory / 'RELEASE-ASSETS.json').write_text('{}')
            with self.assertRaises(InstallerError): verify_set(directory, ROOT, 'preview-test', REVISION, preview=True)

    def signed_preview_set(self, root, version='preview-7'):
        for target in ('windows-x86_64', 'macos-arm64', 'linux-x86_64'): self.artifact(root, target, version)
        directory = root / 'assets'
        verify_set(directory, ROOT, version, REVISION, preview=True)
        secret = signer.keypair(b'throwaway preview key')[0]
        public = signer.write_public_key(root / 'throwaway.pub', secret)
        return directory, secret, public

    def sign(self, directory, secret, comment, prehashed=True):
        data = (directory / 'SHA256SUMS.txt').read_bytes()
        signer.write_signature(directory / 'SHA256SUMS.txt.minisig', signer.sign(secret, data, comment, prehashed))

    def test_preview_set_signature_is_checked_only_against_the_given_public_key(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory, secret, public = self.signed_preview_set(root)
            with self.assertRaisesRegex(InstallerError, 'no signature'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)
            comment = f'mag-recomp preview preview-7 source {REVISION}'
            self.sign(directory, secret, comment)
            result = verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)
            self.assertEqual(result['signature'], {'key_id': secret.key_id_hex, 'trusted_comment': comment})
            self.assertNotIn('SHA256SUMS.txt.minisig', {record['name'] for record in result['files']})
            self.assertNotIn(b'minisig', (directory / 'RELEASE-ASSETS.json').read_bytes())
            with self.assertRaisesRegex(InstallerError, 'public-key'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True)
            other = signer.write_public_key(root / 'other.pub', signer.keypair(b'other')[0])
            with self.assertRaisesRegex(InstallerError, 'not a trusted key'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=other)
            for bad in (f'mag-recomp preview preview-8 source {REVISION}',
                        f'mag-recomp preview preview-7 source {"b" * 40}',
                        f'mag-recomp release v1.2.3 source {REVISION}'):
                with self.subTest(comment=bad):
                    self.sign(directory, secret, bad)
                    with self.assertRaisesRegex(InstallerError, 'does not verify'):
                        verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)
            self.sign(directory, secret, comment, prehashed=False)
            with self.assertRaisesRegex(InstallerError, 'Legacy'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)
            (directory / 'SHA256SUMS.txt.minisig').write_text(signer.sign(secret, b'other sums', comment))
            with self.assertRaisesRegex(InstallerError, 'does not verify'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)
            (directory / 'SHA256SUMS.txt').unlink()
            (directory / 'RELEASE-ASSETS.json').unlink()
            with self.assertRaisesRegex(InstallerError, 'needs the SHA256SUMS'):
                verify_set(directory, ROOT, 'preview-7', REVISION, preview=True, public_key=public)

    def test_release_set_signature_is_checked_against_the_committed_keys(self):
        tag = 'v1.2.3'

        def report(path, root):
            target = next(target for target in ('windows-x86_64', 'macos-arm64', 'linux-x86_64') if target in path.name)
            return {'target': target, 'version': tag, 'source_revision': REVISION, 'kind': 'release'}

        with tempfile.TemporaryDirectory() as temp, patch('mag_installer.releasing.verify_artifact', report):
            root = Path(temp)
            directory = root / 'assets'
            directory.mkdir()
            for target in ('windows-x86_64', 'macos-arm64', 'linux-x86_64'):
                name = artifact_name(tag, target, False)
                (directory / name).write_bytes(b'synthetic ' + name.encode())
                digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
                (directory / (name + '.sha256')).write_bytes(f'{digest}  {name}\n'.encode())
            self.assertNotIn('signature', verify_set(directory, ROOT, tag, REVISION))
            release = signer.keypair(b'release key')[0]
            recovery = signer.keypair(b'recovery key')[0]
            keys = root / 'update-signing.json'
            keys.write_text(json.dumps({'schema_version': 1, 'repository': 'tekulvw/mag-recomp', 'keys': [
                {'id': release.key_id_hex, 'role': 'release', 'public_key': release.public_key_line},
                {'id': recovery.key_id_hex, 'role': 'recovery', 'public_key': recovery.public_key_line}]}))
            comment = f'mag-recomp release {tag} source {REVISION}'
            for secret in (release, recovery):
                with self.subTest(key=secret.key_id_hex):
                    self.sign(directory, secret, comment)
                    result = verify_set(directory, ROOT, tag, REVISION, trusted_keys=keys)
                    self.assertEqual(result['signature']['key_id'], secret.key_id_hex)
            if not json.loads((ROOT.parent / 'profiles' / 'update-signing.json').read_text())['keys']:
                with self.assertRaisesRegex(InstallerError, 'no public keys'):
                    verify_set(directory, ROOT, tag, REVISION)
            with self.assertRaisesRegex(InstallerError, 'committed public keys'):
                verify_set(directory, ROOT, tag, REVISION, public_key=root / 'x.pub', trusted_keys=keys)
            for bad in (f'mag-recomp release v1.2.4 source {REVISION}',
                        f'mag-recomp preview preview-7 source {REVISION}',
                        f'mag-recomp release {tag} source {"b" * 40}'):
                with self.subTest(comment=bad):
                    self.sign(directory, release, bad)
                    with self.assertRaisesRegex(InstallerError, 'does not verify'):
                        verify_set(directory, ROOT, tag, REVISION, trusted_keys=keys)
            self.sign(directory, signer.keypair(b'stranger')[0], comment)
            with self.assertRaisesRegex(InstallerError, 'not a trusted key'):
                verify_set(directory, ROOT, tag, REVISION, trusted_keys=keys)

    def test_unsafe_version_and_foreign_target_names_are_refused(self):
        for version in ('../escape', '/absolute', 'x\\y', '.', 'x:y'):
            with self.subTest(version=version), self.assertRaises(InstallerError): artifact_name(version, 'windows-x86_64', True)
        for target in ('windows-arm64', 'linux-arm64'):
            with self.subTest(target=target), self.assertRaises(InstallerError): artifact_name('v1', target, True)

    def test_build_refuses_foreign_or_blocked_public_target_without_starting_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'output'
            with patch('mag_installer.releasing.subprocess.run', side_effect=AssertionError('tool execution is forbidden in this source test')):
                with patch('mag_installer.releasing.host_key', return_value='windows-arm64'):
                    with self.assertRaises(InstallerError): build(ROOT, output, 'preview-test', preview=True)
                with self.assertRaises(InstallerError): build(ROOT, output, 'v1', preview=False)
            self.assertFalse(output.exists())

    def test_binary_disguised_as_license_is_not_packaged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = self.payload(root)
            (payload / 'licenses/unexpected.bin').write_bytes(b'\x00binary asset')
            with self.assertRaises(InstallerError):
                package_payload(payload, root / 'out', 'preview-test', 'macos-arm64', 'preview', REVISION, ROOT)
            self.assertEqual(list((root / 'out').glob('*.zip')), [])

    def test_empty_executable_with_rewritten_inventory_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            artifact = self.artifact(root)
            with zipfile.ZipFile(artifact) as archive:
                members = [(info, archive.read(info)) for info in archive.infolist()]
            with zipfile.ZipFile(artifact, 'w') as archive:
                for info, data in members:
                    if info.filename.endswith('/mag-installer'): data = b''
                    if info.filename.endswith('/INVENTORY.json'):
                        inventory = json.loads(data)
                        inventory['files']['MAG Installer.app/Contents/MacOS/mag-installer']['size'] = 0
                        inventory['files']['MAG Installer.app/Contents/MacOS/mag-installer']['sha256'] = hashlib.sha256(b'').hexdigest()
                        data = json.dumps(inventory).encode()
                    archive.writestr(info, data)
            with self.assertRaises(InstallerError): verify_artifact(artifact, ROOT)

    def test_frozen_resource_lookup_uses_bundle_resources_not_cwd(self):
        import mag_installer.__main__ as cli
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch('sys.frozen', True, create=True), patch('sys._MEIPASS', str(root), create=True):
                self.assertEqual(cli.resource_root(), root / 'resources')




class CanonicalTarTrailerTests(unittest.TestCase):
    def test_writer_worst_record_alignment_and_two_zero_block_minimum(self):
        import gzip
        import io
        import tarfile
        from mag_installer.releasing import _archive_entries
        data=b'x'*9216
        buffer=io.BytesIO()
        with tarfile.open(fileobj=buffer,mode='w',format=tarfile.USTAR_FORMAT) as archive:
            info=tarfile.TarInfo('root/file');info.size=len(data);info.mode=0o644
            archive.addfile(info,io.BytesIO(data))
        raw=buffer.getvalue()
        self.assertEqual(len(raw),20480)
        self.assertEqual(raw[9728:],b'\0'*10752)
        for trailer,accepted in ((b'\0'*10752,True),(b'\0'*1024,True),(b'\0'*512,False),
                                 (b'\0'*11264,False),(b'\0'*10751+b'x',False)):
            with self.subTest(length=len(trailer),accepted=accepted), tempfile.TemporaryDirectory() as temp:
                path=Path(temp)/'fixture.tar.gz'
                with gzip.open(path,'wb') as compressed:compressed.write(raw[:9728]+trailer)
                def inspect():
                    with _archive_entries(path) as members:
                        return [(name,size,mode,stream.read()) for name,size,mode,stream in members]
                if accepted:self.assertEqual(inspect(),[('root/file',9216,0o644,data)])
                else:
                    with self.assertRaises(InstallerError):inspect()



class FrozenModuleTests(unittest.TestCase):
    """The frozen installer must carry every module the kit tools it loads in-process import."""

    def kit_source(self, root, tool_text):
        """An installer source with an embedded synthetic kit holding one in-process tool."""
        import io
        import tarfile
        stage = root / 'installer'
        shutil.copytree(ROOT, stage, ignore=shutil.ignore_patterns('__pycache__', 'artifacts'))
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as kit:
            for name, data in (('KIT.json', json.dumps({'source_tree': 'source'}).encode()),
                               ('source/tools/prepare_v212_install.py', tool_text.encode())):
                info = tarfile.TarInfo(name); info.size = len(data)
                kit.addfile(info, io.BytesIO(data))
        kit_bytes = buffer.getvalue()
        (stage / 'release/native-kit.tar.gz').write_bytes(kit_bytes)
        manifest = {'schema_version': 1, 'host': 'windows-x86_64', 'distribution': 'source-kit',
                    'kit': {'embedded': 'release/native-kit.tar.gz', 'size': len(kit_bytes),
                            'sha256': hashlib.sha256(kit_bytes).hexdigest()}}
        (stage / 'release/player-build.json').write_text(json.dumps(manifest))
        return stage

    def test_the_v212_assembly_tool_imports_become_hidden_imports(self):
        from mag_installer import releasing
        imports = releasing.in_process_imports(ROOT)
        # v0.17.0 to v0.18.0 shipped without it: "No module named 'xml.etree'" in Prepare 2.12.
        self.assertIn('xml.etree.ElementTree', imports)
        command = releasing._pyinstaller_command(Path('/synthetic/clean'), Path('/synthetic/scratch'), imports)
        hidden = {command[i + 1] for i, value in enumerate(command) if value == '--hidden-import'}
        self.assertLessEqual(set(imports) | {'tkinter'}, hidden)
        self.assertEqual(command[-1], str(Path('/synthetic/clean/scripts/frozen_installer.py')))

    def test_every_tool_the_installer_loads_in_process_is_listed(self):
        import ast
        from mag_installer.releasing import IN_PROCESS_TOOLS
        loaded = set()
        for path in sorted((ROOT / 'mag_installer').glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            if any(isinstance(node, ast.Attribute) and node.attr == 'spec_from_file_location' for node in ast.walk(tree)):
                loaded |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                           and isinstance(node.value, str) and node.value.startswith('tools/') and node.value.endswith('.py')}
        self.assertIn('tools/prepare_v212_install.py', loaded)
        # The SDK's PKG extractor runs in a child process under the managed Python (extraction_python).
        self.assertLessEqual(loaded - {'tools/pkg_extract.py'}, set(IN_PROCESS_TOOLS))
        for name in IN_PROCESS_TOOLS:
            self.assertTrue((ROOT.parent / name).is_file(), name)

    def test_the_embedded_kit_tool_counts_and_must_use_only_the_standard_library(self):
        from mag_installer.releasing import in_process_imports
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # A kit from another source revision (a rebuilt release) can import something the checkout does not.
            source = self.kit_source(root / 'one', 'import csv\nfrom xml.dom import minidom\n')
            self.assertEqual(in_process_imports(source), ['csv', 'xml.dom'])
            # Beside the checkout's own tool, both count.
            (root / 'one/tools').mkdir()
            (root / 'one/tools/prepare_v212_install.py').write_text('import xml.etree.ElementTree as ET\n')
            self.assertEqual(in_process_imports(source), ['csv', 'xml.dom', 'xml.etree.ElementTree'])
            for text, message in (('import Crypto\n', 'only the standard library'),
                                  ('from . import helper\n', 'relative import')):
                with self.subTest(text=text), self.assertRaisesRegex(InstallerError, message):
                    in_process_imports(self.kit_source(root / str(len(text)), text))

    def test_missing_frozen_modules_accepts_archived_built_in_and_extension_modules(self):
        from mag_installer.releasing import missing_frozen_modules
        modules = ['argparse', 'pyexpat', 'zlib', 'sys', 'xml.etree.ElementTree']
        archived = {'argparse', 'xml', 'xml.parsers', 'xml.parsers.expat'}
        binaries = ['pyexpat.pyd', 'python3.12/lib-dynload/zlib.cpython-312-darwin.so', 'tcl/init.tcl']
        self.assertEqual(missing_frozen_modules(modules, archived, binaries, builtins=('sys',)),
                         ['xml.etree.ElementTree'])
        self.assertEqual(missing_frozen_modules(modules, archived | {'xml.etree.ElementTree'}, binaries,
                                                builtins=('sys',)), [])

    def test_build_checks_the_frozen_archive_and_smokes_prepare_v212(self):
        """build() must keep both guards: the archive inventory and the frozen Prepare 2.12 run."""
        import inspect
        from mag_installer import releasing
        build = inspect.getsource(releasing.build)
        self.assertIn('in_process_imports(root)', build)
        self.assertIn('_check_frozen_modules(', build)
        self.assertIn('kit_tools=', build)
        self.assertIn("'prepare-v212'", inspect.getsource(releasing._smoke))


if __name__ == '__main__': unittest.main()
