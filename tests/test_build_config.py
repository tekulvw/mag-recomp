"""Reject unsafe image combinations before configuring the SDK or compiling."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('cmake'), 'CMake is required')
class BuildConfigTests(unittest.TestCase):
    def test_unknown_image_is_rejected_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            result=subprocess.run(['cmake','-S',str(ROOT),'-B',tmp,
                '-DMAG_IMAGE=prototype','-DRECOMP_DIR=/unused/lift'],capture_output=True,text=True,timeout=30)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('MAG_IMAGE must be EBOOT or mage_g',result.stderr)


@unittest.skipUnless(shutil.which('c++'), 'C++ compiler is required')
class HookIsolationTests(unittest.TestCase):
    def test_engine_loads_firmware_without_launcher_hooks(self):
        self.check_hooks(False)

    def test_v1_engine_watch_tells_a_silent_server_from_a_refusal(self):
        self.check_sign_in_seam('', 'watch', """
    setenv("PS3RECOMP_NP_TICKET_REFILL","1",1);setenv("MAG_SERVER_ADDRESS","play.example.org",1);
    vm_write32(0x2637C0,0x7C832378);ps3_load_prx_modules();assert(callbacks.count(0x2637C0));
    auto screen=[](const char* name){
        ppu_context c{};c.gpr[4]=0x1000;c.gpr[5]=1;vm_write32(0x1000,4);vm_write32(0x1008,0x2000);
        for(unsigned i=0;i<=strlen(name);i++)vm_write8(0x2000+i,name[i]);
        callbacks.at(0x2637C0)(&c);
    };
    received=500;screen("UI_Splash");screen("UI_Error");
    std::string silent=marker();
    received=900;screen("UI_Error");
    assert(silent=="UI_Error\\nMAG couldn't reach the game server play.example.org. Check your internet connection, or the server may be down. "
                   "Then start MAG again.\\n1");
    assert(marker()=="UI_Error\\n\\n0");
""")

    def test_v1_launcher_reports_a_refused_try_before_the_next_one(self):
        self.check_sign_in_seam('-DMAG_LAUNCHER_HOOKS', 'launcher', """
    setenv("PS3_NET_ONLINE","1",1);ps3_load_prx_modules();assert(callbacks.count(0x10EC8));
    auto event=[](unsigned event,unsigned error){ppu_context c{};c.gpr[3]=0x1000;c.gpr[4]=event;c.gpr[5]=error;callbacks.at(0x10EC8)(&c);};
    event(1,12);assert(marker().empty());                       // no refill: nobody would read it
    setenv("PS3RECOMP_NP_TICKET_REFILL","1",1);
    event(2,0);event(1,4);assert(marker().empty());             // accepted; a lost connection
    event(1,12);assert(marker()=="launcher sign-in refused\\n\\n2");
""")

    def check_sign_in_seam(self, flag, name, body):
        """The real stubs.cpp over synthetic memory: one hook called as the game would."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            header = """#include <cstdint>
#include <atomic>
struct ppu_context { uint64_t gpr[32]; double fpr[32]; uint64_t lr; };
extern uint8_t memory[0x400000];
inline uint8_t vm_read8(uint32_t a) { return memory[a]; }
inline void vm_write8(uint32_t a,uint8_t v) { memory[a]=v; }
inline uint32_t vm_read32(uint32_t a) { return uint32_t(memory[a])<<24|memory[a+1]<<16|memory[a+2]<<8|memory[a+3]; }
inline void vm_write32(uint32_t a,uint32_t v) { for(int i=0;i<4;i++)memory[a+i]=uint8_t(v>>(24-8*i)); }
inline uint16_t vm_read16(uint32_t a) { return uint16_t(vm_read32(a)>>16); }
inline uint64_t vm_read64(uint32_t a) { return uint64_t(vm_read32(a))<<32|vm_read32(a+4); }
"""
            if flag:
                for func in ('00014AD0','00087108','002D6530','00010EC8','000D1E48'):
                    header += 'inline void func_'+func+'(ppu_context*) {}\n'
            (tmp/'ppu_recomp.h').write_text(header)
            hle=['func_003D5E5C','func_003C65E0','func_0027268C','func_003CE224','func_003BFD90','func_00E4C960','func_002633E4',
                 'func_00263458','func_0026374C','func_002637C0','func_00263AD0','mag_sre_func_210127CC','mag_sre_func_210171B8',
                 'mag_sre_func_210174F8','mag_sre_func_210178D8']
            (tmp/'check.cpp').write_text("""#include "ppu_recomp.h"
