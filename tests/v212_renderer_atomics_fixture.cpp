#include "v212_renderer_atomics.h"
#include <cassert>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <vector>
#ifdef FIXTURE_ATOMIC_API
#include "runtime/spu/spu_atomic_record.h"
#include "runtime/platform/win32_compat.h"
#endif
extern "C" { uint8_t* vm_base; uint32_t ppu_vm_size; }
extern "C" unsigned long long ps3_qpc_us(void) {return 4000000;}
static const char* mode;
static unsigned configured,snapshots;
#ifdef FIXTURE_ATOMIC_API
extern "C" int ps3_spu_atomic_record_configure_ex(uint32_t ea,const uint32_t* ids,uint32_t count,uint32_t flags) {
    ++configured;assert(flags==1);assert(ea==0x1768914 && count==2 && ids[0]==308268075 && ids[1]==407581476);
    errno=EIO;
    return !std::strcmp(mode,"configure-error") ? -1 : 0;
}
extern "C" int ps3_spu_atomic_record_snapshot(ps3_spu_atomic_record_snapshot_data* data) {
    ++snapshots;assert(configured==1);*data={};
    data->version=1;data->configured=1;data->word_ea=0x1768914;data->code_image_count=2;
    data->code_image_ids[0]=308268075;data->code_image_ids[1]=407581476;
    data->count=(!std::strcmp(mode,"bound")||!std::strcmp(mode,"nontarget-then-target")) ? 256 : 3;
    data->first_sequence=(!std::strcmp(mode,"bound")||!std::strcmp(mode,"nontarget-then-target")) ? 45 : 1;
    data->last_sequence=data->first_sequence+data->count-1;data->published=data->last_sequence;
    data->overwritten=(!std::strcmp(mode,"bound")||!std::strcmp(mode,"nontarget-then-target")) ? 44 : 0;
    for(unsigned i=0;i<data->count;++i) {
        auto& r=data->records[i];r.sequence=data->first_sequence+i;
        r.begin_qpc_ns=1000+i*100;r.end_qpc_ns=r.begin_qpc_ns+10;
        r.context=42;r.cmd=i%2 ? 0xb4 : 0xd0;r.line_ea=0x1768900;r.word_ea=0x1768914;r.lsa=0x100;
        r.word_value=i%2 ? 0x00010605 : 0xffff0605;r.atomic_status=i%2 ? 1 : 0;
        r.spu_id=3;r.context_image_id=12;r.code_image_id=308268075;r.ctx_pc=0x4670;r.r0_link=0x45f8;
        r.wid=6;r.gpr3=3;r.gpr4=4;r.gpr6=6;r.gpr7=7;r.gpr8=8;r.gpr9=9;r.gpr13=13;r.gpr80=80;
    }
    if(!std::strncmp(mode,"policy",6)) {
        auto& r=data->records[1];r.code_image_id=0;r.context_image_id=379826064;
        if(!std::strcmp(mode,"policy-get"))r.cmd=0xd0;
        if(!std::strcmp(mode,"policy-other-context"))r.context_image_id=1;
        if(!std::strcmp(mode,"policy-other-resident"))r.code_image_id=999;
    }
    if(!std::strcmp(mode,"filtered"))data->records[1].code_image_id=999;
    if(!std::strcmp(mode,"wrong-record-word"))data->records[1].word_ea+=4;
    if(!std::strcmp(mode,"wrong-record-line"))data->records[1].line_ea+=128;
    if(!std::strcmp(mode,"bad-count"))data->count=257;
    if(!std::strcmp(mode,"bad-sequence"))data->records[1].sequence=1;
    if(!std::strcmp(mode,"wrong-config"))data->word_ea+=4;
    errno=ENOSPC;
    return !std::strcmp(mode,"snapshot-error") ? -1 : 0;
}
#endif
#ifdef FIXTURE_ATOMIC_API
extern "C" size_t VirtualQuery(const void* ptr,MEMORY_BASIC_INFORMATION* info,size_t) {
    const uintptr_t address=reinterpret_cast<uintptr_t>(ptr), base=reinterpret_cast<uintptr_t>(vm_base);
    if(!std::strcmp(mode,"unmapped") || address<base || address>=base+ppu_vm_size)return 0;
    if(!std::strcmp(mode,"unmapped-slot") && address>=base+0x4000 && address<base+0x42b0)return 0;
    info->BaseAddress=vm_base;info->RegionSize=ppu_vm_size;info->State=MEM_COMMIT;info->Protect=PAGE_READWRITE;
    if(!std::strcmp(mode,"noaccess"))info->Protect=0;
    if(!std::strcmp(mode,"zero-region"))info->RegionSize=0;
    if(!std::strcmp(mode,"bad-region"))info->RegionSize=UINTPTR_MAX;
    errno=EFAULT;return sizeof *info;
}
#endif
int main(int argc,char**argv) {
    assert(argc==2);mode=argv[1];
    std::vector<uint8_t> bytes(0x1768920);vm_base=bytes.data();ppu_vm_size=bytes.size();
    unsetenv("MAG_V212_RENDERER_PRODUCER_ATOMICS");
    if(std::strcmp(mode,"off"))setenv("MAG_V212_RENDERER_PRODUCER_ATOMICS","1",1);
    if(!std::strcmp(mode,"zero"))setenv("MAG_V212_RENDERER_PRODUCER_ATOMICS","0",1);
    if(!std::strcmp(mode,"invalid-flag"))setenv("MAG_V212_RENDERER_PRODUCER_ATOMICS","true",1);
    if(!std::strcmp(mode,"guard"))bytes[0x100]=1;
    auto put=[&](uint32_t ea,uint32_t value){for(unsigned i=0;i<4;++i)bytes[ea+i]=uint8_t(value>>(24-8*i));};
    put(0x1768910,0x11223344);put(0x1768914,0xffff0605);put(0x1768918,3);put(0x176891c,0xaabbccdd);
    put(0x3000,!std::strcmp(mode,"bad-bytes")?0x01010001:0x00300001);put(0x3004,!std::strcmp(mode,"bad-slot")?0xfffffff0:0x4000);
    put(0x3008,2);put(0x300c,0x1768914);put(0x3010,3);put(0x3014,0);
    put(0x4280,0x00300001);put(0x4284,0x4000);
    put(0x4288,!std::strcmp(mode,"bad-builder")?1:0x176a430);
    put(0x428c,!std::strcmp(mode,"bad-userdata")?0x5000:0x4020);put(0x4290,!std::strcmp(mode,"bad-self")?0x5000:0x4000);
    put(0x42a0,0x00160000);put(0x42a4,0x1768c00);
    put(0x4100,0x100);put(0x4104,0x4180);put(0x4108,0x10);put(0x410c,0x1768910);
    put(0x4180,0x12345678);put(0x4020,0x1768910);put(0x4024,0);
    put(0x2008,3);put(0x203c,0x3000);put(0x2070,!std::strcmp(mode,"queue-cap")?0x00640003:0x00160003);
    put(0x2520,!std::strcmp(mode,"queue-array-mismatch")?0x8000:0x3000);
    const auto before=bytes;
    errno=E2BIG;int status=mag_v212_renderer_atomics_init();assert(errno==E2BIG);
    bool off=!std::strcmp(mode,"off")||!std::strcmp(mode,"zero")||!std::strcmp(mode,"invalid-flag");
#ifdef FIXTURE_ATOMIC_API
    const bool rejected=!std::strcmp(mode,"guard")||!std::strcmp(mode,"configure-error");
    assert(status==(off ? 0 : rejected ? -1 : 1));
    if(!off && !rejected)assert(mag_v212_renderer_atomics_init()==1 && configured==1);
#else
    assert(status==(off?0:-1));
#endif
    for(unsigned i=0;i<10;++i) {
        const bool target=std::strcmp(mode,"not-admitted") && (std::strcmp(mode,"nontarget-then-target")||i);
        errno=E2BIG;
        mag_v212_renderer_atomics_dump(2000000,0x1000,22,!std::strcmp(mode,"queue-bad-handle")?0xfffffff0:0x2500,
            0x2000,target,!std::strcmp(mode,"bad-array")?0xfffffff0:0x3000,!std::strcmp(mode,"queue-selector-change")?2:3);
        assert(errno==E2BIG);
        if(!target)assert(snapshots==0);
    }
    assert(before==bytes);
    if(off)assert(configured==0 && snapshots==0);
#ifdef FIXTURE_ATOMIC_API
    if(!off && !rejected)assert(configured==1 && snapshots==(!std::strcmp(mode,"not-admitted")?0:1));
#endif
}
