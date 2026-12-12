"""Target dispatch uses installed metadata; original inputs stay in normal update recovery."""
import unittest
from mag_installer.model import InstallerError
from mag_installer.update_handoff import target_update_options


class TargetAwareUpdateHandoffTests(unittest.TestCase):
    def test_canonical_installed_v212_dispatches_to_normal_target_aware_updater(self):
        metadata = dict(retail_target='retail-v2.12', content_profile='retail-v2.12',
                        build_options=dict(voice=True, game_controls=False, x86_level='v3'))
        self.assertEqual(target_update_options(metadata), {'retail_target': 'retail-v2.12'})
        self.assertEqual(target_update_options({'retail_target': 'retail-v2.12'}),
                         {'retail_target': 'retail-v2.12'})

    def test_legacy_and_explicit_v1_keep_normal_default(self):
        for metadata in ({}, {'target': 'v1'}, {'retail_target': 'retail-v1.0'},
                         {'target': 'v1', 'content_profile': 'retail-v1.0'}):
            with self.subTest(metadata=metadata):
                self.assertEqual(target_update_options(metadata), {})

    def test_unknown_conflicting_or_malformed_targets_fail_closed(self):
        for metadata in ({'target': 'v2.12'}, {'retail_target': 'other'},
                         {'retail_target': 'retail-v2.12', 'target': 'v1'},
                         {'retail_target': 'retail-v2.12', 'content_profile': 'other'},
                         {'target': ''}, {'target': []}, {'target': {}}, {'target': True}):
            with self.subTest(metadata=metadata), self.assertRaises(InstallerError):
                target_update_options(metadata)


