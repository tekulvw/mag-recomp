#include "mag_runtime_defaults.h"
#include "mag_window_title.h"
#ifdef MAG_V212_ENGINE
#include "mag_edge_smoothing.h"
#include "v212_field_of_view.h"
#ifdef MAG_WIDE_VULKAN
#include "v212_wide_view.h"
#endif
#endif
#ifdef MAG_RETAIL_V212
#include "v212_boot.h"
#include "v212_addon_packs.h"
#ifdef MAG_V212_LEVEL_CHECK
#include "v212_level_check.h"
#endif
#ifdef MAG_V212_GCM_REF_OBSERVER
#include "v212_gcm_ref_observer.h"
#endif
#ifdef MAG_V212_WWS_FENCE_OBSERVER
#include "v212_wws_fence_observer.h"
#endif
#ifdef MAG_V212_POOL_CENSUS_OBSERVER
#include "v212_pool_census.h"
#endif
#endif
/*
 * ps3recomp game project -- entry point template.
 *
 * This is the runner. It boots a lifted title through the toolkit's PPU
 * scaffold: allocate the flat guest VM, load the PPU ELF named on the command
 * line, register the lifted function table and the HLE NID handlers, start a
 * frame clock, and dispatch the entry OPD.
 *
 * The scaffold does the work; nothing below reimplements it. ppu_load_elf,
 * ppu_recomp_register, ppu_hle_init, ppu_sysprx_register, ppu_fs_register,
 * lv2_init_syscalls and ppu_run all come from the toolkit, compiled into this
 * project from PS3RECOMP_DIR (see CMakeLists.txt). What is left here is the
 * part a port owns: which backend to present through, how the frame clock is
 * paced, and whatever diagnostics the title turns out to need.
 *
 * runtime/ppu/tests/boot_main.cpp in the toolkit is the same boot in its
 * fully-instrumented form -- crash filter, hang watchdog, guest-PC sampling
 * profiler. Read it when a boot goes wrong; copy from it what the title
 * needs. It is deliberately not what a fresh project starts with.
 *
 * The one part that IS duplicated from it is the frame clock below, because a
 * port is expected to change its pacing and a shared one would be the wrong
 * shape for that. It was copied faithfully, comments and all. If a pacing bug
 * is fixed in one of the two, look at the other.
 *
 * This builds on Windows, macOS and Linux. CI builds and runs it against the
 * boot smoke title on the last two, and compile-checks it against clang-cl on
 * the first (tools/check_ppu_scaffold.py).
 */

/* The lifter's generated header, which declares ppu_context and the function
 * table. It comes first: everything below is written against that struct. */
#include "ppu_recomp.h"
#include "mag_guest_arena.h"

/* The Win32 names -- Sleep, GetTickCount64, CreateThread, InterlockedIncrement,
 * VirtualAlloc, the scalar typedefs -- from one place. On Windows this is a
 * passthrough to <windows.h>; off Windows the toolkit's shim supplies the same
 * names over pthreads and mmap, so the call sites below are written once. */
#include "win32_compat.h"
#include "macos_runloop.h"
#include "mag_extension.h"
#include "mag_frame_clock.h"
#include "mag_session_monitor.h"
#include "mag_shader_cache.h"
#include "mag_stall_reporter.h"
#include "player_sign_in_refusal.h"
#if defined(MAG_SOCIAL_BRIDGE)
#include "mag_social_bridge.h"
#endif
#if defined(MAG_PLAYER_SETTINGS) || defined(MAG_PLAYER_PORTABLE_SETTINGS)
#include "player_settings_runtime.h"
#endif
#if defined(MAG_PLAYER_PORTABLE_SETTINGS)
#include "player_settings_session.h"
#endif

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32) && defined(PS3RECOMP_RSX_VULKAN)
#include <filesystem>   /* the shader and pipeline cache folders (src/mag_shader_cache.h) */
#include <string>
#endif

#ifdef _WIN32
/* timeBeginPeriod: <windows.h> arrives with WIN32_LEAN_AND_MEAN set, which
 * excludes the multimedia timer API, so it is asked for by name -- and after
 * windows.h, since timeapi.h uses UINT. No shim exists off Windows because
 * there is nothing to shim: the 15.6 ms default timer granularity this works
 * around is a Windows problem. */
#include <timeapi.h>
#endif

/* ---------------------------------------------------------------------------
 * What the scaffold gives this file
 * -----------------------------------------------------------------------*/
