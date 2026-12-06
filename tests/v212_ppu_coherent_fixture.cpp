#include "ppu_recomp.h"
#undef vm_read8
#undef vm_read16
#undef vm_read32
#undef vm_read64
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
extern "C" {
uint8_t* vm_base;
int vm_inline_ok=1;
uint32_t ppu_vm_size,ppu_hle_inject_base=0x3000000;
}
static bool marked,fail_copy;
static unsigned copies,reads,last_size;
extern "C" int ps3_spu_ppu_read_marked(uint32_t,uint32_t) {return marked;}
extern "C" int ps3_spu_ppu_read_copy(uint32_t ea,const void* src,void* dst,uint32_t n) {
    assert(src==vm_base+ea);++copies;last_size=n;
    if(fail_copy)return -1;
    std::memcpy(dst,src,n);return 0;
}
template<class T> T read(uint64_t a) {
    ++reads;T value=0;
    for(unsigned i=0;i<sizeof(T);i++)value=T((value<<8)|vm_base[a+i]);
    return value;
}
extern "C" uint8_t vm_read8(uint64_t a){return read<uint8_t>(a);}
extern "C" uint16_t vm_read16(uint64_t a){return read<uint16_t>(a);}
extern "C" uint32_t vm_read32(uint64_t a){return read<uint32_t>(a);}
extern "C" uint64_t vm_read64(uint64_t a){return read<uint64_t>(a);}
int main(int argc,char**argv) {
    assert(argc==2);std::vector<uint8_t> memory(0x30000);vm_base=memory.data();ppu_vm_size=memory.size();
    for(unsigned i=0;i<32;i++)memory[0x20000+i]=uint8_t(i+1);
    if(!std::strcmp(argv[1],"helper-error")){marked=true;fail_copy=true;(void)VM_RAW_LD(uint32_t,0x20000);return 9;}
    for(unsigned m=0;m<2;++m) {
        marked=m;copies=reads=0;
        assert(vm_read8_inl(0x20000)==1);assert(vm_read16_inl(0x20000)==0x0102);
        assert(vm_read32_inl(0x20000)==0x01020304);assert(vm_read64_inl(0x20000)==0x0102030405060708ULL);
        assert(vm_read16_inl(0x20001)==0x0203);assert(vm_read32_inl(0x20001)==0x02030405);
        assert(vm_read64_inl(0x20001)==0x0203040506070809ULL);
        assert(reads==(marked?7:0));assert(copies==0);
        copies=reads=0;errno=EDOM;
        assert(__builtin_bswap16(VM_RAW_LD(uint16_t,0x20000))==0x0102);
        assert(__builtin_bswap32(VM_RAW_LD(uint32_t,0x20001))==0x02030405);
        assert(__builtin_bswap64(VM_RAW_LD(uint64_t,0x20000))==0x0102030405060708ULL);
        assert(copies==(marked?3:0));assert(reads==0&&errno==EDOM);
        copies=0;unsigned char quad[16];vm_raw_ld16(quad,0x20000);
        assert(std::memcmp(quad,vm_base+0x20000,16)==0);assert(copies==(marked?1:0));
        if(marked)assert(last_size==16);
        vm_inline_ok=0;reads=0;(void)vm_read16_inl(0x20000);assert(reads==1);vm_inline_ok=1;
    }
    const auto before=memory;marked=true;VM_RAW_ST(uint16_t,0x20000,uint16_t(0x1122));
    assert(copies==1);assert(memory[0x20000]==0x22&&memory[0x20001]==0x11);
    std::puts("PASS: marked normal fallback, raw widths, one16-byte call, diagnostics, raw stores");
}
