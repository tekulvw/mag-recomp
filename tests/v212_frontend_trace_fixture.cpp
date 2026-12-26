// Synthetic guest memory only: the guard words and table bindings the observer
// checks, with generated script values. No original code runs.
#include "ppu_recomp.h"
#include "v212_frontend_trace.h"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

static std::vector<uint8_t> memory(0x1800000);
uint8_t* vm_base=memory.data();
uint32_t ppu_vm_size=0x1800000;
static std::map<uint64_t,void(*)(ppu_context*)> callbacks;
uint8_t vm_read8(uint64_t a){return memory.at(a);}
uint32_t vm_read32(uint64_t a){return uint32_t(vm_read8(a))<<24|uint32_t(vm_read8(a+1))<<16|uint32_t(vm_read8(a+2))<<8|vm_read8(a+3);}
void vm_write8(uint64_t a,uint8_t b){memory.at(a)=b;}
void vm_write32(uint64_t a,uint32_t b){for(int i=0;i<4;++i)vm_write8(a+i,uint8_t(b>>(24-i*8)));}
void ppu_register_function(uint64_t a,void(*f)(ppu_context*)){callbacks[a]=f;}

static std::map<std::string,unsigned> originals;
static uint64_t call_lr=0x00ABCDEF, now_ms=0;
extern "C" uint64_t mag_v212_frontend_test_clock_ms(){return now_ms;}
static int counters=0;  // whether the process counts its TCP traffic
extern "C" int mag_session_network_tcp(unsigned long long* connects,unsigned long long* received){*connects=1;*received=500;return counters;}
static void original(const char* kind,ppu_context* c){
    ++originals[kind];
    assert(c->gpr[1]==0x7000 && c->lr==call_lr);
    c->gpr[3]=1;
}
void func_003490E0(ppu_context* c){original("event",c);}
void func_00348918(ppu_context* c){original("load",c);}
void func_00348744(ppu_context* c){original("unload",c);}
void func_0034839C(ppu_context* c){original("stop",c);}
void func_00348570(ppu_context* c){original("start",c);}

struct Seam { const char* kind; uint32_t code,opd,slot,name; const char* command; uint32_t call; };
static const Seam seams[]={
    {"event",0x3490e0,0x15ad0c0,0x15f6408,0x1226030,"Cmd_CallUIEvent",0},
    {"load",0x348918,0x15ad0a8,0x15f633c,0x1225ec0,"Cmd_LoadUIPackage",0x4800b159},
    {"unload",0x348744,0x15ad0a0,0x15f6344,0x1225ed8,"Cmd_UnloadUIPackage",0x4800b2a9},
    {"stop",0x34839c,0x15ad090,0x15f6354,0x1225f08,"Cmd_StopUIPackage",0x4800b5cd},
    {"start",0x348570,0x15ad098,0x15f634c,0x1225ef0,"Cmd_StartUIPackage",0x4800a0ed}};

static void write_string(uint32_t a,const char* s){for(size_t i=0;i<=std::strlen(s);++i)vm_write8(a+i,uint8_t(s[i]));}
static void install_image(){
    for(const Seam& s:seams){
        if(!s.call){
            const uint32_t w[][2]={{0x000,0x2f850000},{0x004,0x7c0802a6},{0x008,0xf821fe21},{0x038,0x80040004},
                {0x03c,0x3900008f},{0x040,0x7c004038},{0x044,0x2f800004},{0x124,0x55200672},{0x130,0x812a0004},{0x134,0x80090000}};
            for(auto& p:w)vm_write32(s.code+p[0],p[1]);
        } else {
            const uint32_t w[][2]={{0x000,0x80c29964},{0x004,0x7c0802a6},{0x008,0xf821ff61},{0x074,s.call},
                {0x098,0x801e0004},{0x09c,0x3960008f},{0x11c,0x54000672},{0x128,0x813e0008},{0x12c,0x80890000},{0x1d0,0x4bfffe5c}};
            for(auto& p:w)vm_write32(s.code+p[0],p[1]);
        }
        vm_write32(s.opd,s.code);vm_write32(s.opd+4,0x15fc994);
        vm_write32(s.slot,s.name);vm_write32(s.slot+4,s.opd);
        write_string(s.name,s.command);
    }
}
// A script value: +0 owner (unused), +4 type word, +8 value.
static void value(uint32_t a,uint32_t type,uint32_t data){vm_write32(a,0);vm_write32(a+4,type);vm_write32(a+8,data);vm_write32(a+12,0);}
static bool check_memory=true;
static void call(uint32_t code,uint32_t args,uint32_t count){
    ppu_context c{};c.gpr[1]=0x7000;c.gpr[4]=args;c.gpr[5]=count;c.lr=call_lr;
    auto it=callbacks.find(code);assert(it!=callbacks.end());
    std::vector<uint8_t> before;
    if(check_memory)before=memory;
    it->second(&c);
    assert(!check_memory||memory==before);   // read-only observer
    assert(c.gpr[3]==1 && c.gpr[4]==args && c.gpr[5]==count);
}