extern "C" {
uint32_t ppu_load_elf(const char* path);      /* ELF -> guest RAM, returns entry OPD */
void     ppu_recomp_register(void);           /* generated: lifted table -> address map */
void     ppu_hle_init(void);                  /* firmware import NID -> HLE handler */
void     ppu_sysprx_register(void);           /* boot-critical CRT (sys_initialize_tls, ...) */
void     ppu_fs_register(void);               /* cellFs over the real game directory */
void     lv2_init_syscalls(void);             /* the lv2 syscall table */
void     cellGame_init_from_paramsfo(const char* path);
int      ppu_run(uint32_t entry_opd, uint32_t stack_top);

/* This project's own: load whatever real system PRX modules the title needs
 * into guest RAM and register their exports. stubs.cpp has the empty version
 * a game with no lifted PRX wants. */
void     ps3_load_prx_modules(void);
void     mag_register_cache_delete(void);      /* game_cache_delete.cpp */
void     mag_queue_snapshot(void);
void     mag_job_marker_snapshot(void);

extern const char* ppu_vfs_root;              /* host dir the PS3 mount points map into */

/* The status the guest handed to sys_process_exit. A title that exits that way
 * never returns through ppu_run, so this is only read on the path where the
 * entry function unwound instead. */
extern int     g_sys_process_exit_called;
extern int32_t g_sys_process_exit_code;

/* Host-provided symbols the runtime and the HLE libraries link against. */
uint8_t* vm_base = nullptr;
extern uint32_t ppu_vm_size;                  /* ppu_loader.cpp: the OOB guard */
extern uint32_t ppu_hle_inject_base;          /* title-selected runtime structures */

/* Guest-callback dispatch. g_ps3_guest_caller is the hook the HLE runtime
 * calls back into recompiled code through -- cellSysutil events and the GCM
 * vblank/flip handlers. ppu_guest_call does the OPD -> dispatch. */
typedef void (*ps3_guest_caller_fn)(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                                    uint64_t, uint64_t, uint64_t, uint64_t);
extern ps3_guest_caller_fn g_ps3_guest_caller;
uint64_t ppu_guest_call(uint32_t, uint64_t, uint64_t, uint64_t, uint64_t,
                        uint64_t, uint64_t, uint64_t, uint64_t);

/* The GCM half of the frame clock. */
#include "gcm_flip_receipt.h"
#include "frame_present_policy.h"
#include "frame_pump_policy.h"
void     cellGcmTickVBlank(void);
void     cellGcmTickFlip(void);
int      cellGcm_take_flip_pending(void);
void     cellGcm_rsx_process_fifo(void);      /* drain get -> put */
unsigned cellGcm_flip_request_count(void);
}

/* ---------------------------------------------------------------------------
 * RSX present backend
 * -----------------------------------------------------------------------*/
/* Match the toolkit's backend selection: D3D12, Metal, Vulkan (Linux, or
 * Windows when the runtime is built with its opt-in PS3RECOMP_RSX_VULKAN),
 * or the headless fallback. All expose the same frame-clock entry points. */
#if defined(_WIN32) && !defined(PS3RECOMP_RSX_VULKAN)
extern "C" int  rsx_d3d12_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_d3d12_backend_present(void);
extern "C" int  rsx_d3d12_backend_pump_messages(void);
#  define rsx_backend_init    rsx_d3d12_backend_init
#  define rsx_backend_present rsx_d3d12_backend_present
#  define rsx_backend_pump    rsx_d3d12_backend_pump_messages
#  define RSX_BACKEND_NAME    "D3D12"
#elif defined(__APPLE__)
extern "C" int  rsx_metal_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_metal_backend_present(void);
extern "C" void rsx_metal_backend_present_guest_frame(uint64_t guest_flip_id, uint32_t buffer_id);
extern "C" int  rsx_metal_backend_pump_messages(void);
#  define rsx_backend_init    rsx_metal_backend_init
#  define rsx_backend_present rsx_metal_backend_present
#  define rsx_backend_pump    rsx_metal_backend_pump_messages
#  define RSX_BACKEND_NAME    "Metal"
#elif (defined(__linux__) || defined(_WIN32)) && defined(PS3RECOMP_RSX_VULKAN)
extern "C" int  rsx_vulkan_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_vulkan_backend_present(void);
extern "C" int  rsx_vulkan_backend_pump_messages(void);
#  define rsx_backend_init    rsx_vulkan_backend_init
#  define rsx_backend_present rsx_vulkan_backend_present
#  define rsx_backend_pump    rsx_vulkan_backend_pump_messages
#  define RSX_BACKEND_NAME    "Vulkan"
#else
extern "C" int  rsx_null_backend_init(uint32_t w, uint32_t h, const char* title);
extern "C" void rsx_null_backend_present(void);
extern "C" int  rsx_null_backend_pump_messages(void);
#  define rsx_backend_init    rsx_null_backend_init
#  define rsx_backend_present rsx_null_backend_present
#  define rsx_backend_pump    rsx_null_backend_pump_messages
#  define RSX_BACKEND_NAME    "null (headless software)"
#endif