class Retail212UpdateTransactionTests(unittest.TestCase):
    """Real updater locks, selection recovery and swaps; only the native build is synthetic."""
    def fixture(self, stack, root, host, options=None):
        from pathlib import Path
        import json
        import sys
        import time
        from unittest.mock import patch
        from mag_installer import installs, player_build, update as updating
        from mag_installer.pipeline import _write_json
        from mag_installer.safety import Cancellation
        from test_v212_migration import make_pair
        from test_update_handoff import REVISION
        output=root/'MAG';output.mkdir();cache=root/'cache'
        app=make_pair(output,host,'1.2.0','retail-v2.12')
        options=options or {'voice':False,'game_controls':False,'x86_level':'v3'}
        runtime=updating.read_runtime(app,host);runtime['build_options']=options
        updating.runtime_path(app,host).write_text(json.dumps(runtime))
        (output/'home').mkdir();(output/'home/settings.json').write_text('{"keep":"newer settings"}')
        (output/'logs').mkdir();(output/'logs/owned.log').write_text('keep log')
        prepared=root/'prepared';prepared.mkdir();decrypted=root/'decrypted'
        for name in ('EBOOT.elf','bin/mage_g.elf','bin/libpace_g.prx'):
            path=decrypted/'USRDIR'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'\x7fELFsynthetic')
        firmware=cache/'firmware/libsre.prx';firmware.parent.mkdir(parents=True);firmware.write_bytes(b'\x7fELFsynthetic firmware')
        import hashlib
        stack.enter_context(patch('mag_installer.input_guide.load_reviewed',return_value={
            'firmware':[{'sha256':hashlib.sha256(firmware.read_bytes()).hexdigest()}]}))
        packages=root/'selected packages';packages.mkdir();(packages/'extra.pkg').write_bytes(b'synthetic selected PKG')
        package_receipt={'schema_version':1,'packages':[{'name':'synthetic additional package','sha256':'a'*64}]}
        (output/'game/additional-packages.json').write_text(json.dumps(package_receipt))
        installs.record(cache,output,host=host,version='1.2.0',retail_target='retail-v2.12',
                        game_folder=str(prepared),decrypted_dir=str(decrypted),
                        firmware=str(root/'original-no-longer-present/libsre.prx'),firmware_copy=True,
                        package_folder=str(packages),peak_build_bytes=1)
        stack.enter_context(patch.object(player_build,'_manifest',return_value={'host':host,'retail_target':'retail-v2.12','kit':{}}))
        stack.enter_context(patch.object(player_build,'host_key',return_value=host))
        stack.enter_context(patch.object(player_build,'readiness',return_value={'ready':True}))
        stack.enter_context(patch.object(player_build,'installer_provenance',return_value={
            'kind':'release','version':'v1.3.0','source_revision':REVISION,'source_repository':player_build.UPDATE_REPOSITORY}))
        stack.enter_context(patch.object(sys,'frozen',True,create=True))
        stack.enter_context(patch.object(updating,'running_reason',return_value=None))
        stack.enter_context(patch.object(updating,'check_space'))
        calls=[]
        def native_build(kit,source,destination,store,**arguments):
            calls.append((source,arguments.copy()))
            inputs=player_build.locate_v212_inputs(source,arguments['firmware'],arguments['decrypted_dir'])
            inputs['package_folder']=str(arguments['package_folder'])
            callbacks=arguments['_update'];build=player_build.build_folder(destination)
            status,_=callbacks['prepare']({'host':host,'retail_target':'retail-v2.12'})
            stage=build/'package';stage.mkdir();staged=make_pair(stage,host,'1.3.0','retail-v2.12')
            record=updating.read_runtime(staged,host);record['build_options']=options
            updating.runtime_path(staged,host).write_text(json.dumps(record))
            (stage/'game/additional-packages.json').write_bytes((destination/'game/additional-packages.json').read_bytes())
            _write_json(build/'build.json',status)
            callbacks['swap'](status)
            import hashlib
            binding={'inputs':{'firmware':{'sha256':hashlib.sha256(firmware.read_bytes()).hexdigest()}}}
            player_build._remember(store,source,destination,host,inputs,binding,destination/updating.app_name(host),
                                   [],time.monotonic(),1,Cancellation(),lambda event:None)
            return destination
        stack.enter_context(patch.object(player_build,'install',side_effect=native_build))
        return output,cache,prepared,decrypted,firmware,packages,calls

    def test_normal_and_bound_updates_keep_target_inputs_packages_and_restore_both_directions(self):
        from contextlib import ExitStack
        import hashlib
        from pathlib import Path
        import tempfile
        from mag_installer import installs, player_build, update as updating, update_handoff
        from test_update import digest_tree
        from test_update_handoff import REVISION
        for host in ('macos-arm64','windows-x86_64'):
            for mode in ('normal-explicit','normal-inferred','bound'):
                with self.subTest(host=host,mode=mode), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                    root=Path(temporary).resolve()
                    output,cache,source,decrypted,firmware,packages,calls=self.fixture(stack,root,host)
                    settings=(output/'home/settings.json').read_bytes();game=digest_tree(output/'game')
                    if mode=='bound':
                        update_handoff.run(root,output,cache,from_version='1.2.0',expect_version='v1.3.0',expect_source=REVISION)
                    else:
                        player_build.update(root,output,cache,**({'retail_target':'retail-v2.12'} if mode=='normal-explicit' else {}))
                    self.assertEqual(len(calls),1)
                    selected,arguments=calls[0]
                    self.assertEqual(selected,source)
                    self.assertEqual(arguments['retail_target'],'retail-v2.12')
                    self.assertEqual(Path(arguments['decrypted_dir']),decrypted)
                    self.assertEqual(Path(arguments['firmware']),firmware)
                    self.assertEqual(Path(arguments['package_folder']),packages)
                    self.assertEqual(arguments['_update']['voice'],False)
                    self.assertEqual(arguments['_update']['environ']['MAG_GAME_CONTROLS'],'0')
                    self.assertEqual(arguments['_update']['environ']['MAG_X86_LEVEL'],'v3')
                    # An app without an explicit SPU lift selection takes the current default.
                    self.assertNotIn('MAG_V212_SPU_LIFT',arguments['_update']['environ'])
                    self.assertEqual(updating.app_version(output/updating.app_name(host),host),'1.3.0')
                    remembered=installs.entry(cache,output)
                    self.assertEqual(remembered['retail_target'],'retail-v2.12')
                    self.assertEqual(Path(remembered['package_folder']),packages)
                    for version,previous in (('1.3.0','1.2.0'),('1.2.0','1.3.0')):
                        receipt=player_build.build_folder(output)/'previous/previous.json'
                        update_handoff.run(root,output,cache,from_version=version,expect_version='v1.3.0',
                            expect_source=REVISION,restore_previous=True,expect_previous_version=previous,
                            expect_previous_receipt=hashlib.sha256(receipt.read_bytes()).hexdigest())
                        self.assertEqual(updating.app_version(output/updating.app_name(host),host),previous)
                        self.assertEqual(updating.read_runtime(output/updating.app_name(host),host)['retail_target'],'retail-v2.12')
                    self.assertEqual(len(calls),1)  # restore never builds or looks for game inputs
                    self.assertEqual((output/'home/settings.json').read_bytes(),settings)
                    self.assertEqual(digest_tree(output/'game'),game)
                    self.assertEqual((output/'logs/owned.log').read_text(),'keep log')

    def test_an_explicit_spu_lift_selection_is_kept_by_updates(self):
        from contextlib import ExitStack
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from mag_installer import player_build
        for host in ('macos-arm64','windows-x86_64'):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                stack.enter_context(patch.dict('os.environ',{},clear=False))
                import os; os.environ.pop('MAG_V212_SPU_LIFT',None)
                root=Path(temporary).resolve()
                output,cache,source,decrypted,firmware,packages,calls=self.fixture(stack,root,host,options={
                    'voice':False,'game_controls':True,'x86_level':None,'v212_spu_lift':'none'})
                player_build.update(root,output,cache,retail_target='retail-v2.12')
                self.assertEqual(calls[0][1]['_update']['environ']['MAG_V212_SPU_LIFT'],'none')

    def test_missing_remembered_inputs_and_package_selection_refuse_before_build(self):
        from contextlib import ExitStack
        from pathlib import Path
        import tempfile
        from mag_installer import installs, player_build
        from test_update import digest_tree
        for missing in ('decrypted','firmware','packages'):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                root=Path(temporary).resolve()
                output,cache,source,decrypted,firmware,packages,calls=self.fixture(stack,root,'macos-arm64')
                if missing=='decrypted': (decrypted/'USRDIR/bin/libpace_g.prx').unlink()
                elif missing=='firmware': firmware.unlink()
                else:
                    remembered=installs.entry(cache,output);remembered.pop('package_folder')
                    installs.record(cache,output,**{key:value for key,value in remembered.items() if key not in ('output','recorded')})
                before=digest_tree(output)
                with self.assertRaises(InstallerError):
                    player_build.update(root,output,cache,retail_target='retail-v2.12')
                self.assertEqual(calls,[])
                self.assertEqual(digest_tree(output),before)

    def test_installed_v212_never_silently_dispatches_to_v1(self):
        from contextlib import ExitStack
        from pathlib import Path
        import tempfile
        from mag_installer import player_build
        from test_update import digest_tree
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            root=Path(temporary).resolve()
            output,cache,*_,calls=self.fixture(stack,root,'macos-arm64')
            before=digest_tree(output)
            with self.assertRaisesRegex(InstallerError,'target|2.12'):
                player_build.update(root,output,cache,retail_target='retail-v1.0')
            self.assertEqual(calls,[])
            self.assertEqual(digest_tree(output),before)

    def test_bound_restore_revalidates_migrated_previous_app_against_its_kept_game(self):
        from contextlib import ExitStack
        import hashlib
        from pathlib import Path
        import sys
        import tempfile
        from unittest.mock import patch
        from mag_installer import player_build, update as updating, update_handoff
        from mag_installer.pipeline import _write_json
        from test_update_handoff import REVISION
        from test_v212_migration import make_pair
        for host in ('macos-arm64','windows-x86_64'):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                root=Path(temporary).resolve();output=root/'MAG';output.mkdir();build=root/'MAG-build';build.mkdir()
                make_pair(output,host,'1.2.0','retail-v1.0')
                (output/'home').mkdir();(output/'home/settings.json').write_text('keep migrated settings')
                stage=build/'package';stage.mkdir();make_pair(stage,host,'1.3.0','retail-v2.12')
                status={'schema_version':2,'layout':2,'state':'building','output':str(output),'build':str(build)}
                write=lambda record:_write_json(build/'build.json',record)
                updating.start_swap(output,build,status,host,'update');updating.run_swap(output,build,status,host,write)
                self.assertTrue((build/'previous/game/PS3_GAME/USRDIR/EBOOT.elf').is_file())
                stack.enter_context(patch.object(player_build,'_manifest',return_value={'host':host,'kit':{}}))
                stack.enter_context(patch.object(player_build,'host_key',return_value=host))
                stack.enter_context(patch.object(player_build,'installer_provenance',return_value={
                    'kind':'release','version':'v1.3.0','source_revision':REVISION,'source_repository':player_build.UPDATE_REPOSITORY}))
                stack.enter_context(patch.object(sys,'frozen',True,create=True))
                stack.enter_context(patch.object(updating,'running_reason',return_value=None))
                for current,previous,target in (('1.3.0','1.2.0','retail-v1.0'),('1.2.0','1.3.0','retail-v2.12')):
                    receipt=build/'previous/previous.json'
                    update_handoff.run(root,output,root/'cache',from_version=current,expect_version='v1.3.0',
                        expect_source=REVISION,restore_previous=True,expect_previous_version=previous,
                        expect_previous_receipt=hashlib.sha256(receipt.read_bytes()).hexdigest())
                    app=output/updating.app_name(host);updating.verify_app(app,host,output)
                    self.assertEqual(updating.app_version(app,host),previous)
                    self.assertEqual(updating.read_runtime(app,host).get('retail_target','retail-v1.0'),target)
                    self.assertEqual((output/'home/settings.json').read_text(),'keep migrated settings')

    def test_cli_infers_installed_target_preserves_decryption_choice_and_rejects_explicit_conflict(self):
        from contextlib import ExitStack, redirect_stdout, redirect_stderr
        import io
        from pathlib import Path
        import shutil
        import tempfile
        from mag_installer.__main__ import main
        for target in (None,'retail-v1.0','retail-v2.12'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                root=Path(temporary).resolve()
                output,cache,source,decrypted,firmware,packages,calls=self.fixture(stack,root,'macos-arm64')
                selected=root/'new decrypted selection';shutil.copytree(decrypted,selected)
                arguments=['update','--output',str(output),'--cache',str(cache),'--decrypted-dir',str(selected),'--json']
                if target is not None: arguments.extend(['--target',target])
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()): code=main(arguments)
                self.assertEqual(code,2 if target=='retail-v1.0' else 0)
                if target=='retail-v1.0': self.assertEqual(calls,[])
                else:
                    self.assertEqual(len(calls),1)
                    self.assertEqual(Path(calls[0][1]['decrypted_dir']),selected)
                    self.assertEqual(calls[0][1]['retail_target'],'retail-v2.12')
