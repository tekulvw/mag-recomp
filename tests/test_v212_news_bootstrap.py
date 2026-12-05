import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from tools import psarc
from tools import v212_news_bootstrap as news
from tools.v212_boot_probe import ARCHIVE, MEMBER, validate_archive_settings


def fixture_archive(members):
    raw = [('\n'.join(members)+'\n').encode(), *members.values()]
    rows, blocks, index = [], [], 0
    count = sum((len(p)+65535)//65536 for p in raw)
    toc = 32+30*len(raw)+2*count; offset = toc
    for data in raw:
        encoded = [min((data[p:p+65536], zlib.compress(data[p:p+65536], 9)), key=len)
                   for p in range(0, len(data), 65536)]
        rows.append(bytes(16)+index.to_bytes(4, 'big')+len(data).to_bytes(5, 'big')+offset.to_bytes(5, 'big'))
        index += len(encoded); offset += sum(map(len, encoded)); blocks.extend(encoded)
    return (struct.pack('>4sI4sIIIII', b'PSAR', 0x10003, b'zlib', toc, 30, len(raw), 65536, 2)
            + b''.join(rows)+b''.join((len(p)%65536).to_bytes(2, 'big') for p in blocks)+b''.join(blocks))


class NewsBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.hdd = self.root/'original'
        self.path = self.hdd/ARCHIVE; self.path.parent.mkdir(parents=True)
        self.url = 'http://127.0.0.1/'+'n'*17
        self.assertEqual(len(self.url), 34)
        old_url = b'http://127.0.0.1/'+b'o'*17
        compiled = bytearray(b'X'*70000); record, slot, end = 256, 352, 640
        struct.pack_into('>I', compiled, record, 0x600df00d)
        struct.pack_into('>II', compiled, record+28, 0xd67acf1b, 0xddb33dd6)
        struct.pack_into('>II', compiled, slot-8, 43, 35)
        compiled[slot:slot+34] = old_url; compiled[slot+34] = 0
        struct.pack_into('>I', compiled, end, 0x600df00d)
        loose = b'NewsProperties = {\n  NewsURL = "'+old_url+b'",\n  Other = "preserve",\n}\n'
        settings = (b'MAGClientNetConfig = {\n EnableNetwork = true,\n EnableServerOnClient = false,\n'
                    b' UseTestClient = false,\n UseNPTicket = false,\n MAPSServerAddr = "10.23.0.2",\n'
                    b' MAPSServerTCPPort = 10073,\n MAPSServerUDPPort = 10072,\n CheckEntitlements = false,\n}\n'
                    b'MAGCharacterData = {\n PlayerName = "v212probe",\n}\n')
        baseline = fixture_archive({news.COMPILED:bytes(compiled), news.LOOSE:loose,
                                    MEMBER:settings, '/unchanged.bin':b'keep this asset'})
        prepared, receipt = psarc.replace(baseline, MEMBER, settings)
        receipt.update(archive=ARCHIVE, destination=dict(ip='10.23.0.2', maps_tcp=10073,
                       legacy_maps_udp_field=10072), account_name='v212probe', use_np_ticket=False)
        self.path.write_bytes(prepared)
        self.receipt = self.root/'old-settings.json'; self.receipt.write_text(json.dumps(receipt, indent=2)+'\n')
        entries,names,extract,*_ = psarc.parse(prepared)
        self.profile = dict(source_sha256=psarc.digest(prepared), settings_receipt_sha256=psarc.digest(self.receipt.read_bytes()),
            settings_member_sha256=psarc.digest(settings), members=len(entries), compiled_sha256=psarc.digest(compiled),
            loose_sha256=psarc.digest(loose), compiled_bytes=len(compiled), loose_bytes=len(loose),
            compiled_shape=list(entries[names.index(news.COMPILED)+1]), record_offset=record,
            record_end=end, url_offset=slot)

    def prepare(self):
        return news.prepare(self.hdd, self.receipt, self.url, self.root/'output', _profile=self.profile)

    def test_same_settings_reapplication_and_independent_chain_validation(self):
        original = self.path.read_bytes(); prior = self.receipt.read_bytes()
        result = self.prepare(); hdd = Path(result['hdd_root']); receipt = Path(result['settings_receipt'])
        final = (hdd/ARCHIVE).read_bytes(); chain_path = Path(result['news_receipt'])
        proof, flat = validate_archive_settings(hdd, receipt)
        chain = json.loads(chain_path.read_text())
        self.assertEqual(flat['before_member_sha256'], flat['after_member_sha256'])
        self.assertEqual(flat['source_sha256'], chain['intermediate_sha256'])
        self.assertEqual(flat['output_sha256'], psarc.digest(final))
        self.assertEqual(flat['destination'], json.loads(prior)['destination'])
        self.assertEqual(flat['unrelated_members_unchanged'], self.profile['members']-1)
        self.assertEqual(chain['decoded_members_changed'], 2)
        self.assertEqual(chain['source_archive_sha256'], psarc.digest(original))
        checked = news.validate_prepared_news(hdd, receipt, chain_path, _profile=self.profile)
        self.assertEqual(checked['http_route'], dict(method='GET', scheme='http', host='127.0.0.1', port=80,
                                                   path='/'+'n'*17+'/index.xml'))
        old_entries,names,old_extract,*_=psarc.parse(original)
        final_extract=psarc.parse(final)[2]
        for i,name in enumerate(['<names>']+names):
            if name not in (news.COMPILED, news.LOOSE): self.assertEqual(old_extract(i),final_extract(i))
        self.assertEqual(self.path.read_bytes(), original); self.assertEqual(self.receipt.read_bytes(),prior)

    def test_rejects_existing_output_and_source_or_receipt_tampering(self):
        for mutate in ('source','receipt'):
            with self.subTest(mutate=mutate):
                path = self.path if mutate=='source' else self.receipt; old=path.read_bytes();path.write_bytes(old+b' ')
                with self.assertRaises(ValueError): self.prepare()
                self.assertFalse((self.root/'output').exists());path.write_bytes(old)
        (self.root/'output').mkdir();marker=self.root/'output/mine';marker.write_text('keep')
        with self.assertRaises(ValueError):self.prepare()
        self.assertEqual(marker.read_text(),'keep')

    def test_typed_slot_and_loose_carrier_guards_reject_unknown_structure(self):
        source=self.path.read_bytes(); entries,names,extract,*_=psarc.parse(source)
        bad=bytearray(extract(names.index(news.COMPILED)+1)); bad[self.profile['record_offset']+32]^=1
        mutated,_=psarc.replace_same_size_blocks(source,news.COMPILED,bytes(bad))
        self.path.write_bytes(mutated);self.profile['source_sha256']=psarc.digest(mutated)
        self.profile['compiled_sha256']=psarc.digest(bad)
        changed_entries,changed_names,*_=psarc.parse(mutated)
        self.profile['compiled_shape']=list(changed_entries[changed_names.index(news.COMPILED)+1])
        row=json.loads(self.receipt.read_text());row['output_sha256']=psarc.digest(mutated)
        self.receipt.write_text(json.dumps(row));self.profile['settings_receipt_sha256']=psarc.digest(self.receipt.read_bytes())
        with self.assertRaisesRegex(ValueError,'typed|record'):self.prepare()

    def test_final_chain_rejects_member_and_receipt_tampering(self):
        result=self.prepare();hdd=Path(result['hdd_root']);settings=Path(result['settings_receipt']);chain=Path(result['news_receipt'])
        original=chain.read_bytes();row=json.loads(original);row['news_url']=row['news_url'][:-1]+'x';chain.write_text(json.dumps(row))
        with self.assertRaises(ValueError):news.validate_prepared_news(hdd,settings,chain,_profile=self.profile)
        chain.write_bytes(original);settings.write_text(settings.read_text()+' ')
        with self.assertRaises(ValueError):news.validate_prepared_news(hdd,settings,chain,_profile=self.profile)

    def test_flat_settings_source_must_be_the_actual_last_chain_source(self):
        result=self.prepare();hdd=Path(result['hdd_root']);settings=Path(result['settings_receipt']);chain=Path(result['news_receipt'])
        flat=json.loads(settings.read_text());metadata=json.loads(chain.read_text())
        flat['source_sha256']='a'*64;metadata['intermediate_sha256']='a'*64
        settings.write_text(json.dumps(flat));metadata['settings_receipt_sha256']=psarc.digest(settings.read_bytes())
        chain.write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):news.validate_prepared_news(hdd,settings,chain,_profile=self.profile)

    def test_each_news_step_member_claim_must_match_decoded_before_and_after(self):
        result=self.prepare();hdd=Path(result['hdd_root']);settings=Path(result['settings_receipt']);chain=Path(result['news_receipt'])
        original=chain.read_bytes()
        for field, wrong in [('before_member_sha256','a'*64),('after_member_sha256','a'*64),
                             ('members_verified',999),('unrelated_members_unchanged',999)]:
            metadata=json.loads(original);metadata['steps'][0][field]=wrong;chain.write_text(json.dumps(metadata))
            with self.subTest(field=field),self.assertRaises(ValueError):
                news.validate_prepared_news(hdd,settings,chain,_profile=self.profile)

    def test_mutated_unrelated_member_cannot_be_reauthorized_by_receipt_hashes(self):
        result=self.prepare();hdd=Path(result['hdd_root']);settings=Path(result['settings_receipt']);chain=Path(result['news_receipt'])
        archive=hdd/ARCHIVE;data=bytearray(archive.read_bytes());entries,names,*_=psarc.parse(data)
        data[entries[names.index('/unchanged.bin')+1][2]]^=1;archive.write_bytes(data)
        flat=json.loads(settings.read_text());flat['output_sha256']=psarc.digest(data);settings.write_text(json.dumps(flat))
        metadata=json.loads(chain.read_text());metadata['final_sha256']=psarc.digest(data)
        metadata['steps'][-1]['output_sha256']=psarc.digest(data)
        metadata['settings_receipt_sha256']=psarc.digest(settings.read_bytes());chain.write_text(json.dumps(metadata))
        with self.assertRaises(ValueError):news.validate_prepared_news(hdd,settings,chain,_profile=self.profile)

    def test_private_canonical_url_length_and_route_guards(self):
        self.assertEqual(news.news_route(self.url)['port'],80)
        def padded(prefix):return prefix+'n'*(34-len(prefix))
        for host in ('10.23.0.2','172.16.0.2','192.168.0.2'):
            self.assertEqual(news.news_route(padded('http://'+host+'/'))['host'],host)
        bad_same_length = [padded('https://127.0.0.1/'),padded('http://8.8.8.8/'),
            padded('http://169.254.1.2/'),padded('http://224.0.0.1/'),padded('http://0.0.0.0/'),
            padded('http://127.00.0.1/'),padded('http://user@127.0.0.1/'),
            padded('http://127.0.0.1:80/'),self.url[:-4]+'?q=1',self.url[:-2]+'#x',
            self.url[:-3]+'/..',self.url[:-1]+'/',self.url[:-3]+'%2f']
        for value in bad_same_length:
            self.assertEqual(len(value),34)
            with self.subTest(value=value),self.assertRaises(ValueError):news.news_route(value)
        for value in (self.url+'x',self.url[:-1]):
            with self.subTest(value=value),self.assertRaises(ValueError):news.news_route(value)


if __name__=='__main__':unittest.main()