/* ---------------------------------------------------------------------------
 * Configuration
 * -----------------------------------------------------------------------*/
/* The flat VM must span every region the PS3 memory map uses, not just the
 * game image: sys_ppu_thread_create puts thread stacks at 0xD0000000, so a
 * smaller arena makes every spawned thread's stack access out of bounds. */
#define VM_SIZE       0x100010000ull   /* the full 32-bit guest space + a 64K guard */
#define STACK_TOP     0x0FF00000u      /* main-thread stack, below the 0x10000000 segment */
#define WINDOW_WIDTH  1280
#define WINDOW_HEIGHT 720

/* ---------------------------------------------------------------------------
 * Frame clock
 * -----------------------------------------------------------------------*/
/* On real hardware the RSX raises a vblank interrupt about 60 times a second
 * and that is what drives the game's frame loop. With no RSX it is synthesized
 * here: a host thread calls cellGcmTickVBlank/TickFlip, which invoke the
 * handlers the guest registered, and drains the GCM FIFO. Without this the
 * title initialises, registers its handlers and then waits forever.
 *
 * The ticks are driven off real elapsed time rather than off how long present()
 * took. A hidden or occluded window makes present block hard, and pacing the
 * ticks behind it paces the whole game behind it. Elapsed time is read from
 * mag_frame_clock_ms (src/mag_frame_clock.h): Windows' GetTickCount64 moves in
 * 15-16 ms steps, which released the ticks in bursts on that grid. */
static volatile LONG g_frames_presented = 0;
/* Initialized before the frame clock or guest workers start. The SDK owns the
 * process-lifetime auto-reset event; this thread only waits without holding
 * the RSX consumer lease. A wake requests real progress, never completion. */
static bool g_native_consumer = false;
extern "C" void cellGcm_native_consumer_init(void);
extern "C" int cellGcm_native_consumer_enabled(void);
extern "C" void cellGcm_fifo_kick_wait(unsigned milliseconds);

/* Frames handed to the backend at a guest FLIP boundary -- one per frame the
 * guest actually finished. The presents made before the guest's first flip, so
 * a fresh window is not left blank through a long boot, carry no guest frame
 * and are deliberately not counted. */
extern "C" unsigned ppu_boot_frames_presented(void)
{
    return (unsigned)g_frames_presented;
}

/* Same lease as FIFO/report retirement and guest mapping transitions. */
extern "C" void cellGcm_rsx_consumer_begin(void);
extern "C" void cellGcm_rsx_consumer_end(void);
struct MagRsxConsumerLease {
    MagRsxConsumerLease(){cellGcm_rsx_consumer_begin();}
    ~MagRsxConsumerLease(){cellGcm_rsx_consumer_end();}
};

static void present_guest_frame(const CellGcmFlipReceipt& receipt)
{
    mag_session_walker(MAG_WALKER_PRESENT);
    MagRsxConsumerLease consumer_lease;
#if defined(__APPLE__)
    rsx_metal_backend_present_guest_frame(receipt.guest_flip_id,receipt.buffer_id);
#else
    rsx_backend_present();
#endif
    /* This thread increments and guest threads read, so interlocked rather
     * than a volatile ++, which on arm64 is neither atomic nor a fence. */
    LONG count = InterlockedIncrement(&g_frames_presented);
    /* Frame timing for the session summary: a clock read and a few relaxed counters for a new
     * flip, two for a repeat (src/mag_session_monitor.h). */
    mag_session_frame_presented(receipt.flip_count);
    /* t= is the session monitor's clock (seconds since the engine started), the one the
     * session summary's times use, so the log lines up with the report. */
    if (count <= 3 || count % 120 == 0)
        fprintf(stderr, "[mag] guest frame presented %ld t=%.1f\n", (long)count, mag_session_seconds());
}