#undef NDEBUG
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
uint8_t memory[0x400000];
extern "C" { uint8_t* vm_base=memory; uint32_t ppu_vm_size=sizeof memory; }
static std::map<uint64_t,void(*)(ppu_context*)> callbacks;
static unsigned long long received=0;
extern "C" void ppu_register_function(uint64_t a,void(*f)(ppu_context*)) { callbacks[a]=f; }
extern "C" int mag_session_network_tcp(unsigned long long* c,unsigned long long* r) { *c=1;*r=received;return 1; }
extern "C" void mag_session_monitor_finish(const char*) {}
extern "C" void mag_load_queue_firmware() {}
extern "C" void mag_register_handoff() {}
extern "C" void sail_graphics_picture_capture_begin(){std::abort();}
extern "C" uint64_t sail_graphics_picture_capture_end(){std::abort();}
extern "C" int rsx_picture_bind_descriptor(uint32_t,uint64_t){std::abort();}
extern "C" int rsx_picture_capture_command(uint32_t,uint32_t,uint32_t,uint32_t){std::abort();}
extern "C" const uint8_t* rsx_picture_data(uint64_t,uint32_t,uint32_t,uint32_t){std::abort();}
extern "C" void rsx_picture_release(uint64_t){std::abort();}
"""+''.join('void '+f+'(ppu_context*) {}\n' for f in hle)+"""extern "C" void ps3_load_prx_modules();
static std::string marker() {
    std::ifstream in(std::string(getenv("SCRATCH"))+"/sign-in-refused");std::ostringstream text;text<<in.rdbuf();return text.str();
}
int main() {
"""+body+"}\n")
            flags=['-DMAG_QUEUE_FIRMWARE']+([flag] if flag else [])
            built=subprocess.run(['c++','-std=c++17',*flags,'-I'+str(tmp),str(ROOT/'src/stubs.cpp'),str(tmp/'check.cpp'),'-o',str(tmp/name)],
                                 capture_output=True,text=True,timeout=60)
            self.assertEqual(built.returncode,0,built.stderr)
            ran=subprocess.run([str(tmp/name)],capture_output=True,text=True,timeout=30,
                               env={'PATH':'/usr/bin:/bin','SCRATCH':str(tmp),'PS3RECOMP_NP_TICKET_FILE':str(tmp/'ticket')})
            self.assertEqual(ran.returncode,0,ran.stderr)

    def test_launcher_retains_network_hooks(self):
        self.check_hooks(True)

    def check_hooks(self, launcher):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            header = """#include <atomic>
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; double fpr[32]; uint64_t lr; };
inline uint16_t vm_read16(uint32_t) { return 0; }
inline uint32_t vm_read32(uint32_t) { return 0; }
inline uint64_t vm_read64(uint32_t) { return 0; }
inline uint8_t vm_read8(uint32_t) { return 0; }
inline void vm_write8(uint32_t,uint8_t) {}
inline void vm_write32(uint32_t,uint32_t) {}
"""
            if launcher:
                for name in ('00014AD0','00087108','002D6530','00010EC8','000D1E48'):
                    header += 'inline void func_'+name+'(ppu_context*) {}\n'
            (tmp/'ppu_recomp.h').write_text(header)
            (tmp/'check.cpp').write_text("""#include "ppu_recomp.h"
