#include "ppu_recomp.h"
#include "v212_launcher_hooks.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>
static std::vector<uint8_t> memory(0x500000);
uint8_t* vm_base=memory.data();
uint32_t ppu_vm_size=0x500000;
static std::map<uint32_t,void(*)(ppu_context*)> callbacks;
uint8_t vm_read8(uint64_t a){return memory.at(a);}
uint32_t vm_read32(uint64_t a){return uint32_t(vm_read8(a))<<24|uint32_t(vm_read8(a+1))<<16|uint32_t(vm_read8(a+2))<<8|vm_read8(a+3);}
void vm_write8(uint64_t a,uint8_t b){memory.at(a)=b;}
void vm_write32(uint64_t a,uint32_t b){for(int i=0;i<4;++i)vm_write8(a+i,b>>(24-i*8));}
void ppu_register_function(uint64_t a,void(*f)(ppu_context*)){callbacks[a]=f;}
static unsigned setter_calls=0;
void func_000153D0(ppu_context*){}
static unsigned event_calls=0;
void func_00011088(ppu_context*){++event_calls;}
// The session monitor's ending, as the launcher hook leaves it before it stops the launch.
extern "C" void mag_session_monitor_finish(const char* ending){std::printf("finish %s after %u events\n",ending,event_calls);}
// The socket counters: each sign-in tries one connection; `answer` is what the server sends back.
static unsigned long long tcp_connects=0,tcp_received=0;
extern "C" int mag_session_network_tcp(unsigned long long* connects,unsigned long long* received){*connects=tcp_connects;*received=tcp_received;return 1;}
void func_0026FE00(ppu_context* c){c->gpr[3]=vm_read8(uint32_t(c->gpr[3])+0x2289);}
void func_000594C8(ppu_context* c){
    ++setter_calls;
    auto dest=uint32_t(c->gpr[3])+0x4c,source=uint32_t(c->gpr[4]);
    auto len=vm_read32(source+0x18);
    for(unsigned i=0;i<=len;++i)vm_write8(dest+8+i,vm_read8(source+8+i));
    vm_write32(dest+0x18,len);
}
int main(int argc,char**argv){
    assert(argc==2);const char* mode=argv[1];
    unsetenv("MAG_LOCAL_NO_TICKET");unsetenv("MAG_LOCAL_ACCOUNT_NAME");unsetenv("MAG_TRACE_NETWORK");unsetenv("PS3RECOMP_NP_TICKET_FILE");
    unsetenv("PS3_NET_ONLINE");unsetenv("PS3RECOMP_NP_TICKET_REFILL");
    if(!std::strcmp(mode,"disabled")){mag_v212_launcher_register();assert(callbacks.empty());return 0;}
    if(!std::strcmp(mode,"refused")||!std::strcmp(mode,"unbounded")||!std::strcmp(mode,"unreachable")||!std::strcmp(mode,"dropped")||!std::strcmp(mode,"mixed")||!std::strcmp(mode,"no-connection")||!std::strcmp(mode,"refused-try")){
        // A server sign-in (here the online switch alone) installs only the sign-in result watch.
        // Refusals are event 1 with an error; event 2 is an accepted sign-in.
        setenv("PS3_NET_ONLINE","1",1);
        mag_v212_launcher_register();assert(callbacks.size()==1&&callbacks.count(0x11088));
        ppu_context c;c.gpr[3]=0x9000;
        auto sign_in=[&](unsigned event,unsigned error,unsigned answer=300){++tcp_connects;tcp_received+=answer;c.gpr[4]=event;c.gpr[5]=error;callbacks.at(0x11088)(&c);};
        if(!std::strcmp(mode,"refused-try")){
            // Only the server's refusal is reported to the refill, and only where one runs.
            const char* folder=std::getenv("MAG_PLAYER_OVERLAY_ROOT");
            setenv("PS3RECOMP_NP_TICKET_FILE",(std::string(folder)+"/ticket").c_str(),1);
            const std::string marker=std::string(folder)+"/sign-in-refused";
            auto left=[&]{std::FILE* f=std::fopen(marker.c_str(),"rb");if(f)std::fclose(f);return f!=nullptr;};
            sign_in(1,0xC);assert(!left());
            setenv("PS3RECOMP_NP_TICKET_REFILL","1",1);
            sign_in(2,0);sign_in(1,4);assert(!left());
            sign_in(1,0xC);assert(left());
            return 0;
        }
        if(!std::strcmp(mode,"unreachable"))for(int i=0;i<10;++i)sign_in(1,4,0);
        if(!std::strcmp(mode,"dropped"))for(int i=0;i<10;++i)sign_in(1,4);
        if(!std::strcmp(mode,"mixed")){sign_in(1,0xC);for(int i=0;i<10;++i)sign_in(1,4,0);}  // refused, then down
        // No connection tried at all, as when a ticket request is still waiting for its answer.
        if(!std::strcmp(mode,"no-connection"))for(int i=0;i<10;++i){c.gpr[4]=1;c.gpr[5]=1;callbacks.at(0x11088)(&c);}
        sign_in(1,0xC);sign_in(1,0xC);sign_in(2,0);  // an accepted sign-in starts the count again
        for(int i=0;i<10;++i)sign_in(1,0xC);       // the third refusal in a row stops the launch
        std::printf("kept retrying after %u events\n",event_calls);
        return 0;
    }
    setenv("MAG_LOCAL_NO_TICKET","1",1);setenv("MAG_LOCAL_ACCOUNT_NAME","FixtureUser",1);
    vm_write32(0x13780,0x38000001);vm_write32(0x13784,0x98092289);
    vm_write32(0x58bb4,0x3863004c);vm_write32(0x26fe00,0x88632289);vm_write32(0x594c8,0xf821ff51);
    vm_write32(0x428fe4,0x3000);unsigned config=0x3028,obj=0x8000;
    vm_write32(config+0x4c+0x1c,15);vm_write8(obj+0x2289,1);
    if(!std::strcmp(mode,"guard"))vm_write32(0x13784,0x98092280);
    if(!std::strcmp(mode,"ticket-conflict"))setenv("PS3RECOMP_NP_TICKET_FILE","fixture",1);
    if(!std::strcmp(mode,"locked"))vm_write8(config+0xdd,1);
    if(!std::strcmp(mode,"identity-conflict"))vm_write32(config+0x4c+0x18,4);
    if(!std::strcmp(mode,"out-of-bounds"))vm_write32(0x428fe4,0xfffffff0);
    mag_v212_launcher_register();assert(callbacks.count(0x26fe00));
    ppu_context c;c.gpr[1]=0x7000;c.gpr[3]=obj;callbacks.at(0x26fe00)(&c);
    assert(c.gpr[3]==0);assert(setter_calls==1);
    assert(vm_read32(config+0x4c+0x18)==11);
    if(!std::strcmp(mode,"repeat")){c.gpr[3]=obj;callbacks.at(0x26fe00)(&c);assert(setter_calls==1);}
}