static DWORD WINAPI frame_clock(LPVOID)
{
    const char* title = getenv("PS3_TITLE");
    /* One default per retail target for every backend (src/mag_window_title.h); PS3_TITLE overrides. */
    if (!title || !*title) title = MAG_WINDOW_TITLE;

#if defined(__APPLE__)
    // Native diagnostics default on; an explicit 0 preserves the plain title.
    if (!getenv("PS3RECOMP_METAL_FPS")) setenv("PS3RECOMP_METAL_FPS", "1", 0);
#endif
    /* This thread is the RSX walker: the session monitor reads its CPU time and the share of its
     * loop spent waiting, walking the FIFO, presenting and pumping (src/mag_session_monitor.h). */
    mag_session_register_thread(MAG_SESSION_THREAD_WALKER);
    int rsx_ok;
    {MagRsxConsumerLease consumer_lease;rsx_ok=(rsx_backend_init(WINDOW_WIDTH,WINDOW_HEIGHT,title)==0);}
#ifdef MAG_PLAYER_SETTINGS
    if (rsx_ok) mag_player_settings_attach();
#elif defined(MAG_WIDE_VULKAN)
    if (rsx_ok) mag::poll_wide_window();
#endif
    fprintf(stderr, "[rsx] %s backend init %s\n", RSX_BACKEND_NAME,
            rsx_ok ? "OK -- window open" : "FAILED");

    const bool repeat_presents = mag_repeat_presents(getenv("MAG_REPEAT_PRESENTS"));
    MagFramePresentState present_state;
    ULONGLONG next_tick = mag_frame_clock_ms();
    ULONGLONG next_snapshot = next_tick + 1000;
    ULONGLONG next_fallback_present = next_tick + 4;
    MagFramePumpState pump_state(next_tick);

    const auto present_receipt = [&](const CellGcmFlipReceipt& receipt) {
        present_guest_frame(receipt);
        present_state.presented(receipt.flip_count);
        pump_state.presented();
    };
    /* Window events, the input they carry and the settings that act on them. Always between
     * ticks on this thread: never inside a present, a FIFO walk or another pump. */
    const auto pump_window = [&] {
        mag_session_walker(MAG_WALKER_PUMP);
        int pump_result;
        {MagRsxConsumerLease consumer_lease;pump_result=rsx_backend_pump();}
#ifdef MAG_PLAYER_SETTINGS
        if (!pump_result) mag_player_settings_poll();
#elif defined(MAG_WIDE_VULKAN)
        if (!pump_result) mag::poll_wide_window();
#endif
        if (pump_result != 0) {
            /* A blocked guest may never unwind. End the owned host
             * session without running teardown against live workers.
             * _Exit skips atexit, so the session summary is written first. */
            if (pump_result == -2) {
                mag_session_monitor_finish("window_error");
                _Exit(7);
            }
            mag_session_monitor_finish("window_closed");
            mag::let_supervisor_come_to_front();  /* it may have a note for the player */
            _Exit(0);
        }
        pump_state.pumped(mag_frame_clock_ms());
        mag_session_walker(MAG_WALKER_OTHER);
    };

    for (;;) {
        mag_session_walker(MAG_WALKER_IDLE);
        if (g_native_consumer) cellGcm_fifo_kick_wait(4);
        else Sleep(4);
        mag_session_walker(MAG_WALKER_OTHER);
        if (auto poll = mag_extension()->frame_poll) poll();
        ULONGLONG now = mag_frame_clock_ms();
        if (now >= next_snapshot) { mag_queue_snapshot(); mag_job_marker_snapshot(); next_snapshot = now + 1000; }

        CellGcmFlipReceipt receipt = {};
        int fired = 0;
        while ((long long)(now - next_tick) >= 0 && fired < 240) {
            /* A pass may owe many ticks, each held for a refresh by vsync: the window
             * is pumped between them, not only after the last (frame_pump_policy.h). */
            if (rsx_ok && pump_state.due(mag_frame_clock_ms())) {
                pump_window();
                if (auto poll = mag_extension()->frame_poll) poll();
            }
            cellGcmTickVBlank();
            cellGcmTickFlip();
            /* Present a pending flip BEFORE draining any further. The flip
             * fires at a get==put frame boundary on the guest thread, so the
             * batch held right now is exactly the completed frame; presenting
             * after the drain races the guest's next-frame writes and shows a
             * mixed one. */
            if (rsx_ok && cellGcm_take_flip_receipt(&receipt)) present_receipt(receipt);
            /* Drain the FIFO every tick. This is what writes the RSX sync-fence
             * labels the game's per-frame logic blocks on, so it has to keep
             * advancing at 60 Hz even while present() throttles. */
            if (rsx_ok) { mag_session_walker(MAG_WALKER_FIFO); cellGcm_rsx_process_fifo(); }
            mag_session_walker(MAG_WALKER_OTHER);
            next_tick += 16;             /* ~60 Hz */
            fired++;
        }
        if (fired >= 240) next_tick = now;   /* fell too far behind -- resync */

        /* Drain at the outer cadence too, not only on the 16 ms tick: titles
         * fence every render pass on a label the drain writes, and one wave of
         * those at 16 ms apiece paces the guest into single-figure frame rates.
         * The real RSX writes them in microseconds. */
        if (rsx_ok) {
            if (pump_state.due(mag_frame_clock_ms())) pump_window();
            if (cellGcm_take_flip_receipt(&receipt)) present_receipt(receipt);
            mag_session_walker(MAG_WALKER_FIFO);
            cellGcm_rsx_process_fifo();

            pump_window();
            /* Present on a guest flip. A present on a fixed clock can catch the
             * drain mid-frame and flash a partial one. Before the first flip
             * present at the original idle cadence, so completion wakes cannot
             * create a self-sustaining stream of fallback submissions. */
            if (repeat_presents || !cellGcm_take_flip_receipt(&receipt)) cellGcm_latest_flip_receipt(&receipt);
            if (present_state.latest_is_unpresented(receipt.flip_count)) {
                present_receipt(receipt);
            } else if (receipt.flip_count == 0 &&
                       (!g_native_consumer || mag_frame_clock_ms() >= next_fallback_present)) {
                mag_session_walker(MAG_WALKER_PRESENT);
                MagRsxConsumerLease consumer_lease;
                rsx_backend_present();
                pump_state.presented();
                /* Start from completion of this host call, as Sleep(4) did;
                 * never catch up missed fallback presents after a long drain. */
                if (g_native_consumer) next_fallback_present = mag_frame_clock_ms() + 4;
            }
        }
    }
    return 0;
}

