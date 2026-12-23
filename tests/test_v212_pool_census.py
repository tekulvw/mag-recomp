"""Synthetic checks of the lab-only 2.12 pool census: profile, observer and normaliser. No game inputs."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import v212_pool_census as census
from tools import v212_pool_census_profile as profile_tool


def fnv_zero(length):
    h=14695981039346656037
    for _ in range(length):h=(h*1099511628211)&((1<<64)-1)
    return h


class ProfileTests(unittest.TestCase):
    def test_profile_is_exact_and_rejects_changes(self):
        profile=profile_tool.load_profile()
        self.assertEqual(profile['elf_sha256'],'705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3')
        self.assertEqual(profile['manager']['ea'],0x1784290)
        self.assertEqual(profile['settle']['types'],[13,39,45,14])
        self.assertFalse(profile['runtime_accepted'])
        for record in ({},dict(profile,target='retail-v1.0'),dict(profile,extra=True),
                dict(profile,manager=dict(profile['manager'],ea=0x1784294)),
                dict(profile,record=dict(profile['record'],size=168)),
                dict(profile,settle=dict(profile['settle'],stable_polls=1))):
            with self.subTest(record=list(record)[:2]),self.assertRaises(ValueError):profile_tool.validate_profile(record)

    def test_wrong_image_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            image=Path(td)/'wrong.elf';image.write_bytes(b'synthetic, not an engine image')
            with self.assertRaisesRegex(ValueError,'ELF identity'):profile_tool.verify_engine(image)

    def test_header_carries_identities_and_layout_only(self):
        header=profile_tool.guard_header(profile_tool.load_profile())
        self.assertIn('census_guards[]',header)
        self.assertIn('0x01784290u, 0x01784280u, 2u',header)
        self.assertIn('census_settle_types[] = {13u, 39u, 45u, 14u}',header)
        self.assertIn('census_settle_require_type = 13u',header)
        self.assertIn('{0x0000000du, 124u, 4u, "state"}',header)
        self.assertIn('{0xffffffffu, 4u, 4u, "handle"}',header)
        self.assertEqual(header.count('ULL}'),len(profile_tool.SPANS))

    def test_build_is_off_by_default_and_engine_scoped(self):
        option=(ROOT/'cmake/MagRetailTarget.cmake').read_text()
        self.assertRegex(option,r'option\(MAG_V212_POOL_CENSUS\n    "[^"]*" OFF\)')
        self.assertIn('MAG_V212_POOL_CENSUS applies only to MAG_RETAIL_TARGET=retail-v2.12',option)
        cmake=(ROOT/'CMakeLists.txt').read_text()
        block=cmake[cmake.index('if(MAG_V212_POOL_CENSUS)'):]
        block=block[:block.index('\n        endif()\n')]
        for needle in ('PRIVATE src/v212_pool_census.cpp','MAG_V212_POOL_CENSUS_OBSERVER=1','v212-pool-census-guard='):
            self.assertIn(needle,block)
            self.assertEqual(cmake.count(needle),1,needle)
        main=(ROOT/'src/main.cpp').read_text()
        self.assertIn('#ifdef MAG_V212_POOL_CENSUS_OBSERVER\n    /*',main)


class InstallerGateTests(unittest.TestCase):
    def test_lab_option_is_off_unless_asked_and_never_in_release(self):
        sys.path.insert(0,str(ROOT/'installer'))
        from mag_installer.player_build import pool_census_lab_enabled
        from mag_installer.model import InstallerError
        preview=dict(kind='preview')
        self.assertFalse(pool_census_lab_enabled({},True,preview))
        self.assertFalse(pool_census_lab_enabled({'MAG_V212_POOL_CENSUS_LAB':'0'},True,preview))
        self.assertTrue(pool_census_lab_enabled({'MAG_V212_POOL_CENSUS_LAB':'1'},True,preview))
        for environ,v212,provenance in (({'MAG_V212_POOL_CENSUS_LAB':'yes'},True,preview),
                ({'MAG_V212_POOL_CENSUS_LAB':'1'},False,preview),
                ({'MAG_V212_POOL_CENSUS_LAB':'1'},True,dict(kind='release'))):
            with self.subTest(environ=environ,v212=v212,provenance=provenance),self.assertRaises(InstallerError):
                pool_census_lab_enabled(environ,v212,provenance)

    def test_recipe_admits_only_the_census_switch(self):
        recipe=(ROOT/'installer/mag_installer/native_recipe.py').read_text()
        pattern=re.search(r"r'-D\(\?:MAG_GENERATED_PPU_OPT.*?\)', a\)",recipe,re.S)
        self.assertIsNotNone(pattern)
        self.assertIn("|MAG_V212_POOL_CENSUS=(?:ON|OFF)",pattern.group(0))


@unittest.skipIf(os.name=='nt' or not shutil.which('c++'),'POSIX fixture with a C++ compiler')
class ObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();out=Path(cls.tmp.name)
        header=profile_tool.guard_header(profile_tool.load_profile())
        # The fixture's guest memory is zero at every guard span.
        for span in profile_tool.load_profile()['guard_spans']:
            header=header.replace(f"0x{span['fnv64']}ULL",f'0x{fnv_zero(span["length"]):016x}ULL')
        (out/'mag_v212_pool_census_profile.h').write_text(header)
        cls.binary=out/'fixture'
        subprocess.run(['c++','-std=c++17','-pthread','-Wall','-Wextra','-Werror','-I',str(out),'-I',str(ROOT/'src'),
            str(ROOT/'src/v212_pool_census.cpp'),str(ROOT/'tests/v212_pool_census_fixture.cpp'),'-o',str(cls.binary)],check=True)

    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def run_mode(self,mode,name=None):
        run=Path(self.tmp.name)/(name or mode);run.mkdir()
        env={k:v for k,v in os.environ.items() if not k.startswith('MAG_V212_POOL_CENSUS')}
        result=subprocess.run([str(self.binary),mode,str(run)],capture_output=True,text=True,env=env,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return run,result

    def test_switch_off_installs_nothing(self):
        run,result=self.run_mode('off')
        self.assertIn('init=0',result.stdout)
        self.assertEqual(result.stderr,'')
        self.assertEqual(sorted(p.name for p in run.iterdir()),['census-label.txt'])

    def test_explicit_bad_requests_are_refused_visibly(self):
        for mode,reason in (('bad-dir','not an existing directory'),('bad-poll','POLL_MS'),
                ('bad-families','RAW_FAMILIES needs'),('bad-timed','TIMED_S'),
                ('bad-raw','RAW_BYTES'),('bad-guard','does not match the 2.12 pool census profile')):
            with self.subTest(mode=mode):
                run,result=self.run_mode(mode)
                self.assertIn('init=-1',result.stdout)
                self.assertIn('[mag-v212-census] rejected: ',result.stderr)
                self.assertIn(reason,result.stderr)
                self.assertFalse(list(run.glob('pool-census-*')))

    def test_settled_reload_and_request_snapshots(self):
        run,result=self.run_mode('capture')
        self.assertIn('init=1',result.stdout)
        files=sorted(run.glob('pool-census-*.json'))
        self.assertEqual([p.name for p in files],['pool-census-001.json','pool-census-002.json','pool-census-003.json'])
        self.assertFalse(list(run.glob('*.tmp')))
        snaps=[json.loads(p.read_text()) for p in files]
        self.assertEqual([s['trigger'] for s in snaps],['settled','settled','request'])
        self.assertEqual([s['sequence'] for s in snaps],[1,2,3])
        first=snaps[0]
        self.assertEqual(first['label'],'sab/synthetic_map/row-1_join_')
        self.assertEqual(first['manager'],dict(ea='0x01784290',state=2,ready=True,type_count=60,records_ea='0x01900000'))
        self.assertEqual(first['errors'],[])
        self.assertEqual(first['integrity'],'headers_unchanged')
        families={f['type']:f for f in first['families']}
        self.assertEqual(len(families),60)
        self.assertEqual([(r['slot'],r['object_id'],r['token']) for r in families[13]['rows']],
            [(0,'0x0d800000','0x13000000'),(1,'0x0d800001','0x13000001'),(5,'0x0d800005','0x13000005')])
        self.assertEqual(len(families[39]['rows']),5)
        self.assertEqual(families[2]['rows'],[dict(slot=3,object_id='0x02800003',token='0x02000003',
            fields=dict(handle=(0x1000+2*0x40+3)<<16|0x55))])
        self.assertFalse(families[0]['configured'])
        for f in first['families']:
            for row in f['rows']:
                self.assertEqual(set(row),{'slot','object_id','token','fields'} | ({'triggers','trigger_array'} if f['type']==13 else set())
                    | ({'explicit_id'} if f['type']==14 else set()) | ({'element_refs'} if f['type']==21 else set()))
        self.assertEqual(families[21]['rows'][0]['element_refs'],[dict(offset=200,family=14,slot=0)])
        self.assertEqual(families[14]['errors'],[])
        self.assertEqual(families[14]['rows'][0]['object_id'],'0x0e000000')
        self.assertEqual([o['handle'] for o in first['trigger_objects']],[5<<16|0x11,6<<16|0x22,7<<16|0x33])
        self.assertNotIn('object_hex',first['trigger_objects'][0])
        trig={r['slot']:r['triggers'] for r in families[13]['rows']}
        self.assertEqual([(h['offset'],h['depth'],h['index'],h['handle']) for h in trig[1]],
            [(404,1,0,6<<16|0x22),(404,1,1,5<<16|0x11)])
        self.assertEqual([(h['offset'],h['handle']) for h in trig[0]],[(404,7<<16|0x33)])
        self.assertEqual({r['slot']:r['trigger_array'] for r in families[13]['rows']},
            {0:dict(offset=404,count=1),1:dict(offset=404,count=2),5:dict(offset=404,count=0)})
        self.assertEqual(trig[5],[])
        objective=next(r for r in families[13]['rows'] if r['slot']==1)
        handle=lambda t,slot:(0x1000+t*0x40+slot)<<16|0x55
        self.assertEqual(objective['fields'],dict(handle=handle(13,1),state=3,fsp_type=1,owner_team=1,forward_spawn_handle=handle(39,2),
            position_x=0,position_y=0,position_z=0))
        spawn=next(r for r in families[39]['rows'] if r['slot']==2)
        self.assertEqual(spawn['fields'],dict(handle=handle(39,2),active=1,team=1,user_class=3,category=2,
            fsp_enabled=1,spawn_type=8,linked_handle=handle(14,0),
            position_x=0,position_y=0,position_z=0))
        self.assertEqual(families[45]['rows'][0]['fields'],dict(handle=handle(45,0),position_x=0x3fc00000,
            position_y=0xc0100000,position_z=0x42c80000))
        docs=census.normalise(files,trigger='any')
        doc=docs['sab/synthetic_map/row-1_join_']
        self.assertTrue(doc['consistent'])
        supply=doc['families']['45']['rows'][0]
        self.assertEqual({k:supply[k] for k in ('family','slot','packed_id','token','allocation_ordinal')},
            dict(family=45,slot=0,packed_id='0x2d800000',token='0x45000000',allocation_ordinal=0))
        self.assertEqual(supply['decoded'],dict(authored_id=None,position=[1.5,-2.25,100.0],
            handle=dict(index=0x1000+45*0x40,salt=0x55)))
        self.assertEqual(len(supply['handle_observations']),3)
        objective=next(r for r in doc['families']['13']['rows'] if r['slot']==1)
        self.assertEqual(objective['decoded'],dict(state=3,fsp_type=1,owner_team=1,net_index=1,authored_id=None,
            position=[0.0,0.0,0.0],triggers=None,
            triggers_error='trigger name offset unknown (needs raw family 13 and --expected)',
            forward_spawn=dict(family=39,slot=2,token='0x39000002',source='level'),
            handle=dict(index=0x1000+13*0x40+1,salt=0x55)))
        self.assertIsNone(next(r for r in doc['families']['13']['rows'] if r['slot']==0)['decoded']['forward_spawn'])
        spawn=next(r for r in doc['families']['39']['rows'] if r['slot']==2)
        self.assertEqual(spawn['decoded']['linked'],dict(family=14,slot=0,token='0x14000000',source='replicated'))
        turret=census.normalise(files,families=(21,))['sab/synthetic_map/row-1_join_']['families']['21']['rows'][0]
        self.assertEqual(turret['decoded']['parent'],dict(offset=200,family=14,slot=0,packed_id='0x0e000000',
            token='0x14000000',source='replicated'))
        emplacement=doc['families']['14']
        self.assertEqual((emplacement['rows'][0]['source'],emplacement['allocation']['order']),
            ('replicated','creator_named_slots'))
        self.assertEqual(doc['families']['13']['rows'][0]['source'],'level')
        self.assertEqual({k:spawn['decoded'][k] for k in ('active','team','user_class','category','fsp_enabled','spawn_type')},
            dict(active=1,team=1,user_class=3,category=2,fsp_enabled=1,spawn_type=8))
        self.assertEqual(doc['families']['45']['kind'],'supply_point')
        self.assertTrue(doc['families']['39']['allocation']['contiguous_from_zero'])
        # Objective slots 0, 1 and 5 leave a hole: the order is not derivable from one snapshot.
        self.assertEqual(doc['families']['13']['allocation']['order'],'not_derivable_from_one_snapshot')
        self.assertEqual({r['allocation_ordinal'] for r in doc['families']['13']['rows']},{None})
        self.assertIsNone(doc['row'])
        self.assertIn('unknown map name form',doc['row_error'])
        self.assertEqual(doc['families']['13']['observations'],3)

    def test_raw_prefix_is_opt_in(self):
        run,_=self.run_mode('raw')
        snap=json.loads((run/'pool-census-001.json').read_text())
        self.assertEqual(snap['raw_prefix_bytes'],64)
        row=next(f for f in snap['families'] if f['type']==13)['rows'][0]
        self.assertEqual(len(row['prefix_hex']),128)
        self.assertEqual(row['prefix_hex'][40:56],'130000000d800000')

    def test_raw_bodies_only_for_chosen_families(self):
        run,_=self.run_mode('raw-families')
        snap=json.loads((run/'pool-census-001.json').read_text())
        self.assertEqual(snap['raw_families'],[13,45])
        families={f['type']:f for f in snap['families']}
        self.assertEqual(len(families[13]['rows'][0]['prefix_hex']),1024)  # capped at the 512-byte stride
        self.assertEqual(len(families[45]['rows'][0]['prefix_hex']),256)
        self.assertNotIn('prefix_hex',families[39]['rows'][0])

    def test_trigger_names_in_objective_array_order(self):
        run,_=self.run_mode('raw-families','raw-families-triggers')
        expected={'mag_synthetic_final':dict(format='mag_v212_census_expected_tokens',map='mag_synthetic_final',
            objective={'0x13000001':dict(triggers=['0x7a000002','0x7a000001']),'0x13000000':dict(triggers=['0x7a000003'])})}
        doc=census.normalise([run/'pool-census-001.json'],families=(13,),expected=expected)['sab/synthetic_map/row-1_join_']
        self.assertEqual(doc['trigger_name']['offset'],188)
        rows={r['slot']:r['decoded'] for r in doc['families']['13']['rows']}
        self.assertEqual(rows[1]['triggers'],['0x7a000002','0x7a000001'])
        self.assertEqual(rows[0]['triggers'],['0x7a000003'])
        self.assertEqual(rows[5]['triggers'],[])
        self.assertNotIn('triggers_error',rows[1])
        self.assertEqual(doc['trigger_rule'],dict(array_offset=404,order='array index',bounds=['observer_count'],
            owner_check=dict(offset=172,matched=3,rejected=0,unchecked=0)))
        flat={'mag_synthetic_final':dict(format='mag_v212_census_expected_tokens',map='mag_synthetic_final',
            trigger=['0x7a000001','0x7a000002','0x7a000003'],objective={})}
        doc=census.normalise([run/'pool-census-001.json'],families=(13,),expected=flat)['sab/synthetic_map/row-1_join_']
        self.assertEqual(doc['trigger_name']['offset'],188)
        given=census.normalise([run/'pool-census-001.json'],families=(13,),trigger_name_offset=188)
        self.assertEqual(given['sab/synthetic_map/row-1_join_']['families']['13']['rows'][1]['decoded']['triggers'],
            ['0x7a000002','0x7a000001'])

    def test_timed_snapshots_after_a_settled_snapshot(self):
        run,_=self.run_mode('timed')
        snaps=[json.loads(p.read_text()) for p in sorted(run.glob('pool-census-*.json'))]
        self.assertEqual([(s['trigger'],s.get('offset_ms')) for s in snaps[:3]],
            [('settled',None),('timed',1000),('timed',2000)])
        self.assertLess(snaps[1]['uptime_ms']+500,snaps[2]['uptime_ms'])
        docs=census.normalise(sorted(run.glob('pool-census-*.json')),trigger='timed')
        # One document per timed offset, each naming its offset_ms.
        self.assertEqual(sorted(docs),['sab/synthetic_map/row-1_join_@1000ms','sab/synthetic_map/row-1_join_@2000ms'])
        for offset in (1000,2000):
            doc=docs[f'sab/synthetic_map/row-1_join_@{offset}ms']
            self.assertEqual((doc['offset_ms'],doc['families']['13']['observations']),(offset,1))
            self.assertEqual(census.output_name(doc),f'sab_synthetic_map_row-1_join.t{offset}.bindings.json')

    def test_faults_are_recorded_without_crashing(self):
        run,_=self.run_mode('faults')
        snap=json.loads((run/'pool-census-001.json').read_text())
        families={f['type']:f for f in snap['families']}
        self.assertEqual(families[2]['errors'],['object ID does not encode type and slot'])
        self.assertTrue(families[2]['rows'][0]['id_mismatch'])
        self.assertEqual(families[39]['errors'],['allocated slot beyond capacity'])
        self.assertEqual(families[45]['errors'],['element storage unreadable'])
        self.assertEqual({r.get('error') for r in families[45]['rows']},{'unreadable'})
        self.assertEqual(families[46]['errors'],['record names type 47'])
        self.assertEqual(families[46]['rows'],[])
        arrays={r['slot']:r['trigger_array'] for r in families[13]['rows']}
        self.assertEqual(arrays,{0:dict(offset=404,error='array bounds invalid'),
            1:dict(offset=404,error='array entry 1 is not a trigger'),5:dict(offset=404,count=0)})
        doc=census.normalise([run/'pool-census-001.json'])['sab/synthetic_map/row-1_join_']
        self.assertEqual(sorted(e['type'] for e in doc['excluded']),[2,39,45])
        self.assertEqual(sorted(doc['families']),['13','14','21'])
        decoded={r['slot']:r['decoded'] for r in doc['families']['13']['rows']}
        self.assertEqual([(decoded[s]['triggers'],decoded[s].get('triggers_error')) for s in (0,1,5)],
            [(None,'array bounds invalid'),(None,'array entry 1 is not a trigger'),([],None)])

    def test_unready_manager_snapshot_only_on_request(self):
        run,_=self.run_mode('not-ready')
        snap=json.loads((run/'pool-census-001.json').read_text())
        self.assertEqual(snap['trigger'],'request')
        self.assertEqual(snap['errors'],['manager not ready'])
        self.assertEqual(snap['families'],[])


def synthetic_snapshot(seq,label,tokens,trigger='settled',type_=13):
    bitmap=bytearray(128)
    for slot in tokens:bitmap[4*(slot//32):4*(slot//32)+4]=(int.from_bytes(bitmap[4*(slot//32):4*(slot//32)+4],'big')|1<<slot%32).to_bytes(4,'big')
    rows=[dict(slot=s,object_id=f'0x{type_<<24|0x800000|s:08x}',token=f'0x{t:08x}') for s,t in sorted(tokens.items())]
    return dict(format='mag_v212_pool_census',schema_version=1,image=dict(elf_sha256=census.ELF_SHA256),
        trigger=trigger,sequence=seq,label=label,utc='2026-01-01T00:00:00Z',integrity='headers_unchanged',changed_types=[],
        families=[dict(type=type_,configured=True,capacity=128,allocated=len(rows),bitmap_hex=bitmap.hex(),rows=rows,errors=[])],errors=[])


class TriggerArrayTests(unittest.TestCase):
    NAME=20

    OWNER=0x0d800000  # the objective in slot 0

    def trigger_body(self,number,owner=OWNER,size=224):
        body=bytearray(size);body[self.NAME:self.NAME+4]=(0x7a000000+number).to_bytes(4,'big')
        if size>=176:body[172:176]=owner.to_bytes(4,'big')
        return body.hex()

    def normalise(self,hits,body=None,array=None,bodies=None):
        """The objective row and trigger rule for (offset, depth, index, trigger number) hits.

        `bodies` replaces the trigger bodies by trigger number; None leaves one out."""
        snap=synthetic_snapshot(1,'dom/x/r',{0:0xaa});row=snap['families'][0]['rows'][0]
        row['triggers']=[dict(offset=o,depth=d,index=i,handle=n<<16|1) for o,d,i,n in hits]
        for hit,(_,_,_,n) in zip(row['triggers'],hits):
            text=(bodies or {}).get(n,self.trigger_body(n))
            if text is not None:hit['object_hex']=text
        if body is not None:row['prefix_hex']=body.hex()
        if array is not None:row['trigger_array']=array
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'pool-census-001.json';path.write_text(json.dumps(snap))
            doc=census.normalise([path],trigger_name_offset=self.NAME)['dom/x/r']
        self.row=doc['families']['13']['rows'][0]
        return self.row['decoded'],doc['trigger_rule']

    def body(self,begin,end):
        return bytes(404)+begin.to_bytes(4,'big')+end.to_bytes(4,'big')+end.to_bytes(4,'big')

    def test_a_pointer_at_another_offset_is_not_the_objectives_trigger(self):
        # The first stray has more hits than the real array, and one is a direct pointer.
        decoded,rule=self.normalise([(320,0,0,9),(360,1,55,7),(360,1,56,8),(404,1,0,1),(1560,1,63,2)])
        self.assertEqual(decoded['triggers'],['0x7a000001'])
        self.assertEqual(rule,dict(array_offset=404,order='array index',bounds=['first_gap'],
            owner_check=dict(offset=172,matched=1,rejected=0,unchecked=0)))
        self.assertNotIn('trigger_rejected',self.row)

    def test_a_pointer_after_a_gap_is_past_the_end_of_the_array(self):
        decoded,_=self.normalise([(404,1,0,1),(404,1,1,2),(404,1,3,3)])
        self.assertEqual(decoded['triggers'],['0x7a000001','0x7a000002'])

    def test_several_triggers_keep_the_array_order(self):
        decoded,_=self.normalise([(404,1,2,1),(404,1,0,3),(404,1,1,2)])
        self.assertEqual(decoded['triggers'],['0x7a000003','0x7a000002','0x7a000001'])

    def test_an_objective_without_triggers_has_an_empty_list(self):
        for hits in ([],[(360,1,56,8)],[(404,1,5,8)],[(404,0,0,8)]):
            with self.subTest(hits=hits):
                decoded,_=self.normalise(hits)
                self.assertEqual(decoded['triggers'],[])
                self.assertNotIn('triggers_error',decoded)

    def test_a_known_count_bounds_adjacent_strays(self):
        hits=[(404,1,0,1),(404,1,1,2)]  # entry 1 follows the array without a gap
        for bound,args in (('raw_body_count',dict(body=self.body(0x20000,0x20004))),
                           ('observer_count',dict(array=dict(offset=404,count=1))),
                           ('observer_count',dict(body=self.body(0x20000,0x20008),array=dict(offset=404,count=1)))):
            with self.subTest(bound=bound):
                decoded,rule=self.normalise(hits,**args)
                self.assertEqual((decoded['triggers'],rule['bounds']),(['0x7a000001'],[bound]))

    def test_a_trigger_owned_by_another_objective_is_rejected_and_recorded(self):
        # Entry 1 lies directly after the array, so only its owner shows that it is an over-read.
        foreign={2:self.trigger_body(2,owner=0x0d800001)}
        for args in ({},dict(array=dict(offset=404,count=2))):
            with self.subTest(args=args):
                decoded,rule=self.normalise([(404,1,0,1),(404,1,1,2)],bodies=foreign,**args)
                self.assertEqual(decoded['triggers'],['0x7a000001'])
                self.assertEqual(self.row['trigger_rejected'],
                    [dict(file='pool-census-001.json',index=1,owner='0x0d800001',token='0x7a000002')])
                self.assertEqual(rule['owner_check'],dict(offset=172,matched=1,rejected=1,unchecked=0))

    def test_an_owner_that_was_not_captured_leaves_the_array_rule(self):
        decoded,rule=self.normalise([(404,1,0,1),(404,1,2,2)],bodies={1:self.trigger_body(1,size=64)})
        self.assertEqual(decoded['triggers'],['0x7a000001'])
        self.assertEqual(rule['owner_check'],dict(offset=172,matched=0,rejected=0,unchecked=1))
        decoded,rule=self.normalise([(404,1,0,1)],bodies={1:None})
        self.assertEqual((decoded['triggers'],decoded['triggers_error']),(None,'trigger object body not captured'))
        self.assertEqual(rule['owner_check']['unchecked'],1)

    def test_missing_entries_and_bad_bounds_are_reported(self):
        for args,reason in ((dict(array=dict(offset=404,count=3)),'trigger array entry 1 of 3 not captured'),
                            (dict(array=dict(offset=404,error='array entries unreadable')),'array entries unreadable'),
                            (dict(body=self.body(0x20004,0x20000)),'array bounds invalid')):
            with self.subTest(reason=reason):
                decoded,_=self.normalise([(404,1,0,1)],**args)
                self.assertEqual((decoded['triggers'],decoded['triggers_error']),(None,reason))

    def test_malformed_arrays_are_refused(self):
        for array in ({},dict(offset=400,count=1),dict(offset=404),dict(offset=404,count=-1),dict(offset=404,count=1,error='x')):
            with self.subTest(array=array),self.assertRaises(ValueError):self.normalise([],array=array)


class NormaliserTests(unittest.TestCase):
    def write(self,root,name,snap):
        path=Path(root)/name;path.write_text(json.dumps(snap));return path

    def test_repeated_joins_agree_or_report_variants(self):
        with tempfile.TemporaryDirectory() as td:
            a=self.write(td,'pool-census-001.json',synthetic_snapshot(1,'dom/x/r1',{0:0xaa,2:0xbb}))
            b=self.write(td,'pool-census-002.json',synthetic_snapshot(2,'dom/x/r1',{0:0xaa,2:0xbb}))
            c=self.write(td,'pool-census-003.json',synthetic_snapshot(3,'dom/x/r2',{0:0xaa,2:0xbb}))
            d=self.write(td,'pool-census-004.json',synthetic_snapshot(4,'dom/x/r2',{0:0xbb,2:0xaa}))
            e=self.write(td,'pool-census-005.json',synthetic_snapshot(5,'dom/x/r2',{0:0xcc},trigger='request'))
            docs=census.normalise([a,b,c,d,e])
            self.assertTrue(docs['dom/x/r1']['consistent'])
            self.assertEqual(docs['dom/x/r1']['families']['13']['observations'],2)
            r2=docs['dom/x/r2']
            self.assertFalse(r2['consistent'])
            self.assertIsNone(r2['families']['13']['rows'])
            self.assertEqual([v['snapshots'] for v in r2['families']['13']['variants']],
                [['pool-census-003.json'],['pool-census-004.json']])
            out=Path(td)/'out'
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(census.main([td,'--out',str(out)]),0)
            self.assertEqual(sorted(p.name for p in out.iterdir()),['dom_x_r1.bindings.json','dom_x_r2.bindings.json'])
            with self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
                census.main([td,'--out',str(out)])

    def test_labels_become_structured_rows(self):
        self.assertEqual(census.parse_row('sab/mag_cosmodrome_final/mode0-attack1-defend2'),
            dict(mode='sab',mode_enum=0,map='mag_cosmodrome_final',profile_id='mode0-attack1-defend2',
                 attack_faction=1,attack_faction_name='Raven',defend_faction=2,defend_faction_name='SVER',
                 canonical_label='sab/mag_cosmodrome_final/mode0-attack1-defend2'))
        self.assertEqual(census.parse_row('acquisition/subpen/mode1-attack1-defend0')['canonical_label'],
            'acq/mag_alaska_subpen_final/mode1-attack1-defend0')
        self.assertEqual(census.parse_row('acquisition/panama/mode1-attack0-defend1')['map'],'mag_panama_military_base_final')
        self.assertEqual(census.parse_row('sabotage/cosmodrome/mode0-attack1-defend2')['canonical_label'],
            'sab/mag_cosmodrome_final/mode0-attack1-defend2')
        self.assertEqual(census.parse_row('acquisition/voz/mode1-attack0-defend2'),
            census.parse_row('acq/mag_voz_final/mode1-attack0-defend2'))
        row=census.parse_row('dom/mag_canal_final/mag_canal_final-Valor')
        self.assertEqual((row['mode_enum'],row['attack_faction'],row['defend_faction']),(2,0,1))
        row=census.parse_row('acq/mag_example_new_final/mode1-attack0-defend2')
        self.assertEqual((row['attack_faction'],row['defend_faction']),(0,2))
        for label in ('training','sab/mag_cosmodrome_final','sab/mag_cosmodrome_final/mode1-attack1-defend2',
                'sab/mag_cosmodrome_final/mode0-attack1-defend0','sab/mag_cosmodrome_final/mode0-attack2-defend2',
                'dom/mag_canal_final/mag_canal_final-Raven','dom/mag_canal_final/mag_baku_final-Valor',
                'dom/mag_new_final/mag_new_final-Valor','esc/mag_cosmodrome_final/x','sab/Cosmodrome/mode0-attack1-defend2'):
            with self.subTest(label=label),self.assertRaises(ValueError):census.parse_row(label)

    def test_every_pc_map_alias_parses(self):
        rows={'cosmodrome':('sabotage','mode0-attack1-defend2','mag_cosmodrome_final'),
              'kennicott':('sabotage','mode0-attack2-defend0','mag_kennicott_final'),
              'remote_comms':('sabotage','mode0-attack0-defend1','mag_remote_comms_final'),
              'voz':('acquisition','mode1-attack0-defend2','mag_voz_final'),
              'subpen':('acquisition','mode1-attack1-defend0','mag_alaska_subpen_final'),
              'panama':('acquisition','mode1-attack0-defend1','mag_panama_military_base_final'),
              'baku':('domination','mag_baku_final-Raven','mag_baku_final'),
              'canal':('domination','mag_canal_final-Valor','mag_canal_final'),
              'unalaska':('domination','mag_unalaska_final-SVER','mag_unalaska_final')}
        short={'sabotage':'sab','acquisition':'acq','domination':'dom'}
        for alias,(mode,profile,full) in rows.items():
            with self.subTest(alias=alias):
                row=census.parse_row(f'{mode}/{alias}/{profile}')
                self.assertEqual((row['map'],row['mode']),(full,short[mode]))
                self.assertEqual(row,census.parse_row(f'{short[mode]}/{full}/{profile}'))

    def test_interdiction_labels_become_structured_rows(self):
        self.assertEqual(census.parse_row('interdiction/raven/interdiction-raven-sver'),
            dict(mode='int',mode_enum=5,map='mag_interdiction_raven_final',profile_id='interdiction-raven-sver',
                 attack_faction=2,attack_faction_name='SVER',defend_faction=1,defend_faction_name='Raven',
                 canonical_label='int/mag_interdiction_raven_final/interdiction-raven-sver'))
        factions={'valor':0,'raven':1,'sver':2}
        for owner,defend in factions.items():
            full=f'mag_interdiction_{owner}_final'
            for attacker,attack in factions.items():
                profile=f'interdiction-{owner}-{attacker}'
                labels=[f'{mode}/{name}/{profile}' for mode in ('int','interdiction') for name in (owner,full)]
                for label in labels:
                    with self.subTest(label=label):
                        if attacker==owner:
                            with self.assertRaises(ValueError):census.parse_row(label)
                            continue
                        row=census.parse_row(label)
                        self.assertEqual((row['map'],row['attack_faction'],row['defend_faction']),(full,attack,defend))
                        self.assertEqual(row['canonical_label'],f'int/{full}/{profile}')
        for label in ('interdiction/raven/interdiction-valor-sver','interdiction/sver/interdiction-raven-valor',
                'interdiction/raven/mode5-attack2-defend1','interdiction/raven/mag_interdiction_raven_final-SVER',
                'interdiction/raven/interdiction-raven-SVER','interdiction/raven/interdiction-raven-sver-2',
                'interdiction/raven','interdiction/voz/interdiction-raven-sver',
                'interdiction/mag_voz_final/interdiction-raven-sver','interdiction/Raven/interdiction-raven-sver',
                'sab/raven/mode0-attack2-defend1','dom/raven/interdiction-raven-sver'):
            with self.subTest(label=label),self.assertRaises(ValueError):census.parse_row(label)

    def test_interdiction_snapshots_normalise_with_their_row(self):
        with tempfile.TemporaryDirectory() as td:
            label='interdiction/sver/interdiction-sver-raven'
            path=self.write(td,'pool-census-001.json',synthetic_snapshot(1,label,{0:0xa0,1:0xa1}))
            doc=census.normalise([path])[label]
            self.assertIsNone(doc['row_error'])
            self.assertEqual((doc['row']['attack_faction_name'],doc['row']['defend_faction_name']),('Raven','SVER'))
            self.assertEqual(census.output_name(doc),'interdiction_sver_interdiction-sver-raven.bindings.json')

    def test_escalation_labels_become_three_faction_rows(self):
        maps={'silverback':('mag_3fsabotage_valor_final',[1,0,2]),'magma':('mag_3fsabotage_raven_final',[0,1,2]),
              'barrens':('mag_3f_sabotage_sver_final',[0,2,1])}
        for short,(full,factions) in maps.items():
            for other in maps:
                profile=f'escalation-{other}'
                for label in [f'{mode}/{name}/{profile}' for mode in ('esc','escalation') for name in (short,full)]:
                    with self.subTest(label=label):
                        if other!=short:
                            with self.assertRaises(ValueError):census.parse_row(label)
                            continue
                        self.assertEqual(census.parse_row(label),dict(mode='esc',mode_enum=4,map=full,
                            profile_id=profile,canonical_label=f'esc/{full}/{profile}',factions=factions))
        full='mag_3fsabotage_valor_final';profile='escalation-silverback'
        for label in ('escalation/silverback','escalation/silverback/escalation-other',
                'escalation/silverback/mode4-attack1-defend0',f'escalation/{full}/{full}-Raven',
                f'escalation/voz/{profile}',f'escalation/Silverback/{profile}',
                'escalation/mag_3f_sabotage_valor_final/'+profile,
                'escalation/mag_3fsabotage_sver_final/escalation-barrens','sab/silverback/mode0-attack1-defend0',
                f'dom/{full}/{profile}',f'interdiction/silverback/{profile}'):
            with self.subTest(label=label),self.assertRaises(ValueError):census.parse_row(label)

    def test_escalation_snapshots_normalise_without_attacker_or_defender(self):
        with tempfile.TemporaryDirectory() as td:
            label='escalation/silverback/escalation-silverback'
            supply=synthetic_snapshot(1,label,{0:0xa0,1:0xa1,2:0xa2},type_=45)
            path=self.write(td,'pool-census-001.json',supply)
            expected={'mag_3fsabotage_valor_final':dict(map='mag_3fsabotage_valor_final',supply_placements=[])}
            doc=census.normalise([path],expected=expected)[label]
            self.assertIsNone(doc['row_error'])
            self.assertEqual(doc['row']['factions'],[1,0,2])
            self.assertFalse({k for k in doc['row'] if k.startswith(('attack','defend'))})
            self.assertEqual(len(doc['families']['45']['rows']),3)
            out=Path(td)/'out'
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(census.main([str(path),'--out',str(out)]),0)
            written=json.loads((out/'escalation_silverback_escalation-silverback.bindings.json').read_text())
            self.assertEqual(written['row'],doc['row'])

    def test_allocation_order_needs_a_contiguous_pool(self):
        with tempfile.TemporaryDirectory() as td:
            label='sab/mag_kennicott_final/mode0-attack2-defend0'
            a=self.write(td,'pool-census-001.json',synthetic_snapshot(1,label,{0:0xa0,1:0xa1,2:0xa2},type_=39))
            doc=census.normalise([a],families=(39,))[label]
            family=doc['families']['39']
            self.assertEqual(family['allocation']['order'],'ascending_slot')
            self.assertEqual([(r['allocation_ordinal'],r['token']) for r in family['rows']],
                [(0,'0x000000a0'),(1,'0x000000a1'),(2,'0x000000a2')])
            self.assertEqual(doc['row']['defend_faction_name'],'Valor')
            self.assertIn('ObjectCreationInfo',doc['token_semantics'])

    def test_supply_rows_report_the_nearest_placement(self):
        placements=[dict(token='0xaa',authored_order=0,center=[1.5,-2.25,100.02]),dict(token='0xbb',authored_order=1,center=[5,0,100])]
        self.assertEqual(census.nearest_placement(dict(position=[1.5,-2.25,100.0]),placements),
            dict(token='0xaa',authored_order=0,distance_m=0.02,next_distance_m=4.1608))
        self.assertIsNone(census.nearest_placement(dict(position=None),placements))
        self.assertIsNone(census.nearest_placement(None,placements))

    def test_untagged_ids_from_older_builds_are_replicated(self):
        with tempfile.TemporaryDirectory() as td:
            snap=synthetic_snapshot(1,'acq/mag_voz_final/mode1-attack0-defend2',{0:0xa0,1:0xa1},type_=1)
            for row in snap['families'][0]['rows']:
                row['object_id']=f"0x{1<<24|row['slot']:08x}";row['id_mismatch']=True
            snap['families'][0]['errors']=['object ID does not encode type and slot']
            doc=census.normalise([self.write(td,'pool-census-001.json',snap)],families=(1,))['acq/mag_voz_final/mode1-attack0-defend2']
            self.assertEqual([(r['packed_id'],r['source']) for r in doc['families']['1']['rows']],
                [('0x01000000','replicated'),('0x01000001','replicated')])
            self.assertEqual(doc['excluded'],[])
            bad=json.loads(json.dumps(snap));bad['families'][0]['rows'][0]['object_id']='0x01000007'
            _,_,fams=census.load_snapshot(self.write(td,'bad.json',bad))
            self.assertEqual(fams[1][1],'object ID does not encode type and slot')

    def test_raw_bodies_fill_fields_older_builds_did_not_decode(self):
        label='sab/mag_cosmodrome_final/mode0-attack0-defend2'
        with tempfile.TemporaryDirectory() as td:
            snap=synthetic_snapshot(1,label,{0:0xa0,1:0xa1},type_=39)
            body=bytearray(160);body[124]=1;body[125]=0;body[128:132]=(1).to_bytes(4,'big');body[132:136]=(5).to_bytes(4,'big')
            for row in snap['families'][0]['rows']:
                row['fields']=dict(enabled=0,spawn_type=5 if row['slot']==0 else 7)
                row['prefix_hex']=body.hex()
            doc=census.normalise([self.write(td,'pool-census-001.json',snap)],families=(39,))[label]
            first,second=doc['families']['39']['rows']
            self.assertEqual({k:first['decoded'][k] for k in ('active','team','spawn_type','fsp_enabled')},
                dict(active=1,team=1,spawn_type=5,fsp_enabled=0))
            self.assertNotIn('enabled',first['decoded'])
            self.assertIn('active',first['raw_fields'])
            self.assertNotIn('raw_mismatch',first)
            # The observer's decoded value wins; the differing raw value is flagged.
            self.assertEqual(second['decoded']['spawn_type'],7)
            self.assertEqual(second['raw_mismatch'],[dict(file='pool-census-001.json',field='spawn_type',decoded=7,raw=5)])

    def test_turret_parent_from_raw_bodies(self):
        label='acq/mag_voz_final/mode1-attack0-defend2'
        with tempfile.TemporaryDirectory() as td:
            snap=synthetic_snapshot(1,label,{0:0xa0},type_=14)
            snap['families'][0]['rows'][0]['object_id']='0x0e000000'
            snap['families'][0].update(stride=800,storage_ea='0x10000000')
            turret=synthetic_snapshot(1,label,{0:0x25ed4cb7,1:0x25ed4cb7},type_=21)['families'][0]
            turret.update(stride=928,storage_ea='0x20000000')
            for row in turret['rows']:
                body=bytearray(600);body[200:204]=(0x10000000).to_bytes(4,'big');body[540:544]=(0x10000000).to_bytes(4,'big')
                body[204:208]=(0x10000004).to_bytes(4,'big')  # not an element start
                body[208:212]=(0x20000000+928*row['slot']).to_bytes(4,'big')  # itself
                row['prefix_hex']=body.hex()
            snap['families'].append(turret)
            doc=census.normalise([self.write(td,'pool-census-001.json',snap)],families=(21,))[label]
            first=doc['families']['21']['rows'][0]
            self.assertEqual(first['decoded']['parent'],dict(offset=200,family=14,slot=0,packed_id='0x0e000000',
                token='0x000000a0',source='replicated'))
            self.assertIn('parent',first['raw_fields'])

    def test_partial_settled_snapshots_are_superseded(self):
        with tempfile.TemporaryDirectory() as td:
            run=Path(td)/'run';run.mkdir();other=Path(td)/'other';other.mkdir()
            label='acq/mag_voz_final/mode1-attack0-defend2'
            early=self.write(run,'pool-census-001.json',synthetic_snapshot(1,label,{0:0xa0}))
            late=self.write(run,'pool-census-002.json',synthetic_snapshot(2,label,{0:0xa0,1:0xa1,2:0xa2}))
            warm=self.write(run,'pool-census-003.json',synthetic_snapshot(3,label,{0:0xa0,1:0xa1,2:0xa2}))
            cold=self.write(other,'pool-census-001.json',synthetic_snapshot(1,label,{0:0xa0,1:0xa1,2:0xa2}))
            doc=census.normalise([early,late,warm,cold])[label]
            self.assertEqual(doc['superseded'],[dict(file='run/pool-census-001.json',sequence=1,trigger='settled',
                settle_allocated=1,superseded_by='run/pool-census-002.json')])
            self.assertIn('other/pool-census-001.json',[s['file'] for s in doc['snapshots']])
            self.assertTrue(doc['consistent'])
            self.assertEqual(doc['families']['13']['observations'],3)
            # A timed snapshot scheduled by the partial settle goes with it; the full settle's stays.
            def timed(seq,tokens,offset):
                snap=synthetic_snapshot(seq,label,tokens,trigger='timed');snap['offset_ms']=offset;return snap
            run2=Path(td)/'run2';run2.mkdir()
            paths=[self.write(run2,'pool-census-001.json',synthetic_snapshot(1,label,{0:0xa0})),
                   self.write(run2,'pool-census-002.json',timed(2,{0:0xa0},15000)),
                   self.write(run2,'pool-census-003.json',synthetic_snapshot(3,label,{0:0xa0,1:0xa1})),
                   self.write(run2,'pool-census-004.json',timed(4,{0:0xa0,1:0xa1},15000))]
            timed_docs=census.normalise(paths,trigger='timed')
            self.assertEqual([s['file'] for s in timed_docs[f'{label}@15000ms']['snapshots']],['pool-census-004.json'])
            self.assertEqual([(s['file'],s['trigger']) for s in timed_docs[f'{label}@15000ms']['superseded']],
                [('pool-census-002.json','timed')])
            self.assertEqual(census.parse_row(label)['canonical_label'],'acq/mag_voz_final/mode1-attack0-defend2')
            lines=census.summary([early,late])
            self.assertIn('SUPERSEDED by pool-census-002.json',lines[0])
            self.assertNotIn('SUPERSEDED',lines[1])

    def test_inconsistent_snapshots_are_rejected(self):
        good=synthetic_snapshot(1,'l',{1:0x11})
        cases={
            'packed ID':lambda s:s['families'][0]['rows'][0].update(object_id='0x0d800002'),
            'bitmap':lambda s:s['families'][0].update(bitmap_hex='00'*128),
            'image':lambda s:s['image'].update(elf_sha256='0'*64),
            'format':lambda s:s.update(format='other'),
            'allocated':lambda s:s['families'][0].update(allocated=2)}
        with tempfile.TemporaryDirectory() as td:
            for name,mutate in cases.items():
                snap=json.loads(json.dumps(good));mutate(snap)
                path=self.write(td,f'{name}.json',snap)
                with self.subTest(name=name),self.assertRaises(ValueError):census.load_snapshot(path)

    def test_summary_lists_rejections(self):
        with tempfile.TemporaryDirectory() as td:
            ok=self.write(td,'pool-census-001.json',synthetic_snapshot(1,'l',{0:1}))
            bad=self.write(td,'pool-census-002.json',dict(format='x'))
            lines=census.summary([ok,bad])
            self.assertIn('13:1',lines[0])
            self.assertTrue(lines[1].startswith('pool-census-002.json: REJECTED'))


if __name__=='__main__':
    unittest.main()
