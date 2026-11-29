/* Synthetic public e019 memory-helper ABI; no guest functions or data. */
#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
uint8_t vm_read8(uint64_t);uint16_t vm_read16(uint64_t);uint32_t vm_read32(uint64_t);uint64_t vm_read64(uint64_t);
#ifdef __cplusplus
}
#endif
/* Inline guest-load fast paths. Every lifted load used to be an out-of-line
 * call into the runtime; a CPU-bound title spends most of its main thread
 * there (inFamous's culling leaf func_0041CF98: one read32 + seven read16 per
 * call, ~60% of the frame in the calls themselves). The runtime sets
 * vm_inline_ok once it knows no memory diagnostic is armed; anything the
 * out-of-line path treats specially -- the null page, the raw-SPU register
 * windows, the gcm ref-poll word, the end of the mapping -- still goes there,
 * so the result is the same, just without the call. */
#include <string.h>
#ifdef __cplusplus
extern "C" {
#endif
extern uint8_t* vm_base;
/* Raw (guest byte order) accesses for the byte-reversed and vector forms:
 * aligned ones single-copy atomic, as on Cell -- the same rule as
 * runtime/memory/guest_mem_atomic.h, which the generated code cannot include. */
#define VM_RAW_LD(T, ea) ({ const uint8_t* _p = vm_base + (uint32_t)(ea); T _v;     if (!((uintptr_t)_p & (sizeof(T) - 1))) _v = __atomic_load_n((const T*)_p, __ATOMIC_RELAXED);     else memcpy(&_v, _p, sizeof(T)); _v; })
#define VM_RAW_ST(T, ea, val) do { uint8_t* _p = vm_base + (uint32_t)(ea); T _v = (val);     if (!((uintptr_t)_p & (sizeof(T) - 1))) __atomic_store_n((T*)_p, _v, __ATOMIC_RELAXED);     else memcpy(_p, &_v, sizeof(T)); } while (0)
static inline void vm_raw_ld16(void* dst, uint64_t ea) {   /* quadword-aligned */
    uint64_t lo = VM_RAW_LD(uint64_t, ea), hi = VM_RAW_LD(uint64_t, ea + 8);
    memcpy(dst, &lo, 8); memcpy((uint8_t*)dst + 8, &hi, 8); }
static inline void vm_raw_st16(uint64_t ea, const void* src) {
    uint64_t lo, hi; memcpy(&lo, src, 8); memcpy(&hi, (const uint8_t*)src + 8, 8);
    VM_RAW_ST(uint64_t, ea, lo); VM_RAW_ST(uint64_t, ea + 8, hi); }
extern int      vm_inline_ok;
extern uint32_t ppu_vm_size;
extern uint32_t ppu_hle_inject_base;
#ifdef __cplusplus
}
#endif
static inline int vm_inl_ok(uint32_t ea, uint32_t n)
{
    return __builtin_expect(vm_inline_ok, 1) && ea >= 0x10000u && ea < 0xE0000000u &&
           ea != ppu_hle_inject_base + 0x2008u &&
           (ppu_vm_size == 0 || (uint64_t)ea + n <= ppu_vm_size);
}
static inline uint8_t vm_read8_inl(uint64_t a)
{
    const uint32_t ea = (uint32_t)a;
    if (vm_inl_ok(ea, 1)) return __atomic_load_n(vm_base + ea, __ATOMIC_RELAXED);
    return vm_read8(a);
}
static inline uint16_t vm_read16_inl(uint64_t a)
{
    const uint32_t ea = (uint32_t)a;
    if (vm_inl_ok(ea, 2)) {   /* aligned: single-copy atomic, as on Cell */
        uint16_t v;
        if (!(ea & 1u)) v = __atomic_load_n((const uint16_t*)(vm_base + ea), __ATOMIC_RELAXED);
        else memcpy(&v, vm_base + ea, 2);
        return __builtin_bswap16(v); }
    return vm_read16(a);
}
static inline uint32_t vm_read32_inl(uint64_t a)
{
    const uint32_t ea = (uint32_t)a;
    if (vm_inl_ok(ea, 4)) {   /* aligned: single-copy atomic, as on Cell */
        uint32_t v;
        if (!(ea & 3u)) v = __atomic_load_n((const uint32_t*)(vm_base + ea), __ATOMIC_RELAXED);
        else memcpy(&v, vm_base + ea, 4);
        return __builtin_bswap32(v); }
    return vm_read32(a);
}
static inline uint64_t vm_read64_inl(uint64_t a)
{
    const uint32_t ea = (uint32_t)a;
    if (vm_inl_ok(ea, 8)) {   /* aligned: single-copy atomic, as on Cell */
        uint64_t v;
        if (!(ea & 7u)) v = __atomic_load_n((const uint64_t*)(vm_base + ea), __ATOMIC_RELAXED);
        else memcpy(&v, vm_base + ea, 8);
        return __builtin_bswap64(v); }
    return vm_read64(a);
}
#ifndef PPU_NO_INLINE_LOADS
#define vm_read8(a)  vm_read8_inl(a)
#define vm_read16(a) vm_read16_inl(a)
#define vm_read32(a) vm_read32_inl(a)
#define vm_read64(a) vm_read64_inl(a)
#endif