/* ---------------------------------------------------------------------------
 * VFS root
 * -----------------------------------------------------------------------*/
/* Derive the directory holding PS3_GAME from the EBOOT path
 * <root>/PS3_GAME/USRDIR/EBOOT.elf -> <root>. $PS3_VFS_ROOT overrides. */
static char s_vfs_root[1024];

static void derive_vfs_root(const char* eboot)
{
    const char* env = getenv("PS3_VFS_ROOT");
    if (env && *env) { ppu_vfs_root = env; return; }

    strncpy(s_vfs_root, eboot, sizeof s_vfs_root - 1);
    for (char* p = s_vfs_root; *p; p++) if (*p == '\\') *p = '/';
    /* strip EBOOT.elf, USRDIR and PS3_GAME */
    for (int i = 0; i < 3; i++) { char* s = strrchr(s_vfs_root, '/'); if (s) *s = 0; }
    if (!s_vfs_root[0]) strcpy(s_vfs_root, ".");
    ppu_vfs_root = s_vfs_root;
}

/* ---------------------------------------------------------------------------
 * Guest VM
 * -----------------------------------------------------------------------*/
#ifdef _WIN32
/* Demand-paging for the flat VM: reserve the whole 4 GB guest space, which
 * costs no commit, and commit each 64 KB page on first access. Every 32-bit
 * guest offset is then valid, so a garbage guest pointer reads zero instead of
 * killing the process. Faults outside the arena fall through untouched. */
