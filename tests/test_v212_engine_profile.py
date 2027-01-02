import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import v212_engine_profile as engine
from tests.test_v212_launcher_profile import elf_image


class EngineProfileTests(unittest.TestCase):
    def test_metadata_is_independent_engine_identity_and_indirect_settings_entry(self):
        profile = engine.load_profile()
        self.assertEqual(profile['image_name'], 'mage_g')
        self.assertEqual(profile['symbols']['settings_reader'], 0x449f88)
        self.assertEqual(profile['symbols']['account_setter'], 0x109fa8)
        self.assertEqual(profile['layout']['config_root'], 0x163c178)
        self.assertEqual(profile['dispatch']['settings_opd'], 0x15b9fa8)
        self.assertEqual(profile['dispatch']['direct_branch_references'], 0)
        self.assertFalse(profile['policy']['rewrite_effective_ticket'])
        self.assertFalse(profile['runtime_accepted'])
        self.assertEqual(profile['symbols']['final_connect'], 0x156cb4)
        self.assertEqual(profile['dispatch']['connect']['opd'], 0x15a1e68)
        self.assertEqual(profile['dispatch']['connect']['vtable_reference'], 0x153ea48)
        self.assertEqual(profile['dispatch']['ticket']['opd'],0x15a1ce8)
        self.assertEqual(profile['dispatch']['ticket']['vtable_references'],[0x153e998,0x153ea38,0x153ebb8])
        self.assertEqual(profile['diagnostics']['per_entry_call_limit'],64)
        self.assertFalse(profile['diagnostics']['account_text'])
        self.assertEqual(profile['authored_lua']['table'], 'MAGCharacterData')
        self.assertEqual(profile['authored_lua']['field'], 'PlayerName')

    def test_exact_image_and_span_tamper_are_rejected(self):
        data = elf_image(b'fixture!'+struct.pack('>II',0x10000,0))
        profile = engine.load_profile()
        profile['elf_sha256'] = hashlib.sha256(data).hexdigest()
        profile['dispatch']['state_ticks']=[]
        profile['dispatch']['ticket'].update(code=0x10000,toc=0,opd=0x10008,code_start=0x10000,code_end=0x10004,vtable_references=[])
        profile['dispatch']['connect']['code_start'] = 0x10000
        profile['dispatch']['connect']['code_end'] = 0x10004
        profile['dispatch']['stats_service']=[]
        profile['guard_spans'] = [dict(name='fixture', address=0x10000, length=7,
            sha256=hashlib.sha256(b'fixture').hexdigest())]
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp)/'engine.elf'
            image.write_bytes(data)
            with patch.object(engine, 'load_profile', return_value=profile):
                self.assertEqual(engine.verify_engine(image)['guard_spans_verified'], 1)
                image.write_bytes(elf_image(b'changed identity'))
                with self.assertRaisesRegex(ValueError, 'identity'):
                    engine.verify_engine(image)
                profile['elf_sha256'] = hashlib.sha256(image.read_bytes()).hexdigest()
                with self.assertRaisesRegex(ValueError, 'guard'):
                    engine.verify_engine(image)

    def test_connect_branch_census_rejects_direct_bypass(self):
        target=0x10010
        for instruction in [0x48000010,0x48000011,0x48010012,0x41820010]:
            data=elf_image(struct.pack('>I',instruction))
            self.assertEqual(engine.direct_branch_references(data,0x10000,0x10004,target),[0x10000])
        data=elf_image(struct.pack('>I',0x60000000))
        self.assertEqual(engine.direct_branch_references(data,0x10000,0x10004,target),[])

    def test_ticket_direct_branch_bypass_is_rejected_independently(self):
        data=elf_image(struct.pack('>I',0x48000010)+bytes(4)+struct.pack('>II',0x10010,0))
        profile=engine.load_profile()
        profile['elf_sha256']=hashlib.sha256(data).hexdigest()
        profile['dispatch']['state_ticks']=[]
        profile['dispatch']['stats_service']=[]
        profile['guard_spans']=[]
        profile['dispatch']['connect'].update(code=0x10014,code_start=0x10000,code_end=0x10004)
        profile['dispatch']['ticket'].update(code=0x10010,opd=0x10008,toc=0,
            code_start=0x10000,code_end=0x10004,vtable_references=[])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fixture.elf';path.write_bytes(data)
            with patch.object(engine,'load_profile',return_value=profile):
                with self.assertRaisesRegex(ValueError,'Ticket getter.*direct branch'):
                    engine.verify_engine(path)

    def test_state_tick_descriptor_and_vtable_tamper_are_rejected(self):
        payload=struct.pack('>IIIII',0x60000000,0,0x10000,0,0x10008)
        profile=engine.load_profile()
        profile['dispatch']['stats_service']=[]
        profile['guard_spans']=[]
        profile['dispatch']['connect'].update(code=0x10040,code_start=0x10000,code_end=0x10004)
        profile['dispatch']['ticket'].update(code=0x10000,toc=0,opd=0x10008,
            code_start=0x10000,code_end=0x10004,vtable_references=[])
        entry=dict(name='fixture',code=0x10000,toc=0,
            opd=0x10008,vtable_reference=0x10010,code_start=0x10000,code_end=0x10004,
            direct_branch_references=0)
        for section,census in (('state_ticks','state_tick_direct_branch_references'),
                               ('stats_service','stats_service_direct_branch_references')):
            profile['dispatch'].update(state_ticks=[],stats_service=[])
            profile['dispatch'][section]=[entry]
            with self.subTest(section=section): self.check_tamper(profile,payload,entry,census)

    def check_tamper(self,profile,payload,entry,census):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fixture.elf'
            for tamper in ('none','descriptor','vtable'):
                data=elf_image(payload)
                entry['toc']=1 if tamper=='descriptor' else 0
                if tamper=='vtable': data=elf_image(payload[:-4]+struct.pack('>I',0x10004))
                path.write_bytes(data);profile['elf_sha256']=hashlib.sha256(data).hexdigest()
                with patch.object(engine,'load_profile',return_value=profile):
                    if tamper=='none':
                        self.assertEqual(engine.verify_engine(path)[census],{'fixture':0})
                    else:
                        with self.assertRaisesRegex(ValueError,'State tick.*identity'):
                            engine.verify_engine(path)
