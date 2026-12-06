import json
from pathlib import Path
import tempfile
import unittest

from tools import psarc
from tools import v212_settings_author as author
from tools.v212_boot_probe import ARCHIVE, ENTITLEMENT_GRANT, MEMBER, validate_archive_settings
from tests.test_v212_news_bootstrap import fixture_archive

# Synthetic literal settings shaped like an isolated-server override, without the grant.
SETTINGS = (b'MAGClientNetConfig = {\n EnableNetwork = true,\n EnableServerOnClient = false,\n'
            b' UseTestClient = false,\n UseNPTicket = false,\n MAPSServerAddr = "10.23.0.2",\n'
            b' MAPSServerTCPPort = 10073,\n MAPSServerUDPPort = 10072,\n}\n'
            b'MAGCharacterData = {\n PlayerName = "v212probe",\n}\n')


class SettingsAuthorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        baseline = fixture_archive({MEMBER: b'-- synthetic retail member\n', '/unchanged.bin': b'keep this asset'})
        prepared, receipt = psarc.replace(baseline, MEMBER, SETTINGS)
        receipt.update(archive=ARCHIVE, destination=dict(ip='10.23.0.2', maps_tcp=10073, legacy_maps_udp_field=10072),
                       account_name='v212probe', use_np_ticket=False)
        self.archive = self.root/'prior.psarc'; self.archive.write_bytes(prepared)
        self.receipt = self.root/'prior.json'; self.receipt.write_text(json.dumps(receipt, indent=2)+'\n')

    def test_grant_is_chained_validated_and_leaves_other_members_unchanged(self):
        result = author.author(self.archive, self.receipt, self.root/'out')
        hdd = Path(result['hdd_root']); receipt_path = Path(result['settings_receipt'])
        self.assertEqual(Path(result['archive']), hdd/ARCHIVE)
        proof, receipt = validate_archive_settings(hdd, receipt_path)
        self.assertIs(proof['values']['CheckEntitlements'], False)
        self.assertIs(result['check_entitlements'], False)
        prior = json.loads(self.receipt.read_text())
        self.assertEqual(receipt['source_sha256'], prior['output_sha256'])
        self.assertEqual(receipt['before_member_sha256'], prior['after_member_sha256'])
        self.assertEqual(receipt['destination'], prior['destination'])
        self.assertEqual(receipt['entitlement_grant'], dict(setting='MAGClientNetConfig.CheckEntitlements', value=False,
                         prior_settings_receipt_sha256=psarc.digest(self.receipt.read_bytes())))
        entries, names, extract, *_ = psarc.parse((hdd/ARCHIVE).read_bytes())
        self.assertEqual(extract(names.index(MEMBER)+1), SETTINGS + ENTITLEMENT_GRANT.encode())
        self.assertEqual(extract(names.index('/unchanged.bin')+1), b'keep this asset')
        # The same prior inputs always author the same bytes.
        again = author.author(self.archive, self.receipt, self.root/'again')
        self.assertEqual(Path(again['archive']).read_bytes(), (hdd/ARCHIVE).read_bytes())
        self.assertEqual(Path(again['settings_receipt']).read_bytes(), receipt_path.read_bytes())

    def test_mismatched_inputs_and_reused_output_are_refused_without_output(self):
        receipt = json.loads(self.receipt.read_text())
        cases = {'archive': dict(receipt, output_sha256='0'*64), 'member': dict(receipt, after_member_sha256='0'*64),
                 'name': dict(receipt, archive='game/OTHER/tpps.psarc.sdat')}
        for name, changed in cases.items():
            path = self.root/(name+'.json'); path.write_text(json.dumps(changed, indent=2)+'\n')
            with self.subTest(name=name), self.assertRaises(ValueError):
                author.author(self.archive, path, self.root/('out-'+name))
            self.assertFalse((self.root/('out-'+name)).exists())
        (self.root/'used').mkdir()
        with self.assertRaises(ValueError):
            author.author(self.archive, self.receipt, self.root/'used')

    def test_command_line_reports_failure_without_traceback(self):
        self.assertEqual(author.main(['--prior-archive', str(self.archive), '--prior-receipt', str(self.receipt),
                                      '--output', str(self.root/'cli')]), 0)
        self.assertEqual(author.main(['--prior-archive', str(self.root/'missing'), '--prior-receipt', str(self.receipt),
                                      '--output', str(self.root/'cli-missing')]), 1)


if __name__ == '__main__':
    unittest.main()
