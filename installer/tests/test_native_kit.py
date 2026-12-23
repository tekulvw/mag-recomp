import os
import hashlib
import json
import shutil
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from mag_installer import native_kit
from mag_installer.native_recipe import ROLES
from mag_installer.model import InstallerError
from mag_installer.safety import Cancellation, Cancelled

@unittest.skipIf(os.name == 'nt', 'kit preparation is a POSIX maintainer step (CI prepares kits on Linux)')
class NativeKitTests(unittest.TestCase):
    def fixture(self,root):
        source=root/'source';source.mkdir()
        for name in ('src','tools','cmake','profiles'):(source/name).mkdir()
        (source/'CMakeLists.txt').write_text('project(sample)\n')
        (source/'src/main.cpp').write_text('int main() {}\n')
        (source/'profiles/account-secret.json').write_text('PRIVATE')
        (source/'profiles/network-settings.json').write_text('PRIVATE NETWORK SETTINGS')
        (source/'profiles/retail-v2.12-engine-network.json').write_text('{"public_source_profile": true}')
        (source/'local').mkdir();(source/'local/game.bin').write_text('PRIVATE GAME')
        (source/'runs').mkdir();(source/'runs/raw.png').write_text('PRIVATE CAPTURE')
        sdk=root/'sdk';sdk.mkdir()
        self.git('init','-q',str(sdk))
        (sdk/'runtime.txt').write_text('public source\n')
        self.git('-C',str(sdk),'add','runtime.txt')
        self.git('-C',str(sdk),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','fixture')
        revision=self.git('-C',str(sdk),'rev-parse','HEAD').strip()
        self.git('-C',str(sdk),'tag','fixture',revision)
        return source,{role:{'path':str(sdk),'revision':revision} for role in ROLES}

    def git(self,*args):
        return subprocess.check_output(['/usr/bin/git',*args],text=True,stderr=subprocess.PIPE)

    def test_copied_source_kit_passes_retail_212_source_preflight(self):
        from mag_installer import native_recipe
        source = Path(__file__).resolve().parents[2]
        roles = json.loads((source / 'profiles/framework.json').read_text())['ps3recomp']
        if 'runtime-v212' not in roles:
            self.skipTest('Source checkout predates the reviewed 2.12 runtime role')
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = Path(temporary).resolve() / 'source'
            for path in native_kit._source_files(source, Cancellation()):
                copied = snapshot / path.relative_to(source)
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, copied)
            pins = native_recipe.validate_source_tree(snapshot, 'retail-v2.12')
            self.assertIn('runtime-v212', pins)
            # The optional201 engine postpass must travel with its exact review.
            for relative in ('tools/v212_ppu_coherent_reads.py','profiles/retail-v2.12-ppu-coherent-reads.json',
                             'tools/v212_gcm_ref_profile.py','profiles/retail-v2.12-gcm-ref.json'):
                self.assertEqual((snapshot/relative).read_bytes(),(source/relative).read_bytes())

    def test_target_kit_keeps_commit_only_link_runtime_separate_from_generators(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); source, original = self.fixture(root)
            sdk = root / 'sdk'
            (sdk / 'runtime.txt').write_text('reviewed link runtime\n')
            self.git('-C', str(sdk), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-qam', 'reviewed runtime')
            revision = self.git('-C', str(sdk), 'rev-parse', 'HEAD').strip()
            sdks = {r: original[r] for r in ('runtime', 'lifter-spu', 'lifter-ppu')}
            sdks['lifter-ppu-v212'] = original['runtime']
            sdks['runtime-v212'] = {'path': str(sdk), 'revision': revision}
            pins = {r: {'commit': s['revision'], 'tag': 'fixture'} for r, s in sdks.items()}
            pins['runtime-v212'] = {'commit': revision, 'path': 'local/ps3recomp-runtime-v212', 'optional': True}
            with patch('mag_installer.native_kit.validate_source_tree', return_value=pins):
                result = native_kit.prepare(source, sdks, root / 'kit.tar.gz', retail_target='retail-v2.12')
            self.assertEqual(result['kit']['retail_target'], 'retail-v2.12')
            self.assertNotIn('tag', result['kit']['sdks']['runtime-v212'])
            extracted = root / 'extracted'; extracted.mkdir()
            with tarfile.open(root / 'kit.tar.gz') as archive:
                archive.extractall(extracted, filter='data')
            for role, record in sdks.items():
                self.assertEqual(self.git('-C', str(extracted / 'sdks' / role), 'rev-parse', 'HEAD').strip(),
                                 record['revision'])
                if role != 'runtime-v212':
                    # The 2.12 generator checks the declared tag again after the
                    # installer clones the embedded SDK into its build workspace.
                    cloned = root / ('workspace-' + role)
                    self.git('clone', '--quiet', '--no-hardlinks', '--no-checkout',
                             str(extracted / 'sdks' / role), str(cloned))
                    self.assertEqual(self.git('-C', str(cloned), 'rev-parse',
                                              'refs/tags/fixture^{commit}').strip(), record['revision'])
            self.assertNotEqual(sdks['runtime']['revision'], revision)

    def test_refuses_primary_tag_that_names_a_different_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); source, sdks = self.fixture(root)
            sdk = root / 'sdk'
            (sdk / 'runtime.txt').write_text('another commit\n')
            self.git('-C', str(sdk), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-qam', 'another commit')
            wrong = self.git('-C', str(sdk), 'rev-parse', 'HEAD').strip()
            self.git('-C', str(sdk), 'tag', '-f', 'fixture', wrong)
            pins = {r: {'commit': s['revision'], 'tag': 'fixture'} for r, s in sdks.items()}
            with patch('mag_installer.native_kit.validate_source_tree', return_value=pins):
                with self.assertRaisesRegex(InstallerError, 'tag fixture'):
                    native_kit.prepare(source, sdks, root / 'kit.tar.gz')
            self.assertFalse((root / 'kit.tar.gz').exists())

    def test_prepares_only_curated_source_and_shallow_pinned_sdks(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root)
            original_index=(root/'sdk/.git/index').read_bytes()
            output=root/'kit.tar.gz'
            with patch('mag_installer.native_kit.validate_source_tree',return_value={r:{'commit':s['revision'],'tag':'fixture'} for r,s in sdks.items()}):
                descriptor=native_kit.prepare(source,sdks,output)
            self.assertEqual(descriptor['sha256'],hashlib.sha256(output.read_bytes()).hexdigest())
            self.assertEqual(descriptor['size'],output.stat().st_size)
            with tarfile.open(output) as archive:
                names=archive.getnames()
                self.assertFalse(any('account-secret' in n or 'network-settings' in n or 'game.bin' in n or 'raw.png' in n for n in names))
                self.assertIn('source/src/main.cpp',names)
                self.assertIn('source/profiles/retail-v2.12-engine-network.json', names)
                manifest=json.load(archive.extractfile('KIT.json'))
                self.assertEqual(manifest['jobs'],2)
                self.assertNotIn('source_revision',manifest)  # this source is no checkout
                self.assertEqual(manifest['source_bytes'],sum((source/item['path']).stat().st_size for item in manifest['source_inventory']))
                for role in sdks:
                    self.assertIn(f'sdks/{role}/.git/shallow',names)
                    self.assertNotIn(f'sdks/{role}/.git/FETCH_HEAD',names)
                extracted=root/'extracted';extracted.mkdir()
                archive.extractall(extracted,filter='data')
                for role,record in sdks.items():
                    actual=self.git('-C',str(extracted/'sdks'/role),'rev-parse','HEAD').strip()
                    self.assertEqual(actual,record['revision'])
            self.assertEqual((root/'sdk/.git/index').read_bytes(),original_index)

    def test_names_the_source_commit_only_when_the_kit_holds_its_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root)
            (source/'README.md').write_text('not in a kit\n')
            self.git('init','-q',str(source));self.git('-C',str(source),'add','CMakeLists.txt','src','profiles','README.md')
            self.git('-C',str(source),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','source')
            head=self.git('-C',str(source),'rev-parse','HEAD').strip()
            pins={r:{'commit':s['revision'],'tag':'fixture'} for r,s in sdks.items()}
            def revision(name):
                with patch('mag_installer.native_kit.validate_source_tree',return_value=pins):
                    descriptor=native_kit.prepare(source,sdks,root/name)
                self.assertNotIn('source_revision',descriptor['kit'])
                with tarfile.open(root/name) as archive:
                    return json.load(archive.extractfile('KIT.json')).get('source_revision')
            self.assertEqual(revision('clean.tar.gz'),head)
            (source/'README.md').write_text('edited, but not in a kit\n')
            self.assertEqual(revision('elsewhere.tar.gz'),head)
            (source/'src/main.cpp').write_text('int main() { return 1; }\n')
            self.assertIsNone(revision('edited.tar.gz'))
            self.git('-C',str(source),'checkout','-q','--','README.md')
            self.assertIsNone(revision('only-source.tar.gz'))
            self.git('-C',str(source),'add','src/main.cpp')
            self.assertIsNone(revision('staged.tar.gz'))

    def test_packs_the_tagged_splice_commit_beside_the_pinned_lifter(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root)
            sdk=root/'sdk';identity=['-c','user.name=Fixture','-c','user.email=fixture@example.invalid']
            (sdk/'runtime.txt').write_text('fixed\n')
            self.git('-C',str(sdk),*identity,'commit','-qam','fix')
            fixed=self.git('-C',str(sdk),'rev-parse','HEAD').strip()
            self.git('-C',str(sdk),*identity,'tag','-a','-m','fix','mag-recomp/lifter-fixture',fixed)
            pins={r:{'commit':s['revision'],'tag':'fixture'} for r,s in sdks.items()}
            pins['lifter-ppu']['splice_after']={'tag':'mag-recomp/lifter-fixture','commit':fixed}
            with patch('mag_installer.native_kit.validate_source_tree',return_value=pins):
                native_kit.prepare(source,sdks,root/'kit.tar.gz')
            extracted=root/'extracted';extracted.mkdir()
            with tarfile.open(root/'kit.tar.gz') as archive:
                archive.extractall(extracted,filter='data')
            lifter=extracted/'sdks/lifter-ppu'
            self.assertEqual(self.git('-C',str(lifter),'rev-parse','HEAD').strip(),sdks['lifter-ppu']['revision'])
            self.assertEqual(self.git('-C',str(lifter),'rev-parse','refs/tags/mag-recomp/lifter-fixture^{commit}').strip(),fixed)
            self.assertEqual(self.git('-C',str(lifter),'show',fixed+':runtime.txt'),'fixed\n')

            # Roles without a splice commit stay single-commit.
            with self.assertRaises(subprocess.CalledProcessError):
                self.git('-C',str(extracted/'sdks/runtime'),'rev-parse','--verify','refs/tags/mag-recomp/lifter-fixture')
            # A list packs every tagged commit.
            (sdk/'runtime.txt').write_text('second fix\n')
            self.git('-C',str(sdk),*identity,'commit','-qam','second fix')
            second=self.git('-C',str(sdk),'rev-parse','HEAD').strip()
            self.git('-C',str(sdk),*identity,'tag','-a','-m','second fix','mag-recomp/lifter-fixture-2',second)
            pins['lifter-ppu']['splice_after']=[{'tag':'mag-recomp/lifter-fixture','commit':fixed},
                                                {'tag':'mag-recomp/lifter-fixture-2','commit':second}]
            with patch('mag_installer.native_kit.validate_source_tree',return_value=pins):
                native_kit.prepare(source,sdks,root/'kit-list.tar.gz')
            listed=root/'extracted-list';listed.mkdir()
            with tarfile.open(root/'kit-list.tar.gz') as archive:
                archive.extractall(listed,filter='data')
            for tag,commit,text in (('mag-recomp/lifter-fixture',fixed,'fixed\n'),('mag-recomp/lifter-fixture-2',second,'second fix\n')):
                self.assertEqual(self.git('-C',str(listed/'sdks/lifter-ppu'),'rev-parse','refs/tags/'+tag+'^{commit}').strip(),commit)
                self.assertEqual(self.git('-C',str(listed/'sdks/lifter-ppu'),'show',commit+':runtime.txt'),text)
            # A tag that names another commit is refused.
            pins['lifter-ppu']['splice_after']={'tag':'mag-recomp/lifter-fixture','commit':fixed}
            pins['lifter-ppu']['splice_after']['commit']=sdks['lifter-ppu']['revision']
            with patch('mag_installer.native_kit.validate_source_tree',return_value=pins):
                with self.assertRaisesRegex(InstallerError,'does not name its pinned commit'):
                    native_kit.prepare(source,sdks,root/'refused.tar.gz')

    def test_owned_git_operations_disable_background_maintenance_before_archiving(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source, sdks = self.fixture(root)
            original = native_kit._git
            observed = []
            def audited(argv, cwd, env, token):
                # Query Git itself, since its process-local configuration must
                # keep background tasks from changing .git during the archive.
                values = []
                for setting in ('maintenance.auto', 'gc.auto'):
                    result = subprocess.run(['/usr/bin/git', 'config', '--get', setting],
                                            cwd=cwd, env=env, capture_output=True, text=True)
                    values.append(result.stdout.strip())
                self.assertEqual(values, ['false', '0'])
                observed.append(argv)
                return original(argv, cwd, env, token)
            pins = {r: {'commit': s['revision'], 'tag': 'fixture'} for r, s in sdks.items()}
            with patch('mag_installer.native_kit.validate_source_tree', return_value=pins), \
                 patch('mag_installer.native_kit._git', side_effect=audited):
                native_kit.prepare(source, sdks, root/'kit.tar.gz')
            self.assertTrue(observed)

    def test_git_checkout_source_refuses_untracked_files_in_allowlisted_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root)
            identity=['-c','user.name=Fixture','-c','user.email=fixture@example.invalid']
            self.git('init','-q',str(source))
            self.git('-C',str(source),'add','CMakeLists.txt','src/main.cpp','profiles/retail-v2.12-engine-network.json')
            self.git('-C',str(source),*identity,'commit','-qm','fixture')
            (source/'src/scratch-capture.txt').write_text('UNTRACKED')
            pins={r:{'commit':s['revision'],'tag':'fixture'} for r,s in sdks.items()}
            with patch('mag_installer.native_kit.validate_source_tree',return_value=pins):
                with self.assertRaisesRegex(InstallerError,'untracked.*src/scratch-capture.txt'):
                    native_kit.prepare(source,sdks,root/'refused.tar.gz')
                self.assertFalse((root/'refused.tar.gz').exists())
                self.git('-C',str(source),'add','src/scratch-capture.txt')
                self.git('-C',str(source),*identity,'commit','-qm','tracked')
                native_kit.prepare(source,sdks,root/'kit.tar.gz')
                self.assertTrue((root/'kit.tar.gz').is_file())

    def test_invalid_source_preflight_and_existing_output_fail_before_publish(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root);output=root/'kit.tar.gz'
            with self.assertRaises(InstallerError):native_kit.prepare(source,sdks,output)
            self.assertFalse(output.exists())
            output.write_bytes(b'KEEP')
            with self.assertRaises(InstallerError):native_kit.prepare(source,sdks,output)
            self.assertEqual(output.read_bytes(),b'KEEP')

    def test_cancelled_prepare_never_creates_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source,sdks=self.fixture(root);output=root/'kit.tar.gz'
            token=Cancellation();token.cancel()
            with self.assertRaises(Cancelled):native_kit.prepare(source,sdks,output,token=token)
            self.assertFalse(output.exists())