int main(int argc,char** argv){
    assert(argc==2);const std::string mode=argv[1];
    unsetenv("MAG_TRACE_FRONTEND");
    install_image();
    if(mode=="disabled"){mag_v212_frontend_register();assert(callbacks.empty());return 0;}
    if(mode.rfind("watch",0)==0){
        // The single-use ticket profile's sign-in watch, without the trace.
        const char* dir=getenv("WATCH_DIR");assert(dir);
        const std::string ticket=std::string(dir)+"/ticket";
        setenv("PS3RECOMP_NP_TICKET_REFILL",mode=="watch-off"?"0":"1",1);
        setenv("PS3RECOMP_NP_TICKET_FILE",ticket.c_str(),1);
        if(mode=="watch-guard")vm_write32(0x348570+0x098,0x801e0000);   // type read at +0 (v1 layout)
        mag_v212_frontend_register();
        if(mode=="watch-off"){assert(callbacks.empty());return 0;}
        assert(callbacks.size()==1 && callbacks.count(0x348570));
        write_string(0x900000,"UI_MainMenu");
        write_string(0x900400,"UI_Error");
        vm_write32(0x900500,0x900400);                  // indirect string: pointer to the character pointer
        if(mode=="watch-refused"){
            // No ticket file: the game took it and it was not refilled yet.
            value(0x800000,0x44,0x900500);call(0x348570,0x800000,1);
        } else if(mode=="watch-unanswered"){
            counters=1;write_string(0x900600,"UI_Splash");
            value(0x800000,4,0x900600);call(0x348570,0x800000,1);
            value(0x800100,4,0x900400);call(0x348570,0x800100,1);
        } else if(mode=="watch-lost"){
            value(0x800000,4,0x900000);call(0x348570,0x800000,1);
            value(0x800100,4,0x900400);call(0x348570,0x800100,1);
        } else if(mode=="watch-other"){
            value(0x800000,3,0x40000000);call(0x348570,0x800000,1);   // not a string
            call(0x348570,0,0);
        } else return 2;
        return 0;
    }
    setenv("MAG_TRACE_FRONTEND","1",1);
    if(mode=="word-guard")vm_write32(0x348570+0x074,0x4800b5cd);   // start calling stop's manager
    if(mode=="layout-guard")vm_write32(0x3490e0+0x038,0x80040000); // type read at +0 (v1 layout)
    if(mode=="opd-guard")vm_write32(0x15ad098,0x34839c);
    if(mode=="toc-guard")vm_write32(0x15ad0c0+4,0x15eca10);
    if(mode=="table-guard")vm_write32(0x15f6354+4,0x15ad098);
    if(mode=="name-guard")vm_write8(0x1225ec0+4,'X');
    if(mode=="range-guard")ppu_vm_size=0x15f6400;
    mag_v212_frontend_register();
    assert(callbacks.size()==5);
    for(const Seam& s:seams)assert(callbacks.count(s.code));
    write_string(0x900000,"UI_MainMenu");
    write_string(0x900100,"FEvent_Create_New_Character");
    vm_write32(0x900200,0x900100);                  // indirect string: pointer to the character pointer
    write_string(0x900300,"UI_\x01" "Bad");
    if(mode=="trace"){
        value(0x800000,4,0x900000);call(0x348570,0x800000,1);
        value(0x800100,0x44,0x900200);value(0x800110,3,0x40000000);call(0x3490e0,0x800100,2);
        call(0x348918,0,0);
        value(0x800200,0x84,0x900000);call(0x34839c,0x800200,1);  // convert bit: not a plain string
        value(0x800300,4,0x900300);call(0x348744,0x800300,1);
        value(0x17ffff0,4,0x900000);call(0x34839c,0x17ffff0,3);   // second value outside the VM
        assert(originals["start"]==1&&originals["event"]==1&&originals["load"]==1);
        assert(originals["stop"]==2&&originals["unload"]==1);
        return 0;
    }
    if(mode=="bound"){
        // Alternating records are never repeats, so they use the whole budget.
        value(0x800000,4,0x900000);check_memory=false;
        for(int i=0;i<600;++i){call(0x348570,0x800000,1);call(0x34839c,0x800000,1);}
        assert(originals["start"]==600&&originals["stop"]==600);
        return 0;
    }
    if(mode=="repeat"){
        write_string(0x900600,"FEvent_KickedFromClan");
        value(0x800000,4,0x900600);check_memory=false;
        call(0x3490e0,0x800000,1);                             // printed
        for(int i=1;i<=5000;++i){now_ms=3000u*i;call_lr=0x00ABCDEF+4*(i%3);call(0x3490e0,0x800000,1);}
        call_lr=0x00ABCDEF;
        value(0x800100,4,0x900000);
        now_ms+=1000;call(0x348570,0x800100,1);                // summary, then printed
        now_ms+=1000;call(0x348570,0x800100,1);                // suppressed
        now_ms+=30000;call(0x348570,0x800100,1);               // after the window: summary, printed
        value(0x800010,3,0x40000000);
        now_ms+=1;call(0x3490e0,0x800000,1);                   // printed
        now_ms+=1;call(0x3490e0,0x800000,2);                   // another count: printed
        now_ms+=1;call(0x348918,0,0);call(0x348918,0,0);       // printed, suppressed
        now_ms+=1;call(0x34839c,0x800100,1);                   // no-value summary, printed
        assert(originals["event"]==5003&&originals["start"]==3&&originals["load"]==2&&originals["stop"]==1);
        return 0;
    }
    return 2;
}