static LONG WINAPI vm_commit_veh(EXCEPTION_POINTERS* ep)
{
    if (ep->ExceptionRecord->ExceptionCode == EXCEPTION_ACCESS_VIOLATION) {
        ULONG_PTR fault = ep->ExceptionRecord->ExceptionInformation[1];
        uintptr_t base  = (uintptr_t)vm_base;
        if (vm_base && fault >= base && fault < base + VM_SIZE) {
            void* page = (void*)(fault & ~(uintptr_t)0xFFFF);
            if (VirtualAlloc(page, 0x10000, MEM_COMMIT, PAGE_READWRITE))
                return EXCEPTION_CONTINUE_EXECUTION;
        }
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif

static bool alloc_guest_vm(void)
{
#ifdef _WIN32
    AddVectoredExceptionHandler(1, vm_commit_veh);
    vm_base = (uint8_t*)VirtualAlloc(NULL, VM_SIZE, MEM_RESERVE, PAGE_READWRITE);
    ppu_vm_size = 0;              /* the whole space is backed; no OOB guard needed */
#else
    /* No vectored exception handlers off Windows, so the arena is committed up
     * front and lazily backed by the OS: only pages the title touches cost
     * anything. It stops below the 0xE0000000 mark, so ppu_vm_size arms the
     * loader's bounds check for what is left. */
    vm_base = mag_map_guest_arena(0xE0000000u, (size_t)1 << 32);
    ppu_vm_size = 0xE0000000u;
#endif
    return vm_base != nullptr;
}

/* ---------------------------------------------------------------------------
 * Main
 * -----------------------------------------------------------------------*/
static void harness_guest_caller(uint32_t opd, uint64_t a0, uint64_t a1,
                                 uint64_t a2, uint64_t a3, uint64_t a4,
                                 uint64_t a5, uint64_t a6, uint64_t a7)
{
    ppu_guest_call(opd, a0, a1, a2, a3, a4, a5, a6, a7);
}

int main(int argc, char** argv)
{
    if (mag_apply_runtime_defaults() != 0) {
        fprintf(stderr, "Failed to initialize runtime defaults\n");
        return 1;
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    setvbuf(stderr, NULL, _IONBF, 0);
#if defined(MAG_PLAYER_PORTABLE_SETTINGS)
    // The settings window runs as its own process of this binary (src/player_settings_session.h).
    if (int code = 0; mag_player_settings_window_command(argc, argv, &code)) return code;
#endif
    if (argc < 2) {
        printf("usage: %s <PPU ELF>\n", argv[0]);
        return 2;
    }
    if (auto prepare = mag_extension()->prepare) prepare(argv[1]);
#if defined(MAG_PLAYER_SETTINGS) || defined(MAG_PLAYER_PORTABLE_SETTINGS)
    // Setup and recovery run before allocating guest memory or connecting.
    const int settings_result = mag_player_settings_prepare();
    if (settings_result == 4) return 4;
    if (settings_result <= 0) return settings_result < 0 ? 1 : 0;
#endif
#if defined(MAG_SOCIAL_BRIDGE)
    // Friends and presence for a linked account, before the game first reaches NP (docs/player-social.md).
    mag_social_start();
#endif

#ifdef _WIN32
#pragma comment(lib, "winmm.lib")
    /* 1 ms timer resolution. The default granularity is about 15.6 ms, which
     * inflates every shorter wait the title makes and throttles the whole
     * thing. POSIX timers are already fine-grained. */
    timeBeginPeriod(1);
    {
        /* Windows 11 may ignore that request while the process is minimized,
         * occluded or silent (a muted player), so every short wait would round
         * up to the 15.6 ms tick again. Ask for it to be honoured regardless.
         * Older Windows lacks the setting and refuses the call harmlessly. */
#ifndef PROCESS_POWER_THROTTLING_CURRENT_VERSION
#define PROCESS_POWER_THROTTLING_CURRENT_VERSION 1
#endif
#ifndef PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
#define PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION 0x4
#endif
        PROCESS_POWER_THROTTLING_STATE throttling = {};
        throttling.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
        throttling.ControlMask = PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION;
        throttling.StateMask = 0;   /* 0: do not ignore the resolution request */
        SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling,
                              &throttling, sizeof(throttling));
    }
    setvbuf(stdout, NULL, _IONBF, 0);   /* unbuffered: do not lose prints on a kill */
#endif
#if defined(_WIN32) && defined(PS3RECOMP_RSX_VULKAN)
    /* Windows Vulkan builds present through the runtime's Vulkan backend:
     * open its window and draw with the register-file engine (guest programs
     * through glslang, batched recording), as the Linux player does. Without
     * these the backend stays headless on its fixed-function path. An
     * explicit value, including 0, is kept. */
    {
        static const char *const defaults[][2] = {
            {"PS3RECOMP_VK_WINDOW", "1"},
            {"PS3RECOMP_VK_GUEST_PROGRAMS", "1"},
            {"PS3RECOMP_VK_BATCHED_ENGINE", "1"},
            {"PS3RECOMP_VK_MERGE_PASSES", "1"},
            {"PS3RECOMP_VK_DESCRIPTOR_REUSE", "1"},
        };
        for (const auto &d : defaults)
            if (!getenv(d[0])) _putenv_s(d[0], d[1]);
    }
    {
        /* Shader translations and Vulkan pipelines kept on disk between sessions
         * (src/mag_shader_cache.h): the Windows A/B removed about 1.75 s of glslang per map
         * load; the pipeline cache is for drivers that do not keep their own, such as AMD's
         * (docs/ps3recomp-flags.md). */
        const auto make_dir = [](const std::string &dir) {
            std::error_code error;
            std::filesystem::create_directories(dir, error);
            return std::filesystem::is_directory(dir, error);
        };
        const mag::ShaderCacheChoice cache = mag::choose_shader_cache(
            getenv("PS3RECOMP_SPIRV_CACHE"), getenv("MAG_SHADER_CACHE"), getenv("LOCALAPPDATA"), make_dir);
        if (!cache.dir.empty()) _putenv_s("PS3RECOMP_SPIRV_CACHE", cache.dir.c_str());
        printf("[mag] %s\n", cache.why.c_str());
        const mag::ShaderCacheChoice pipelines = mag::choose_pipeline_cache(
            getenv("PS3RECOMP_VK_PIPELINE_CACHE"), getenv("MAG_PIPELINE_CACHE"), getenv("LOCALAPPDATA"), make_dir);
        if (!pipelines.dir.empty()) _putenv_s("PS3RECOMP_VK_PIPELINE_CACHE", pipelines.dir.c_str());
        printf("[mag] %s\n", pipelines.why.c_str());
    }
#endif

    printf("=== ps3recomp game runner ===\n");

    if (!alloc_guest_vm()) {
        fprintf(stderr, "ERROR: could not allocate the guest address space\n");
        return 1;
    }

    /* MAG reserves [0x20000000,0x30000000) for its resource pool. Its
     * EdgeZlib output legitimately uses that range, including the SDK's
     * default GCM labels/control/tables. Select a separate runtime window
     * before ELF/module loading, graphics initialization or guest threads. */
    /* Leave 0x70000000 available for the title's aligned graphics mapping.
     * Particle pointers use bit 30 to distinguish absolute addresses from
     * relative offsets; forcing that mapping up to 0x80000000 breaks the
     * address round trip. This runtime window also stays below local VRAM. */
    ppu_hle_inject_base = 0xB0000000u;

    uint32_t entry = ppu_load_elf(argv[1]);
    if (!entry) {
        fprintf(stderr, "ERROR: could not load %s\n", argv[1]);
        return 1;
    }

#ifdef MAG_V212_ENGINE
    // The ELF is in guest RAM, before extension startup, guest callbacks or PPU dispatch.
#if MAG_PLAYER_RENDER_SCALE_SUPPORTED
    const char* render_scale = getenv("MAG_PLAYER_RENDER_SCALE");
#else
    const char* render_scale = nullptr;  // no adapter (cmake/MagRenderScale.cmake): always 100%
#endif
    mag::apply_edge_smoothing(getenv("MAG_EDGE_SMOOTHING"), render_scale, vm_base, ppu_vm_size);
    mag::install_v212_fov(getenv("MAG_VERTICAL_FOV_DEGREES"));
#endif
#ifdef MAG_V212_WIDE_VIEW
    mag::install_v212_wide(getenv("MAG_WIDE_VIEW"));
#elif defined(MAG_V212_ENGINE) || defined(MAG_V1_ENGINE)
    if (const char* wide = getenv("MAG_WIDE_VIEW"); wide && *wide && strcmp(wide, "0")) {
#ifdef MAG_V1_ENGINE
        fprintf(stderr, "[mag] Wide view ignored on retail v1.0\n");
#else
        fprintf(stderr, "[mag] Wide view unavailable with this lift or presenter\n");
#endif
    }
#endif
    if (auto start = mag_extension()->start) start(argv[1]);
    /* The session performance monitor: the launcher image (EBOOT) is the front end, mage_g the
     * engine. It writes its summary only where the supervisor's MAG_SESSION_DIR says. */
    mag_session_monitor_start(strstr(argv[1], "mage_g") ? "engine" : "launcher");
    /* Every guest PPU thread's name and, on Windows, CPU time for the monitor's minutes. */
    mag_session_guest_probe_start();
    {
        /* The display, for the summary. The pinned runtime presents Vulkan swapchains in FIFO mode
         * and Metal layers with display sync, so presents wait for the display's refresh; MAG sets
         * no frame-rate cap of its own. */
#if defined(__APPLE__) || defined(PS3RECOMP_RSX_VULKAN)
        const int vsync = 1;
#else
        const int vsync = -1;  /* D3D12 and the headless backend: not known here */
#endif
        const char* present_thread = getenv("PS3RECOMP_RSX_PRESENT_THREAD");
        mag_session_set_display(mag_display_refresh_hz(), vsync, present_thread && !strcmp(present_thread, "1"));
    }
    /* A match that stops presenting frames names what each guest thread is inside
     * (src/mag_stall_reporter.h); silent while the game draws. */
    if (strstr(argv[1], "mage_g")) mag_stall_reporter_start();
    derive_vfs_root(argv[1]);
    printf("[boot] VFS root: %s\n", ppu_vfs_root);
    /* The 2.12 branch uses explicit disc/HDD roots; v1 keeps its disc overlay. */
    char sfo[4096];
#ifdef MAG_RETAIL_V212
    mag::V212BootPaths mounts;
    std::string mount_error;
    if (!mag::v212_boot_paths(getenv("PS3_VFS_ROOT"), getenv("PS3_HDD0_ROOT"), mounts, mount_error)) {
        fprintf(stderr, "[mag-2.12] %s\n", mount_error.c_str());
        return 89;
    }
    snprintf(sfo, sizeof(sfo), "%s", mounts.paramsfo.c_str());
    /* Which add-on packs the game will find owned: each one whose licence file is installed
     * (src/v212_addon_packs.h). Logged so a launch shows its entitlements. */
    for (const auto& line : mag::v212_addon_report(mag::v212_addon_status(mounts.hdd_root)))
        fprintf(stderr, "[mag-2.12] %s\n", line.c_str());
#else
    snprintf(sfo, sizeof(sfo), "%s/PS3_GAME/PARAM.SFO", ppu_vfs_root);
#endif
    cellGame_init_from_paramsfo(sfo);

    ppu_recomp_register();   /* lifted function table -> address map */
    ps3_load_prx_modules();  /* this game's lifted system PRX, if it has any */
    ppu_hle_init();          /* firmware import NID -> HLE handlers */
    ppu_sysprx_register();   /* boot-critical CRT */
    mag_register_cache_delete();  /* before cellFs: the first handler of a name is the one called */
    ppu_fs_register();       /* cellFs over the game directory */
    lv2_init_syscalls();     /* the lv2 syscall table */
#ifdef MAG_V212_WWS_FENCE_OBSERVER
    if (mag_v212_wws_fence_observer_init() < 0) return 89;
#endif
#ifdef MAG_V212_GCM_REF_OBSERVER
    if (mag_v212_gcm_ref_observer_init() < 0) return 89;
#endif
#ifdef MAG_V212_LEVEL_CHECK
    /* A level that loads without its ground leaves the player stuck, and the game says nothing:
     * this looks once per match and says so (src/v212_level_check.h). */
    mag_v212_level_check_start();
#endif
#ifdef MAG_V212_POOL_CENSUS_OBSERVER
    /* Lab-only, built with -DMAG_V212_POOL_CENSUS=ON and armed by MAG_V212_POOL_CENSUS=<dir>
     * (docs/v212-pool-census.md). The image is loaded, so its guards can be checked now. */
    if (mag_v212_pool_census_init() < 0) return 89;
#endif

    /* Install the guest-callback hook, then start the frame clock. It no-ops
     * until the title registers its vblank and flip handlers during init. */
    g_ps3_guest_caller = harness_guest_caller;
    /* PS3RECOMP_GCM_INLINE_NO_GPU_WAIT and MAG_NATIVE_CONSUMER default on for
     * every host in mag_apply_runtime_defaults(). */
    cellGcm_native_consumer_init();
    const char* native_consumer = getenv("MAG_NATIVE_CONSUMER");
    if (native_consumer && !strcmp(native_consumer, "1")) {
        g_native_consumer = cellGcm_native_consumer_enabled() != 0;
        fprintf(stderr, "[mag] native consumer wake=%s idle_timeout_ms=4\n",
                g_native_consumer ? "enabled" : "unavailable; timed fallback");
    }
    CreateThread(NULL, 4u * 1024 * 1024, frame_clock, NULL, 0, NULL);

    printf("\n[boot] dispatching entry OPD 0x%08X (stack top 0x%08X)\n\n",
           entry, STACK_TOP);

    /* ppu_run's thread is the guest's main PPU thread: the session monitor reads its CPU time. */
    int rc;
#ifdef __APPLE__
    const char* headless = getenv("PS3RECOMP_METAL_HEADLESS");
    if (!headless || !*headless || *headless == '0') {
        rc = mag_run_with_main_queue([](void* opaque) {
            mag_session_register_thread(MAG_SESSION_THREAD_PPU_MAIN);
            return ppu_run(*static_cast<uint32_t*>(opaque), STACK_TOP);
        }, &entry);
    } else
#endif
    {
        mag_session_register_thread(MAG_SESSION_THREAD_PPU_MAIN);
        rc = ppu_run(entry, STACK_TOP);
    }
    if (auto stop = mag_extension()->stop) stop();
    printf("\n[boot] ppu_run returned %d (entry function unwound)\n", rc);

    /* A title that called sys_process_exit never reaches this line: that path
     * ends in the host exit(). Getting here means the entry function returned
     * instead, so hand back the status the guest published if it published
     * one. Returning a hardcoded 0 would report success for a run that never
     * got anywhere. */
    return g_sys_process_exit_called ? (int)g_sys_process_exit_code : 0;
}
