"""Synthetic, headless ring latency comparison. Set MAG_TEST_SDK to either runtime pin."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from test_native_edgegeom import build_shim, runtime_checkout


def trials(linux):
    for policy in ('legacy', 'spin', 'short', 'watch', 'poll', 'fallback'):
        # Keep the schedule fixed within each slack comparison.
        yield policy, '50000' if linux else 'native'
        if linux and policy in ('legacy', 'short', 'watch'):
            yield policy, '1'


def main():
    sdk = runtime_checkout()
    if not sdk:
        raise SystemExit('set MAG_TEST_SDK to a pinned runtime checkout')
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / ('bench.exe' if sys.platform == 'win32' else 'bench')
        build_shim(binary, sdk, ('MAG_RETAIL_V212=1', 'MAG_EDGEGEOM_BENCH=1'))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('MAG_NATIVE_EDGEGEOM') and k != 'SPU_LOCKSTEP'}
        env.update(MAG_NATIVE_EDGEGEOM='1', MAG_NATIVE_EDGEGEOM_STATS='1')
        env.setdefault('PS3RECOMP_COH_VERSIONS', '1')
        linux = sys.platform.startswith('linux')
        for slack in (('50000', '1') if linux else ('native',)):
            subprocess.run([binary, 'bench', 'timers', 'legacy', slack], env=env, check=True, timeout=120)
        for mode in ('chain', 'independent'):
            for policy, slack in trials(linux):
                options = {'MAG_NATIVE_EDGEGEOM_RING_POLICY': 'legacy' if policy in ('spin', 'short') else policy}
                if policy == 'fallback':
                    options = {'MAG_NATIVE_EDGEGEOM_RING_WAIT': '0', 'MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT': '0'}
                run = subprocess.run([binary, 'bench', mode, policy, slack], env=dict(env, **options),
                                     text=True, stdout=subprocess.PIPE, check=True, timeout=90)
                print(policy, f'worker_slack_ns={slack}', run.stdout.strip(), flush=True)


if __name__ == '__main__':
    main()
