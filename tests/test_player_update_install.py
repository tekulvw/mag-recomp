"""Signed synthetic installer handoff; no original files, keys, network or gameplay."""
import hashlib
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'installer/tests'))
import minisign_signer
CXX=shutil.which('c++') or shutil.which('clang++')
CC=shutil.which('cc') or shutil.which('clang')
REV='0123456789abcdef0123456789abcdef01234567'

@unittest.skipUnless(CXX and CC,'C/C++ compiler')
class InstallHandoffTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory(prefix='mag-handoff-core-');cls.addClassCleanup(cls.tmp.cleanup);cls.build=Path(cls.tmp.name)
  obj=[]
  for name in ('monocypher','monocypher-ed25519'):
   out=cls.build/(name+'.o');subprocess.run([CC,'-O1','-c',str(ROOT/f'src/third_party/monocypher/{name}.c'),'-o',str(out)],check=True,timeout=60);obj.append(str(out))
  cls.binary=cls.build/'install-handoff'
  transport=['src/player_portal_macos.mm','-fobjc-arc','-framework','Foundation','-framework','AppKit'] if sys.platform=='darwin' else ['src/player_portal_openssl.cpp','-lssl','-lcrypto']
  sources=['tests/player_update_install.cpp','src/player_update_install.cpp','src/player_update_restore.cpp','src/player_update.cpp','src/player_sha256.cpp','src/player_portal.cpp']
  command=[CXX,'-std=c++17','-O1','-Wall','-Wextra','-Werror','-Isrc',*sources,*obj,*transport,'-pthread','-o',str(cls.binary)]
  result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=120)
  if result.returncode:raise AssertionError(result.stderr)
 def setUp(self):
  self.work=tempfile.TemporaryDirectory(prefix='mag-handoff-fixture-');self.addCleanup(self.work.cleanup);self.root=Path(self.work.name).resolve()
  self.cache=self.root/'cache';self.cache.mkdir(mode=0o700);self.install=self.root/'MAG with spaces';self.install.mkdir();self.tag='v1.3.0';self.platform='linux-x86_64'
  # Test Linux-format portable extraction on macOS too, avoiding a real signed macOS app.
  self.secret,self.key,_=minisign_signer.keypair(b'installer-handoff-fixture')
  self.config=dict(repository='tekulvw/mag-recomp',platform=self.platform,version='1.2.0',keys=[self.key])
  self.tagdir=self.cache/self.tag;self.tagdir.mkdir(mode=0o700)
  self.marker=self.root/'arguments.json';self.archive=f'mag-installer-{self.tag}-{self.platform}.tar.gz';self.prefix=self.archive[:-7]
 def fixture(self,mutate=None,tar_mutate=None,request_mutate=None,archive_mutate=None,launch_delay=0):
  # A frozen-launcher-shaped executable that records only its synthetic update arguments.
  script=('#!'+sys.executable+'\nimport json,sys,time\nfrom pathlib import Path\ntime.sleep('+repr(launch_delay)+')\nPath('+repr(str(self.marker))+').write_text(json.dumps(sys.argv[1:]))\n').encode()
  provenance=dict(schema_version=2,version=self.tag,target=self.platform,kind='release',source_revision=REV,tooling_revision=REV,source_repository='tekulvw/mag-recomp',source_registry_sha256='a'*64,source_encoding='UTF-8-LF',pyinstaller_version='6.0.0',python_version='3.12.0',smoke_verified=True,release_ready=True)
  files={'mag-installer':script,'PROVENANCE.json':json.dumps(provenance).encode(),'NOTICE.txt':b'synthetic'}
  if mutate:mutate(files)
  records={name:dict(size=len(data),sha256=hashlib.sha256(data).hexdigest(),mode=0o755 if name=='mag-installer' or name.endswith('MacOS/mag-installer') else 0o644) for name,data in files.items()}
  files['INVENTORY.json']=json.dumps(dict(schema_version=1,files=records)).encode()
  if self.archive.endswith('.zip'):
   with zipfile.ZipFile(self.tagdir/self.archive,'w',zipfile.ZIP_DEFLATED) as out:
    for name,data in files.items():
     info=zipfile.ZipInfo(self.prefix+'/'+name);info.create_system=3;info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=(0o100000 | (0o755 if name.endswith('MacOS/mag-installer') else 0o644))<<16
     out.writestr(info,data)
  else:
   with tarfile.open(self.tagdir/self.archive,'w:gz',format=tarfile.USTAR_FORMAT) as out:
    for name,data in files.items():
     info=tarfile.TarInfo(self.prefix+'/'+name);info.size=len(data);info.mode=0o755 if name=='mag-installer' or name.endswith('MacOS/mag-installer') else 0o644
     if tar_mutate:tar_mutate(info)
     out.addfile(info,io.BytesIO(data))
  if archive_mutate:
   archive_path=self.tagdir/self.archive;archive_path.write_bytes(archive_mutate(archive_path.read_bytes()))
  archive_bytes=(self.tagdir/self.archive).read_bytes();sha=hashlib.sha256(archive_bytes).hexdigest()
  sums=(sha+'  '+self.archive+'\n').encode();(self.tagdir/'SHA256SUMS.txt').write_bytes(sums)
  signature=minisign_signer.sign(self.secret,sums,f'mag-recomp release {self.tag} source {REV}');(self.tagdir/'SHA256SUMS.txt.minisig').write_text(signature)
  req=dict(schema_version=1,tag=self.tag,archive=self.archive,archive_sha256=sha,archive_size=len(archive_bytes),sums_sha256=hashlib.sha256(sums).hexdigest(),source_revision=REV,output=str(self.install),from_version='1.2.0')
  if request_mutate:request_mutate(req)
  self.request=self.root/'ready.json';self.request.write_text(json.dumps(req))
 def run_handoff(self,ok=False,private_umask=False):
  if ok:self.marker.unlink(missing_ok=True)
  child_options={"umask":0o077} if private_umask and os.name=="posix" else {}
  result=subprocess.run([str(self.binary),json.dumps(self.config),str(self.request),str(self.install),str(self.cache),str(os.getpid())],capture_output=True,text=True,timeout=90,**child_options)
  self.assertEqual(result.returncode==0,ok,result.stderr)
  if not ok:self.assertFalse(self.marker.exists())
  else:
   # The supervisor acknowledges a detached launch before the child writes.
   # Observe that child's complete output before another case or temp cleanup.
   deadline=time.monotonic()+5;arguments=None
   while time.monotonic()<deadline:
    try:
     text=self.marker.read_text()
     value=text.splitlines() if self.platform=='macos-arm64' else json.loads(text)
     if isinstance(value,list) and value and (self.platform!='macos-arm64' or text.endswith('--handoff-window\n')):
      arguments=value;break
    except (OSError,ValueError):pass
    time.sleep(.02)
   self.assertIsInstance(arguments,list,'detached synthetic installer did not finish its argument write')
  return result
 def test_archive_paths(self):
  subprocess.run([str(self.binary),'paths'],check=True,timeout=10)
 def previous(self, version='1.2.0'):
  previous=self.install.with_name(self.install.name+'-build')/'previous';previous.mkdir(parents=True)
  (previous/'previous.json').write_text(json.dumps(dict(schema_version=1,version=version,kept='synthetic',swap='fixture',game=False)))
  for app,ver in [(self.install/'MAG','1.3.0'),(previous/'MAG',version)]:
   (app/'resources').mkdir(parents=True)
   runtime=dict(schema_version=2,version=ver,launcher='bin/MagRecomp',engine='bin/MagEngine')
   (app/'resources/runtime.json').write_text(json.dumps(runtime))
   (app/'resources/package-receipts').mkdir();(app/'bin').mkdir()
   for role in ('launcher','engine'):
    data=('synthetic '+role+ver).encode();(app/runtime[role]).write_bytes(data)
    (app/'resources/package-receipts'/f'{role}.json').write_text(json.dumps(dict(binary_sha256=hashlib.sha256(data).hexdigest())))
   (app/'MAG').write_bytes(b'synthetic supervisor');(app/'MAG').chmod(0o755)
  return previous
 def offer(self,ok=True,clear=True,command='restore-offer'):
  environment=dict(os.environ,MAG_UPDATE_CONFIG=json.dumps(self.config),MAG_UPDATE_CACHE=str(self.cache),MAG_UPDATE_INSTALL_ROOT=str(self.install),MAG_UPDATE_REQUEST=str(self.request))
  if clear:self.request.unlink(missing_ok=True)
  result=subprocess.run([str(self.binary),command],env=environment,capture_output=True,text=True,timeout=30)
  self.assertEqual(result.returncode==0,ok,result.stderr)
  return result
 def test_restore_uses_trusted_newer_installer_and_exact_previous_receipt(self):
  self.fixture();self.run_handoff(ok=True);self.previous();self.config['version']='1.3.0'
  self.offer();request=json.loads(self.request.read_text())
  self.assertEqual((request['schema_version'],request['action'],request['previous_version']),(2,'restore','1.2.0'))
  self.run_handoff(ok=True)
  deadline=time.monotonic()+5
  while time.monotonic()<deadline:
   if self.marker.exists() and '--restore-previous' in self.marker.read_text():break
   time.sleep(.02)
  args=json.loads(self.marker.read_text());self.assertIn('--restore-previous',args)
  self.assertIn('--expect-previous-receipt',args);self.assertIn('--expect-previous-version',args)
 def test_restore_cache_and_receipt_changes_refuse_offer_or_launch(self):
  self.fixture(launch_delay=0.2);self.run_handoff(ok=True)
  previous=self.previous();self.config['version']='1.3.0'
  self.offer();self.marker.unlink()
  receipt=(previous/'previous.json').read_bytes()
  (previous/'previous.json').write_text('{"schema_version":1,"version":"1.1.0"}')
  self.run_handoff();self.offer(ok=False)
  (previous/'previous.json').write_bytes(receipt)
  self.fixture();(self.tagdir/self.archive).write_bytes(b'changed');self.offer(ok=False)
 def test_restore_damaged_previous_is_not_offered(self):
  self.fixture();self.run_handoff(ok=True);previous=self.previous();self.config['version']='1.3.0'
  (previous/'MAG/bin/MagEngine').write_bytes(b'tampered');self.offer(ok=False)
 def test_restore_reference_cannot_move_to_another_installation(self):
  self.fixture();self.run_handoff(ok=True);self.previous();self.config['version']='1.3.0'
  old=self.install;self.install=self.root/'Other MAG';old.rename(self.install)
  old.with_name(old.name+'-build').rename(self.install.with_name(self.install.name+'-build'))
  self.offer(ok=False)
 def test_restore_requires_a_previous_receipt_and_retained_cache(self):
  self.fixture();self.run_handoff(ok=True);previous=self.previous();self.config['version']='1.3.0'
  receipt=previous/'previous.json';data=receipt.read_bytes();receipt.unlink();self.offer(ok=False)
  receipt.write_bytes(data);next(self.cache.glob('restore-*.json')).unlink();self.offer(ok=False)
 def test_restore_unknown_reference_and_unknown_request_are_preserved(self):
  self.fixture();self.run_handoff(ok=True);self.previous();self.config['version']='1.3.0'
  self.request.write_bytes(b'unknown request preserve');self.offer(ok=False,clear=False)
  self.assertEqual(self.request.read_bytes(),b'unknown request preserve')
  self.offer(ok=False,command='restore-stale');self.assertFalse(self.request.exists())
  reference=next(self.cache.glob('restore-*.json'));reference.write_bytes(b'{"unknown":"preserve"}')
  self.offer(ok=False);self.assertEqual(reference.read_bytes(),b'{"unknown":"preserve"}')
 def test_detached_installer_receives_separate_arguments_and_survives_supervisor_exit(self):
  self.fixture(launch_delay=0.2);self.run_handoff(ok=True,private_umask=True)
  args=json.loads(self.marker.read_text());self.assertEqual(args,['update','--output',str(self.install),'--from-version','1.2.0','--expect-version','v1.3.0','--expect-source',REV,'--wait-pid',str(os.getpid()),'--relaunch','--handoff-window'])
 def test_request_cannot_change_installation_or_version(self):
  for field,value in [('output',str(self.root/'other')),('from_version','0.0.1'),('source_revision','b'*40),('archive_size',3),('sums_sha256','0'*64)]:
   with self.subTest(field=field):self.fixture(request_mutate=lambda r:r.update({field:value}));self.run_handoff()
 def test_changed_cache_and_untrusted_signature(self):
  self.fixture();(self.tagdir/self.archive).write_bytes(b'changed');self.run_handoff()
  self.fixture();self.config['keys']=[minisign_signer.keypair(b'stranger')[1]];self.run_handoff()
 def test_provenance_binds_source_target_version_release(self):
  for field,value in [('source_revision','b'*40),('target','windows-x86_64'),('version','2.0.0'),('kind','preview'),('release_ready',False)]:
   def mutate(files):
    p=json.loads(files['PROVENANCE.json']);p[field]=value;files['PROVENANCE.json']=json.dumps(p).encode()
   with self.subTest(field=field):self.fixture(mutate=mutate);self.run_handoff()
 def test_links_escapes_special_modes_collisions_are_rejected_before_extraction(self):
  for kind in ['link','escape','mode','collision']:
   def mutate(info):
    if kind=='link':info.type=tarfile.SYMTYPE;info.linkname='/tmp/escape'
    if kind=='escape':info.name='../escape'
    if kind=='mode':info.mode=0o4755
    if kind=='collision':info.name=self.prefix+'/duplicate'
   with self.subTest(kind=kind):self.fixture(tar_mutate=mutate);self.run_handoff();self.assertFalse((self.root/'escape').exists())
 def test_inventory_hash_cannot_be_replaced_by_archive_signature(self):
  def mutate(files):files['INVENTORY.json']=b'{}'
  # Corrupt a member after inventory construction but before the signed archive is produced.
  self.fixture(tar_mutate=lambda i:setattr(i,'mode',0o755) if i.name.endswith('/NOTICE.txt') else None);self.run_handoff()
 def test_cache_links_and_shared_permissions_are_rejected(self):
  self.fixture();self.cache.chmod(0o777);self.run_handoff();self.cache.chmod(0o700)
  archive=self.tagdir/self.archive;other=self.root/'outside';archive.rename(other);archive.symlink_to(other);self.run_handoff()

 def old(self,path,days=2):
  # Age a folder and its direct entries without touching any link target.
  moment=time.time()-days*86400
  for entry in [*(path.iterdir() if path.is_dir() and not path.is_symlink() else []),path]:
   os.utime(entry,(moment,moment),follow_symlinks=False)
  return path
 def staging(self,name,age=True):
  path=self.cache/name;path.mkdir(mode=0o700);(path/'payload').mkdir(mode=0o700)
  (path/'payload/installer.bin').write_bytes(b'synthetic staged installer')
  return self.old(path) if age else path
 def release(self,tag,age=True):
  path=self.cache/tag;path.mkdir(mode=0o700);(path/'archive.part').write_bytes(b'synthetic partial download')
  return self.old(path) if age else path
 def own(self,stage,pid):
  result=subprocess.run([str(self.binary),'own',str(stage),str(pid)],capture_output=True,text=True,timeout=30)
  self.assertEqual(result.returncode,0,result.stderr)
 def sweep(self):
  result=subprocess.run([str(self.binary),'sweep',json.dumps(self.config),str(self.cache)],capture_output=True,text=True,timeout=60)
  self.assertEqual(result.returncode,0,result.stderr)
  return {line.split(' ',1)[1] for line in result.stdout.splitlines() if line.startswith('removed ')},result.stdout
 def wait_gone(self,pid):
  deadline=time.monotonic()+10
  while time.monotonic()<deadline:
   try:os.kill(pid,0)
   except ProcessLookupError:return
   # A container without a reaping init leaves the exited installer a zombie; it is still gone.
   try:
    if Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0] in ('Z','X'):return
   except (OSError,IndexError):pass
   time.sleep(.05)
  self.fail(f'synthetic installer {pid} did not exit')
 def test_sweep_removes_only_stale_unowned_staging_and_unused_releases(self):
  self.fixture(launch_delay=0.2);self.run_handoff(ok=True);self.previous();self.config['version']='1.3.0'
  [handoff]=self.cache.glob('install-*')
  owner=json.loads((handoff/'owner.json').read_text())
  # launch_update records the detached installer itself, never the departing supervisor.
  self.assertEqual(set(owner),{'schema_version','pid','start','executable'});self.assertNotEqual(owner['pid'],os.getpid())
  self.wait_gone(owner['pid'])
  removed,report=self.sweep();self.assertEqual(removed,set(),report);self.assertIn(f'kept {handoff.name}: recent',report)
  self.old(handoff)
  unrecorded=self.staging('install-1-1-0');young=self.staging('install-2-1-0',age=False)
  live=self.staging('install-3-1-0',age=False);self.own(live,os.getpid());self.old(live)
  ended=self.staging('install-4-1-0',age=False);sleeper=subprocess.Popen(['sleep','30'])
  try:self.own(ended,sleeper.pid)
  finally:sleeper.kill();sleeper.wait()
  self.old(ended)
  outside=self.root/'outside';outside.mkdir();(outside/'keep.txt').write_text('keep')
  linked=self.staging('install-5-1-0',age=False);(linked/'payload/escape').symlink_to(outside);self.old(linked/'payload');self.old(linked)
  aliased=self.cache/'install-6-1-0';aliased.symlink_to(outside,target_is_directory=True)
  shared=self.staging('install-7-1-0');shared.chmod(0o755)
  unknown=self.staging('install-8-1-0',age=False);(unknown/'owner.json').write_text('{"unknown":"preserve"}');self.old(unknown)
  self.old(self.tagdir)
  unused=self.release('v1.1.0');recent=self.release('v1.2.5',age=False);newer=self.release('v1.4.0');other=self.release('not-a-release')
  release_link=self.cache/'v1.0.0';release_link.symlink_to(outside,target_is_directory=True)
  removed,report=self.sweep()
  self.assertEqual(removed,{handoff.name,'install-1-1-0','install-4-1-0','v1.1.0'},report)
  for path in (unrecorded,ended,unused,handoff):self.assertFalse(path.exists(),path)
  for path in (young,live,linked,shared,unknown,self.tagdir,recent,newer,other):self.assertTrue(path.is_dir(),path)
  self.assertIn('kept install-3-1-0: its installer is still running',report)
  self.assertIn(f'kept {self.tag}: retained for restore',report)
  # Links are never followed or removed, inside staging or in place of it.
  self.assertTrue((linked/'payload/escape').is_symlink());self.assertTrue(aliased.is_symlink());self.assertTrue(release_link.is_symlink())
  self.assertEqual((outside/'keep.txt').read_text(),'keep');self.assertEqual([p.name for p in outside.iterdir()],['keep.txt'])
  # The retained installer still backs the restore offer.
  self.assertEqual(self.offer(command='restore-offer-only').stdout.strip(),'1.2.0')
 def test_sweep_keeps_releases_when_any_restore_reference_is_unknown(self):
  self.fixture();self.run_handoff(ok=True);self.config['version']='1.3.0'
  unused=self.release('v1.1.0');(self.cache/('restore-'+'0'*64+'.json')).write_text('{"unknown":"preserve"}')
  removed,report=self.sweep();self.assertNotIn('v1.1.0',removed);self.assertTrue(unused.is_dir())
  self.assertIn('kept v1.1.0: a restore reference could not be read',report)
 def test_startup_offer_memo_rehashes_on_size_or_mtime_change_and_restore_stays_strict(self):
  self.fixture();self.run_handoff(ok=True);previous=self.previous();self.config['version']='1.3.0'
  memo=self.cache/'verified-files.json'
  # The forward update recorded the archive it verified; the offer adds the kept binaries.
  self.assertIn(str(self.tagdir/self.archive),[row['path'] for row in json.loads(memo.read_text())['entries']])
  self.offer(command='restore-offer-only')
  paths=[row['path'] for row in json.loads(memo.read_text())['entries']]
  engine=previous/'MAG/bin/MagEngine';self.assertIn(str(engine),paths)
  original=engine.read_bytes();before=engine.stat()
  def tamper(path,data,stat):
   path.write_bytes(data);os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
  # Same size and mtime: the display offer trusts its memo, but preparing a restore re-hashes.
  tamper(engine,bytes([original[0]^1])+original[1:],before)
  self.offer(command='restore-offer-only')
  self.assertIn('Open Settings and confirm again',self.offer(ok=False).stderr)
  # A newer mtime invalidates the memo row, so the startup offer re-hashes and refuses.
  os.utime(engine,ns=(before.st_atime_ns,before.st_mtime_ns+2_000_000_000));self.offer(ok=False,command='restore-offer-only')
  engine.write_bytes(original);self.offer(command='restore-offer-only')
  # A size change at the remembered mtime also re-hashes.
  current=engine.stat();tamper(engine,original+b'!',current);self.offer(ok=False,command='restore-offer-only')
  tamper(engine,original,current);self.offer(command='restore-offer-only')
  # The archive: a valid consent request written first, then same-size same-mtime tampering.
  self.offer();archive=self.tagdir/self.archive;data=archive.read_bytes();stat=archive.stat()
  tamper(archive,data[:-1]+bytes([data[-1]^1]),stat)
  self.offer(command='restore-offer-only',clear=False)
  self.marker.unlink();self.assertIn('archive hash/size mismatch',self.run_handoff().stderr)
  self.assertIn('Open Settings and confirm again',self.offer(ok=False).stderr)

 @unittest.skipUnless(sys.platform=='darwin','macOS signed ZIP app fixture')
 def test_macos_zip_app_codesign_and_detached_launch(self):
  import plistlib
  self.platform='macos-arm64';self.config['platform']=self.platform
  self.archive=f'mag-installer-{self.tag}-{self.platform}.zip';self.prefix=self.archive[:-4]
  app=self.root/'MAG Installer.app';macos=app/'Contents/MacOS';macos.mkdir(parents=True)
  (app/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable='mag-installer',CFBundleIdentifier='local.mag.synthetic-update',CFBundlePackageType='APPL',CFBundleVersion='1.3.0')))
  source=self.root/'installer.c'
  source.write_text('#include <stdio.h>\nint main(int n,char**v){FILE*f=fopen('+json.dumps(str(self.marker))+',"w");if(!f)return 1;for(int i=1;i<n;i++)fprintf(f,"%s\\n",v[i]);fclose(f);return 0;}\n')
  subprocess.run([CC,str(source),'-o',str(macos/'mag-installer')],check=True,capture_output=True,timeout=30)
  subprocess.run(['/usr/bin/codesign','--force','--sign','-',str(app)],check=True,capture_output=True,timeout=30)
  def mutate(files):
   del files['mag-installer']
   files.update({str(p.relative_to(self.root)):p.read_bytes() for p in app.rglob('*') if p.is_file()})
  self.fixture(mutate=mutate);self.run_handoff(ok=True,private_umask=True)
  deadline=time.monotonic()+5
  while not self.marker.exists() and time.monotonic()<deadline:time.sleep(.02)
  self.assertEqual(self.marker.read_text().splitlines(),['update','--output',str(self.install),'--from-version','1.2.0','--expect-version','v1.3.0','--expect-source',REV,'--wait-pid',str(os.getpid()),'--relaunch','--handoff-window'])
  self.marker.unlink()
  # Valid signed archive/inventory with an app whose embedded signature is damaged.
  def damage(files):
   mutate(files);name='MAG Installer.app/Contents/Info.plist';files[name]=files[name].replace(b'local.mag.synthetic-update',b'local.mag.corrupted-update')
  self.fixture(mutate=damage);self.run_handoff()


 def tar_end(self,raw):
  with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as archive:
   return max((m.offset_data+m.size+511)//512*512 for m in archive.getmembers())
 def test_canonical_ustar_record_padding_can_have_10752_zero_trailer_bytes(self):
  # tarfile writes two end blocks, then pads to a 10KiB record. A final
  # member ending at 9728 modulo10240 therefore needs10752 zero bytes.
  for size in range(0,10240,512):
   self.fixture(mutate=lambda files:files.update({'NOTICE.txt':b'n'*size}))
   raw=gzip.decompress((self.tagdir/self.archive).read_bytes());end=self.tar_end(raw)
   if len(raw)-end==10752:break
  else:self.fail('synthetic fixture did not reach the canonical worst-case alignment')
  self.assertEqual(raw[end:],b'\0'*10752)
  self.run_handoff(ok=True,private_umask=True)
 def test_tar_trailer_still_rejects_too_short_nonzero_and_excessive_padding(self):
  for trailer in (b'\0'*512,b'\0'*10751+b'x',b'\0'*11264):
   def malformed(data):
    raw=gzip.decompress(data);return gzip.compress(raw[:self.tar_end(raw)]+trailer)
   with self.subTest(length=len(trailer),nonzero=bool(trailer.strip(b'\0'))):
    self.fixture(archive_mutate=malformed)
    self.assertIn('Malformed TAR trailer',self.run_handoff().stderr)

if __name__=='__main__':unittest.main()
