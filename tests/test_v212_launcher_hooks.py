import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class LauncherHookTests(unittest.TestCase):
    def test_source_bound_local_profile_uses_real_setter_and_preserves_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            (tmp/'ppu_recomp.h').write_text('''#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]{}; };
extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
uint8_t vm_read8(uint64_t);
uint32_t vm_read32(uint64_t);
void vm_write8(uint64_t,uint8_t);
void vm_write32(uint64_t,uint32_t);
void ppu_register_function(uint64_t,void(*)(ppu_context*));
}
''')
            binary=tmp/'check'
            subprocess.run(['c++','-std=c++17','-I'+str(tmp),'-I'+str(ROOT/'src'),
                str(ROOT/'src/v212_launcher_hooks.cpp'),str(ROOT/'tests/v212_launcher_hooks_fixture.cpp'),'-o',str(binary)],check=True)
            for mode in ('disabled','valid','repeat','ticket-conflict','identity-conflict','locked','guard','out-of-bounds'):
                result=subprocess.run([str(binary),mode],capture_output=True,text=True)
                self.assertEqual(result.returncode,0 if mode in ('disabled','valid','repeat') else 89,(mode,result.stderr))
            # The server refuses the sign-in: after three refusals in a row the launch stops, with a
            # note for the supervisor to show and the ending in the session summary.
            owned=tmp/'owned';owned.mkdir()
            env={k:v for k,v in os.environ.items() if not k.startswith(('MAG_','PS3'))}
            env['MAG_PLAYER_OVERLAY_ROOT']=str(owned)
            result=subprocess.run([str(binary),'refused'],capture_output=True,text=True,env=env)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,'finish sign_in_refused after 5 events\n')
            note=(owned/'sign-in-notice.txt').read_text()
            self.assertIn("refused MAG's sign-in 3 times (error 0000000C)",note)
            self.assertIn('link your magtest.online account in MAG Settings (Account)',note)
            # A refusal the launcher retries after: the refill is told, so the next try has a new ticket.
            result=subprocess.run([str(binary),'refused-try'],capture_output=True,text=True,env=env)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((owned/'sign-in-refused').read_text(),'launcher sign-in refused\n\n2')
            (owned/'sign-in-refused').unlink()
            # A server that never answers, and one that drops the connection: the same error code, but
            # only the second may be about the account. So may mixed causes, and failures in which no
            # connection was tried.
            for mode,start,account in (('unreachable',"MAG couldn't reach the game server play.example.org (3 tries, error 00000004)",False),
                                       ('dropped',"MAG couldn't finish signing in to the game server play.example.org (3 tries, error 00000004)",True),
                                       ('mixed',"MAG couldn't finish signing in to the game server play.example.org (3 tries, error 0000000C once, 00000004 twice)",True),
                                       ('no-connection',"MAG couldn't finish signing in to the game server play.example.org (3 tries, error 00000001)",True)):
                result=subprocess.run([str(binary),mode],capture_output=True,text=True,env={**env,'MAG_SERVER_ADDRESS':'play.example.org'})
                self.assertEqual((result.returncode,result.stdout),(0,'finish sign_in_refused after 2 events\n'),result.stderr)
                note=(owned/'sign-in-notice.txt').read_text()
                self.assertTrue(note.startswith(start),note)
                self.assertEqual('link your magtest.online account' in note,account,note)
                self.assertNotIn('refused',note)
            # MAG_SIGN_IN_ATTEMPTS=0 keeps the game's own endless retry (a lab waiting for its server).
            (owned/'sign-in-notice.txt').unlink()
            result=subprocess.run([str(binary),'unbounded'],capture_output=True,text=True,env={**env,'MAG_SIGN_IN_ATTEMPTS':'0'})
            self.assertEqual((result.returncode,result.stdout),(0,'kept retrying after 13 events\n'),result.stderr)
            self.assertFalse((owned/'sign-in-notice.txt').exists())
