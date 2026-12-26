/* Exercise the same inline store as the graphics consumer. Keep this in C
 * because the SDK memory header also defines C11 atomic operations. */
#include "ppu/ppu_memory.h"
#include <stdlib.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <sys/mman.h>
#endif

uint8_t* vm_base;
uint32_t g_ww_lo, g_ww_hi;
int g_resv_store_active;
void ps3_ww_report_inline(uint32_t addr, uint64_t val, int width) {
    (void)addr; (void)val; (void)width;
    abort();
}
void ppu_resv_break_store(uint64_t ea) { (void)ea; abort(); }

/* Preserve the real guest offsets but back only the synthetic label region. */
static const size_t base = 0xB0000000u, size = 65536;
void edge_test_vm_init(void) {
#ifdef _WIN32
    vm_base = VirtualAlloc(NULL, base + size, MEM_RESERVE, PAGE_NOACCESS);
    if (!vm_base || !VirtualAlloc(vm_base + base, size, MEM_COMMIT, PAGE_READWRITE)) abort();
#else
    vm_base = mmap(NULL, base + size, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (vm_base == MAP_FAILED || mprotect(vm_base + base, size, PROT_READ | PROT_WRITE)) abort();
#endif
}
void edge_test_vm_free(void) {
#ifdef _WIN32
    if (!VirtualFree(vm_base, 0, MEM_RELEASE)) abort();
#else
    if (munmap(vm_base, base + size)) abort();
#endif
    vm_base = NULL;
}
uint32_t edge_test_read32(uint32_t ea) { return vm_read32(ea); }
void edge_test_write32(uint32_t ea, uint32_t value) { vm_write32(ea, value); }
