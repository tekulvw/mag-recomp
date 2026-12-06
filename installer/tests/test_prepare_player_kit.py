"""The emitted installer manifest selects the intended kit for each player platform."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('prepare_player_kit_entry',
    Path(__file__).resolve().parents[1] / 'scripts/prepare_player_kit.py')
ENTRY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ENTRY)


class PreparedPlayerKitTargetTests(unittest.TestCase):
    def test_platform_defaults_and_explicit_legacy_override_reach_kit_and_manifest(self):
        for host, override, expected in (
            ('windows-x86_64', None, 'retail-v2.12'),
            ('macos-arm64', None, 'retail-v2.12'),
            ('linux-x86_64', None, 'retail-v2.12'),
            ('windows-x86_64', 'retail-v1.0', 'retail-v1.0'),
            ('macos-arm64', 'retail-v1.0', 'retail-v1.0'),
            ('linux-x86_64', 'retail-v1.0', 'retail-v1.0'),
            ('linux-x86_64', 'retail-v2.12', 'retail-v2.12'),
        ):
            with self.subTest(host=host, override=override), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'release').mkdir()
                descriptor = {'sha256': '1' * 64, 'size': 20, 'format': 'tar.gz',
                              'max_expanded_size': 40, 'max_entries': 2}
                # Real kit construction/identity coverage lives in test_native_kit;
                # this entry-point test verifies the selected target reaches both products.
                with patch.object(ENTRY, 'pinned_sdks', return_value={}) as pins, \
                     patch.object(ENTRY, 'prepare', return_value=descriptor) as prepare, \
                     patch.object(ENTRY, 'reviewed_identities', return_value={}), \
                     redirect_stdout(io.StringIO()):
                    args = ['--root', str(root), '--source', str(root), '--host', host]
                    if override:
                        args += ['--target', override]
                    self.assertEqual(ENTRY.main(args), 0)
                    self.assertEqual(pins.call_args.args[1], expected)
                    self.assertEqual(prepare.call_args.kwargs['retail_target'], expected)
                    manifest = json.loads((root / 'release/player-build.json').read_text())
                    self.assertEqual(manifest.get('retail_target', 'retail-v1.0'), expected)
