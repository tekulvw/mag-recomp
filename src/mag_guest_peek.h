#pragma once
// Read-only copies of guest memory from a host thread, for observers that run beside the guest.
// The guest may free or protect the memory at any time, so the copy goes through the operating
// system and fails instead of faulting. Nothing here writes guest memory or stops the guest.
#include <cstddef>
#include <cstdint>
#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#elif defined(__APPLE__)
#include <mach/mach.h>
#include <mach/mach_vm.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <mutex>
#include <sys/uio.h>
#include <unistd.h>
#endif

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
}

namespace mag {
// Copies host memory that may be unmapped or protected without faulting.
inline bool safe_copy(const uint8_t* src, void* dst, size_t n) {
#if defined(_WIN32)
    SIZE_T got = 0;
    return ReadProcessMemory(GetCurrentProcess(), src, dst, n, &got) && got == n;
#elif defined(__APPLE__)
    mach_vm_size_t got = 0;
    return mach_vm_read_overwrite(mach_task_self(), mach_vm_address_t(reinterpret_cast<uintptr_t>(src)),
        mach_vm_size_t(n), mach_vm_address_t(reinterpret_cast<uintptr_t>(dst)), &got) == KERN_SUCCESS && got == n;
#else
    iovec local{dst, n}, remote{const_cast<uint8_t*>(src), n};
    const ssize_t got = process_vm_readv(getpid(), &local, 1, &remote, 1, 0);
    if (got == ssize_t(n)) return true;
    if (got >= 0 || (errno != ENOSYS && errno != EPERM)) return false;
    // Sandboxes may refuse process_vm_readv; the kernel still reports EFAULT for a pipe write
    // from unreadable memory instead of faulting. One pipe for the process, one copy at a time.
    static std::mutex one_at_a_time;
    std::lock_guard<std::mutex> lock(one_at_a_time);
    static int pipes[2] = {-1, -1};
    static bool opened = pipe(pipes) == 0 && fcntl(pipes[0], F_SETFL, O_NONBLOCK) == 0 &&
        fcntl(pipes[1], F_SETFL, O_NONBLOCK) == 0;
    if (!opened) return false;
    for (size_t done = 0; done < n;) {
        const size_t chunk = n - done < 4096 ? n - done : 4096;
        if (write(pipes[1], src + done, chunk) != ssize_t(chunk)) return false;
        if (read(pipes[0], static_cast<uint8_t*>(dst) + done, chunk) != ssize_t(chunk)) return false;
        done += chunk;
    }
    return true;
#endif
}

// Copies n guest bytes at ea; false, without faulting, when they are not readable.
inline bool guest_peek(uint32_t ea, void* dst, uint32_t n) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base || !n || ea >= end || n > end - ea) return false;
    return safe_copy(vm_base + ea, dst, n);
}
}  // namespace mag