#include <cstdlib>
#include <cstring>
#include <set>
static std::set<uint64_t> registered;
static bool loaded;
extern "C" { uint8_t* vm_base=nullptr; uint32_t ppu_vm_size=0; }
extern "C" void sail_graphics_picture_capture_begin(){std::abort();}
extern "C" uint64_t sail_graphics_picture_capture_end(){std::abort();}
extern "C" int rsx_picture_bind_descriptor(uint32_t,uint64_t){std::abort();}
extern "C" int rsx_picture_capture_command(uint32_t,uint32_t,uint32_t,uint32_t){std::abort();}
extern "C" const uint8_t* rsx_picture_data(uint64_t,uint32_t,uint32_t,uint32_t){std::abort();}
extern "C" void rsx_picture_release(uint64_t){std::abort();}
extern "C" void mag_load_queue_firmware() { loaded=true; }
extern "C" void ppu_register_function(uint64_t a,void(*)(ppu_context*)) { registered.insert(a); }
void func_003D5E5C(ppu_context*) {}
void func_003C65E0(ppu_context*) {}
void func_0027268C(ppu_context*) {}
void func_003CE224(ppu_context*) {}
void func_003BFD90(ppu_context*) {}
void func_00E4C960(ppu_context*) {std::abort();}
void func_002633E4(ppu_context*) {std::abort();}
void func_00263458(ppu_context*) {std::abort();}
void func_0026374C(ppu_context*) {std::abort();}
void func_002637C0(ppu_context*) {std::abort();}
void func_00263AD0(ppu_context*) {std::abort();}
void mag_sre_func_210127CC(ppu_context*) {}
void mag_sre_func_210171B8(ppu_context*) {}
void mag_sre_func_210174F8(ppu_context*) {}
void mag_sre_func_210178D8(ppu_context*) {}
extern "C" void mag_register_handoff() {}
extern "C" void mag_session_monitor_finish(const char*) {}
extern "C" int mag_session_network_tcp(unsigned long long*,unsigned long long*) { return 0; }
extern "C" void ps3_load_prx_modules();
int main(int argc, char** argv) {
    // "online": a server sign-in in the ticket profile, which installs only the sign-in result watch.
    const bool online = argc > 1 && !strcmp(argv[1], "online");
    if (argc > 1 && !online) setenv("PS3RECOMP_NP_TICKET_FILE","/ticket.bin",1); // conflicts with the no-ticket hook
    setenv("MAG_TRACE_MOVIE","1",1); // Invalid/unloaded engine pins must prevent registration.
    setenv("MAG_TRACE_STARTUP_UI","1",1);
    setenv("MAG_TRACE_FRONTEND","1",1);
    setenv("MAG_TRACE_VRAM_TRANSFER","1",1);
    if (online) setenv("PS3_NET_ONLINE","1",1);
    else { setenv("MAG_TRACE_NETWORK","1",1); setenv("MAG_LOCAL_NO_TICKET","1",1); }
    ps3_load_prx_modules();
    std::set<uint64_t> expected={0x210174F8,0x210178D8,0x210127CC,0x210171B8};
#ifdef MAG_LAUNCHER_HOOKS
    if (online) expected.insert(0x10EC8);
    else expected.insert({0x14AD0,0x2D6530,0x10EC8,0xD1E48});
#endif
    return loaded && registered==expected ? 0 : 1;
}
""")
            flags=['-DMAG_QUEUE_FIRMWARE']
            if launcher: flags+=['-DMAG_LAUNCHER_HOOKS']
            result=subprocess.run(['c++','-std=c++17',*flags,'-I'+str(tmp),
                str(ROOT/'src/stubs.cpp'),str(tmp/'check.cpp'),'-o',str(tmp/'check')],
                capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            subprocess.run([str(tmp/'check')],check=True,timeout=5)
            subprocess.run([str(tmp/'check'),'online'],check=True,timeout=5)
            # The launcher refuses a ticket file together with the no-ticket hook; the engine has neither.
            conflict=subprocess.run([str(tmp/'check'),'conflict'],capture_output=True,text=True,timeout=5)
            self.assertEqual(conflict.returncode,89 if launcher else 0,conflict.stderr)
