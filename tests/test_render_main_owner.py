"""The game-side Main worker owner keeps its contract (synthetic, no game files).

`src/render_adapter/mag_render_main_owner.cpp` is built only with the render adapter and nothing
calls it yet, so this test compiles it on its own against stand-ins for the native worker's C ABI
(`mag_render_client_worker_*`) and the host bridge (`mag_render_frontend_*`) that record every call,
and runs one scenario per test.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGES = ROOT / 'src/render_adapter'
SOURCE = BRIDGES / 'mag_render_main_owner.cpp'
NATIVE = ROOT / 'crates/mag-render-native/native'

HARNESS = r'''
#include "mag_render_main_owner.h"
#include <chrono>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

static int enabled = 1;
static std::mutex log_mutex;
static std::vector<std::string> calls;
static void note(std::string call) { std::lock_guard lock(log_mutex); calls.push_back(std::move(call)); }
static std::vector<std::string> log_copy() { std::lock_guard lock(log_mutex); return calls; }
static void clear_log() { std::lock_guard lock(log_mutex); calls.clear(); }

static int borrow_owner_status = 0, retain_status = 0, create_status = 0, image_status = 0;
static int reserve_status = 0, commit_status = 0, decline_status = 0, abandon_status = 0;
static std::deque<int> close_statuses;
static uint64_t next_native = 100;
static std::mutex receipts_mutex;
static std::deque<MagRenderClientReceipt> published;
static uint64_t pending = 0;
static bool defer_until_poll = false;
static std::thread::id taker;
static MagRenderMainOwner* early_drain = nullptr;
static std::vector<MagRenderPacketImageRequirement> last_requirements;
static std::vector<MagRenderPacketImageBinding> last_bindings;
static int owner_userdata;

static void publish(uint64_t ticket, uint32_t flags, uint64_t draws, int32_t status = 0) {
    MagRenderClientReceipt r{};
    r.abi_version = 1; r.struct_size = sizeof r; r.status = status; r.flags = flags; r.ticket = ticket; r.draws = draws;
    std::lock_guard lock(receipts_mutex);
    published.push_back(r);
}
static int retain(void* user, uint64_t life) {
    note("retain:" + std::to_string(life));
    return user == &owner_userdata ? retain_status : -1;
}
static void release(void*, uint64_t life) { note("release:" + std::to_string(life)); }
static int try_begin(void*, uint64_t) { return 0; }
static void end(void*, uint64_t) {}

extern "C" {
uint32_t mag_render_adapter_enabled(void) { return enabled; }
void mag_render_adapter_enable(void) { enabled = 1; }
int mag_render_frontend_borrow_owner_v2(MagRenderHostOwnerV2* out) {
    note("borrow-owner");
    if (!out || out->abi_version != 2 || out->struct_size != sizeof *out) return -1;
    if (borrow_owner_status) return borrow_owner_status;
    out->base.abi_version = 1; out->base.struct_size = sizeof out->base; out->base.backend = MAG_RENDER_HOST_VULKAN;
    out->base.lifetime = 7; out->base.userdata = &owner_userdata;
    out->base.retain = retain; out->base.release = release; out->base.try_begin = try_begin; out->base.end = end;
    return 0;
}
int mag_render_frontend_borrow_image(uint64_t life, uint32_t surface, MagRenderHostImage* out) {
    note("image:" + std::to_string(surface));
    if (!out || out->abi_version != MAG_RENDER_HOST_IMAGE_ABI || out->struct_size != sizeof *out || life != 7) return -1;
    if (image_status) return image_status;
    out->owner_lifetime = life; out->resource_id = surface; out->resource_generation = 1000 + surface;
    return 0;
}
int mag_render_frontend_validate_image_planes(void*, uint64_t, uint64_t, uint64_t, uint32_t) { return 0; }
int mag_render_client_worker_create_scene_v2(const MagRenderHostOwnerV2* owner, uint32_t draws, uint64_t bytes,
                                             uint64_t* out) {
    note("create:" + std::to_string(draws) + ":" + std::to_string(bytes));
    *out = 0;
    if (!owner || owner->base.lifetime != 7) return -1;
    if (create_status) return create_status;
    *out = 42;
    return 0;
}
static int reserved(MagRenderClientReceipt* out) {
    if (reserve_status) return reserve_status;
    out->ticket = ++next_native;
    return 0;
}
int mag_render_client_worker_reserve_position(uint64_t worker, MagRenderClientReceipt* out) {
    note("reserve:" + std::to_string(worker));
    return reserved(out);
}
int mag_render_client_worker_reserve_position_imported(uint64_t worker, const MagRenderPacketImageRequirement* r,
                                                       uint32_t count, const MagRenderPacketImageBinding* b,
                                                       uint32_t bindings, MagRenderClientReceipt* out) {
    note("reserve-imported:" + std::to_string(worker) + ":" + std::to_string(count));
    if (count != bindings || !count) return -1;
    last_requirements.assign(r, r + count);
    last_bindings.assign(b, b + bindings);
    return reserved(out);
}
int mag_render_client_worker_submit_scene_subgraph_imported_v3_at(uint64_t worker, const MagRenderScenePacketV3Desc*,
                                                                  const MagRenderPacketImageRequirement*, uint32_t count,
                                                                  const MagRenderPacketImageBinding*, uint32_t bindings,
                                                                  uint64_t ticket, MagRenderClientReceipt* out) {
    note("commit:" + std::to_string(ticket) + ":" + std::to_string(count) + ":" + std::to_string(bindings));
    if (worker != 42) return -3;
    out->ticket = ticket;
    if (!commit_status && defer_until_poll) pending = ticket;
    else if (!commit_status) publish(ticket, MAG_RENDER_CLIENT_TERMINAL, 3);
    return commit_status;
}
int mag_render_client_worker_submit_scene_subgraph_imported_v5_at(uint64_t worker, const MagRenderScenePacketV5Desc* p,
                                                                  const MagRenderPacketImageRequirement*, uint32_t count,
                                                                  const MagRenderPacketImageBinding*, uint32_t bindings,
                                                                  uint64_t ticket, MagRenderClientReceipt* out) {
    note("commit5:" + std::to_string(ticket) + ":" + std::to_string(count) + ":" + std::to_string(bindings) + ":" +
         std::to_string(p->step_count));
    if (worker != 42) return -3;
    out->ticket = ticket;
    if (!commit_status) publish(ticket, MAG_RENDER_CLIENT_TERMINAL, 3);
    return commit_status;
}
int mag_render_client_worker_decline_position(uint64_t, uint64_t ticket) {
    note("decline:" + std::to_string(ticket));
    if (!decline_status) publish(ticket, MAG_RENDER_CLIENT_TERMINAL | MAG_RENDER_CLIENT_DECLINED, 0);
    if (early_drain) early_drain->drain_receipts();
    return decline_status;
}
int mag_render_client_worker_abandon_position(uint64_t, uint64_t ticket) {
    note("abandon:" + std::to_string(ticket));
    return abandon_status;
}
int mag_render_client_worker_take_receipt(uint64_t worker, MagRenderClientReceipt* out) {
    if (worker != 42) return -3;
    std::lock_guard lock(receipts_mutex);
    if (published.empty()) return -4;
    *out = published.front();
    published.pop_front();
    taker = std::this_thread::get_id();
    note("take:" + std::to_string(out->ticket));
    return 0;
}
int mag_render_client_worker_poll(uint64_t worker, MagRenderClientReceipt* out) {
    if (!pending) return -4;
    note("poll:" + std::to_string(pending));
    publish(pending, MAG_RENDER_CLIENT_TERMINAL, 3);
    pending = 0;
    return mag_render_client_worker_take_receipt(worker, out);
}
int mag_render_client_worker_close(uint64_t worker) {
    note("close:" + std::to_string(worker));
    if (pending) return -4;
    if (close_statuses.empty()) return 0;
    const int status = close_statuses.front();
    close_statuses.pop_front();
    return status;
}
}

static int failures = 0;
#define CHECK(x) do { if (!(x)) { std::printf("failed: %s (line %d)\n", #x, __LINE__); ++failures; } } while (0)
using S = MagRenderMainStatus;
static bool is(MagRenderMainOutcome o, S status, int32_t detail = 0) { return o.status == status && o.detail == detail; }
static bool logged(std::initializer_list<const char*> expected) {
    const auto log = log_copy();
    bool same = log.size() == expected.size();
    size_t i = 0;
    for (const char* e : expected) same = same && log[i++] == e;
    if (!same) {
        std::printf("log:");
        for (const auto& c : log) std::printf(" %s", c.c_str());
        std::printf("\n");
    }
    return same;
}
static MagRenderScenePacketV3Desc packet{};
static const MagRenderMainImport kImports[2] = {{0, 1, 0x51, 5, 0}, {1, 2, 0x52, 6, 0}};
static void created(MagRenderMainOwner& owner) {
    CHECK(is(owner.create(9, 64, 1 << 20), S::Ok));
    clear_log();
}

static void switch_off() {
    enabled = 0;
    MagRenderMainOwner owner;
    uint64_t ticket = 77;
    MagRenderMainCompletion facts[4];
    CHECK(is(owner.create(9, 64, 1 << 20), S::SwitchOff));
    CHECK(is(owner.reserve(kImports, 2, &ticket), S::SwitchOff));
    CHECK(is(owner.commit(1, &packet), S::SwitchOff));
    CHECK(is(owner.decline(1), S::SwitchOff));
    CHECK(is(owner.abandon(1), S::SwitchOff));
    CHECK(is(owner.start_receipt_thread(100), S::SwitchOff));
    CHECK(owner.drain_receipts() == 0);
    CHECK(owner.take_completions(facts, 4) == 0);
    CHECK(is(owner.vm_end(), S::SwitchOff));
    CHECK(ticket == 77);
    const auto stats = owner.stats();
    CHECK(!stats.created && !stats.ended && !stats.creates && !stats.vm_ends);
    CHECK(logged({}));
}

static void create_failures() {
    MagRenderMainOwner owner;
    uint64_t ticket = 0;
    CHECK(is(owner.reserve(nullptr, 0, &ticket), S::NotCreated));
    CHECK(is(owner.create(9, 0, 1 << 20), S::Invalid));
    borrow_owner_status = -2;
    CHECK(is(owner.create(9, 64, 1 << 20), S::BorrowOwnerFailed, -2));
    CHECK(logged({"borrow-owner"}));
    borrow_owner_status = 0; retain_status = -3; clear_log();
    CHECK(is(owner.create(9, 64, 1 << 20), S::RetainOwnerFailed, -3));
    CHECK(logged({"borrow-owner", "retain:7"}));
    retain_status = 0; create_status = -5; clear_log();
    CHECK(is(owner.create(9, 64, 1 << 20), S::CreateFailed, -5));
    CHECK(logged({"borrow-owner", "retain:7", "create:64:1048576", "release:7"}));
    create_status = 0; clear_log();
    CHECK(is(owner.create(9, 64, 1 << 20), S::Ok));
    CHECK(is(owner.create(9, 64, 1 << 20), S::AlreadyCreated));
    CHECK(logged({"borrow-owner", "retain:7", "create:64:1048576"}));
    const auto stats = owner.stats();
    CHECK(stats.created && stats.vm == 9 && stats.worker == 42 && stats.creates == 1);
    CHECK(stats.owner_borrow_failed == 1 && stats.owner_retain_failed == 1 && stats.create_failed == 1);
}

static void single_use() {
    MagRenderMainOwner owner;
    created(owner);
    uint64_t t1 = 0, t2 = 0, t3 = 0, t4 = 0, t5 = 0;
    MagRenderClientReceipt receipt{};
    CHECK(is(owner.reserve(kImports, 2, &t1, &receipt), S::Ok));
    CHECK(t1 && receipt.ticket == 101);
    CHECK(logged({"image:5", "image:6", "reserve-imported:42:2"}));
    CHECK(last_requirements.size() == 2 && last_requirements[1].image == 1 &&
          last_requirements[1].required_initialized_planes == 2 && last_requirements[1].source_key == 0x52);
    CHECK(last_bindings.size() == 2 && last_bindings[0].source_key == 0x51 && last_bindings[0].host.resource_id == 5 &&
          last_bindings[0].host.resource_generation == 1005 &&
          last_bindings[0].validate_planes == mag_render_frontend_validate_image_planes);
    // Invalid arguments leave the ticket usable.
    CHECK(is(owner.commit(t1, nullptr), S::Invalid));
    CHECK(is(owner.commit(0, &packet), S::Invalid));
    clear_log();
    CHECK(is(owner.commit(t1, &packet), S::Ok));
    CHECK(logged({"commit:101:2:2"}));
    // Each ticket is used once: a second use never reaches the worker.
    clear_log();
    CHECK(is(owner.commit(t1, &packet), S::UnknownTicket));
    CHECK(is(owner.decline(t1), S::UnknownTicket));
    CHECK(is(owner.abandon(t1), S::UnknownTicket));
    CHECK(is(owner.commit(12345, &packet), S::UnknownTicket));
    CHECK(logged({}));
    CHECK(is(owner.reserve(nullptr, 0, &t2), S::Ok));
    CHECK(is(owner.decline(t2), S::Ok));
    CHECK(is(owner.decline(t2), S::UnknownTicket));
    CHECK(is(owner.commit(t2, &packet), S::UnknownTicket));
    CHECK(is(owner.reserve(nullptr, 0, &t3), S::Ok));
    CHECK(is(owner.abandon(t3), S::Ok));
    CHECK(is(owner.abandon(t3), S::UnknownTicket));
    CHECK(is(owner.commit(t3, &packet), S::UnknownTicket));
    CHECK(logged({"reserve:42", "decline:102", "reserve:42", "abandon:103"}));
    // A definite commit refusal declines the position.
    CHECK(is(owner.reserve(kImports, 1, &t4), S::Ok));
    commit_status = -5; clear_log();
    CHECK(is(owner.commit(t4, &packet), S::Refused, -5));
    CHECK(logged({"commit:104:1:1", "decline:104"}));
    CHECK(is(owner.decline(t4), S::UnknownTicket));
    commit_status = 0;
    // An image that cannot be borrowed reserves nothing.
    image_status = -3; clear_log();
    CHECK(is(owner.reserve(kImports, 2, &t5), S::BorrowImageFailed, -3));
    CHECK(t5 == 0);
    CHECK(logged({"image:5"}));
    image_status = 0;
    // A definite reservation refusal.
    reserve_status = -4;
    CHECK(is(owner.reserve(nullptr, 0, &t5), S::Refused, -4));
    reserve_status = 0;
    // Receipts become completion facts; one GPU failure and one unknown ticket.
    publish(104, MAG_RENDER_CLIENT_TERMINAL | MAG_RENDER_CLIENT_FAILED, 0, -6);
    publish(999, MAG_RENDER_CLIENT_TERMINAL, 1);
    CHECK(owner.drain_receipts() == 5);
    CHECK(owner.drain_receipts() == 0);
    MagRenderMainCompletion facts[8]{};
    CHECK(owner.take_completions(facts, 8) == 5);
    CHECK(facts[0].ticket == t1 && facts[0].native_ticket == 101 && facts[0].gpu_ok && !facts[0].declined &&
          facts[0].draws == 3);
    CHECK(facts[1].ticket == t2 && !facts[1].gpu_ok && facts[1].declined && facts[1].draws == 0);
    CHECK(facts[2].ticket == t4 && facts[2].declined);
    CHECK(facts[3].ticket == 0 && facts[3].native_ticket == 104 && !facts[3].gpu_ok && facts[3].status == -6);
    CHECK(facts[4].ticket == 0 && facts[4].native_ticket == 999);
    CHECK(owner.take_completions(facts, 8) == 0);
    const auto stats = owner.stats();
    CHECK(stats.reserves == 4 && stats.reserve_refused == 1 && stats.image_borrow_failed == 1);
    CHECK(stats.commits == 1 && stats.commit_refused == 1 && stats.commit_declines == 1);
    CHECK(stats.declines == 1 && stats.abandons == 1 && stats.unknown_tickets == 9);
    CHECK(stats.receipts == 5 && stats.gpu_completed == 2 && stats.terminal_declines == 2 && stats.gpu_failed == 1 && stats.unmatched_receipts == 2);
    CHECK(!stats.latched && stats.indeterminate == 0);
}

static void early_decline() {
    MagRenderMainOwner owner;
    created(owner);
    uint64_t ticket = 0;
    CHECK(is(owner.reserve(nullptr, 0, &ticket), S::Ok));
    // Drain while the worker call is still on the stack.
    early_drain = &owner;
    CHECK(is(owner.decline(ticket), S::Ok));
    early_drain = nullptr;
    MagRenderMainCompletion fact{};
    CHECK(owner.take_completions(&fact, 1) == 1);
    CHECK(fact.ticket == ticket && fact.declined && !fact.gpu_ok && fact.draws == 0);
    const auto stats = owner.stats();
    CHECK(stats.terminal_declines == 1 && stats.gpu_completed == 0 && stats.gpu_failed == 0);
}

static void latch() {
    MagRenderMainOwner owner;
    created(owner);
    uint64_t t1 = 0, t2 = 0, t3 = 0;
    CHECK(is(owner.reserve(nullptr, 0, &t1), S::Ok));
    CHECK(is(owner.reserve(nullptr, 0, &t2), S::Ok));
    commit_status = 1; clear_log();
    MagRenderClientReceipt receipt{};
    CHECK(is(owner.commit(t1, &packet, &receipt), S::Indeterminate, 1));
    // Indeterminate: never declined, retried or replayed.
    CHECK(logged({"commit:101:0:0"}));
    commit_status = 0; clear_log();
    CHECK(is(owner.commit(t1, &packet), S::Latched, 1));
    CHECK(is(owner.commit(t2, &packet), S::Latched, 1));
    CHECK(is(owner.reserve(nullptr, 0, &t3), S::Latched, 1));
    CHECK(is(owner.start_receipt_thread(100), S::Ok));
    owner.stop_receipt_thread();
    CHECK(t3 == 0);
    CHECK(logged({}));
    // Releases still run while latched; t2 was not used by the refused commit.
    CHECK(is(owner.decline(t2), S::Ok));
    CHECK(logged({"decline:102"}));
    auto stats = owner.stats();
    CHECK(stats.latched && stats.latched_status == 1 && stats.indeterminate == 1 && stats.latched_refusals == 3);
    // An indeterminate reservation latches too.
    MagRenderMainOwner second;
    created(second);
    reserve_status = 3;
    CHECK(is(second.reserve(nullptr, 0, &t3), S::Indeterminate, 3));
    reserve_status = 0;
    CHECK(is(second.reserve(nullptr, 0, &t3), S::Latched, 3));
    CHECK(logged({"reserve:42"}));
    CHECK(is(second.vm_end(), S::Ok));
    CHECK(is(owner.vm_end(), S::Ok));
}

static void vm_end_order() {
    MagRenderMainOwner owner;
    created(owner);
    uint64_t t1 = 0, t2 = 0, t3 = 0;
    CHECK(is(owner.reserve(nullptr, 0, &t1), S::Ok));
    CHECK(is(owner.commit(t1, &packet), S::Ok));
    CHECK(is(owner.reserve(kImports, 1, &t2), S::Ok));
    CHECK(is(owner.reserve(nullptr, 0, &t3), S::Ok));
    close_statuses = {-4};
    clear_log();
    // Results still pending: close is refused, the owner stays held.
    CHECK(is(owner.vm_end(0), S::CloseFailed, -4));
    CHECK(logged({"abandon:102", "abandon:103", "take:101", "close:42"}));
    CHECK(is(owner.reserve(nullptr, 0, &t1), S::Ended));
    CHECK(is(owner.decline(t2), S::UnknownTicket));
    clear_log();
    CHECK(is(owner.vm_end(0), S::Ok));
    CHECK(logged({"close:42", "release:7"}));
    clear_log();
    CHECK(is(owner.vm_end(0), S::Ended));
    CHECK(is(owner.create(9, 64, 1 << 20), S::Ended));
    CHECK(owner.drain_receipts() == 0);
    CHECK(logged({}));
    const auto stats = owner.stats();
    CHECK(stats.ended && !stats.created && stats.abandons == 2 && stats.close_failed == 1 && stats.closes == 1);
    CHECK(stats.owner_released == 1 && stats.vm_ends == 1 && stats.receipts == 1 && stats.gpu_completed == 1);
    // A busy close is retried with drains within the wait budget.
    MagRenderMainOwner waited;
    created(waited);
    close_statuses = {-4, -4};
    CHECK(is(waited.vm_end(1000), S::Ok));
    CHECK(logged({"close:42", "close:42", "close:42", "release:7"}));
    // An owner never created ends without touching the worker or the host.
    MagRenderMainOwner idle;
    clear_log();
    CHECK(is(idle.vm_end(), S::Ok));
    CHECK(is(idle.vm_end(), S::Ended));
    CHECK(logged({}));
}

static void generations() {
    MagRenderMainOwner owner;
    CHECK(owner.host_lifetime() == 0);
    created(owner);
    CHECK(owner.host_lifetime() == 7);
    // Images borrowed at the generations the caller resolved them at are reserved.
    uint64_t t1 = 0, t2 = 0, t3 = 0;
    const uint64_t same[2] = {1005, 1006}, moved[2] = {1005, 999}, unchecked[2] = {0, 1006};
    CHECK(is(owner.reserve(kImports, 2, &t1, nullptr, same), S::Ok));
    CHECK(logged({"image:5", "image:6", "reserve-imported:42:2"}));
    // A surface found at another generation is not the one resolved: nothing is reserved.
    clear_log();
    CHECK(is(owner.reserve(kImports, 2, &t2, nullptr, moved), S::BorrowImageFailed, -3));
    CHECK(t2 == 0 && logged({"image:5", "image:6"}));
    CHECK(owner.stats().image_borrow_failed == 1);
    // A zero generation is not checked.
    clear_log();
    CHECK(is(owner.reserve(kImports, 2, &t3, nullptr, unchecked), S::Ok));
    CHECK(logged({"image:5", "image:6", "reserve-imported:42:2"}));
    CHECK(is(owner.abandon(t1), S::Ok) && is(owner.abandon(t3), S::Ok));
    CHECK(is(owner.vm_end(), S::Ok));
    CHECK(owner.host_lifetime() == 0);
}

static void abi5() {
    MagRenderMainOwner owner;
    created(owner);
    MagRenderScenePacketV5Desc stepped{};
    stepped.abi_version = 5;
    stepped.step_count = 2;
    uint64_t t1 = 0, t2 = 0;
    CHECK(is(owner.commit_v5(1, nullptr), S::Invalid));
    // An ABI5 packet commits through the worker's ABI5 entry, with the reservation's imports.
    CHECK(is(owner.reserve(kImports, 2, &t1), S::Ok));
    clear_log();
    CHECK(is(owner.commit_v5(t1, &stepped), S::Ok));
    CHECK(logged({"commit5:101:2:2:2"}));
    CHECK(is(owner.commit_v5(t1, &stepped), S::UnknownTicket));
    CHECK(is(owner.commit(t1, &packet), S::UnknownTicket));
    // A definite refusal declines the position, as for ABI3.
    CHECK(is(owner.reserve(nullptr, 0, &t2), S::Ok));
    commit_status = -2; clear_log();
    CHECK(is(owner.commit_v5(t2, &stepped), S::Refused, -2));
    CHECK(logged({"commit5:102:0:0:2", "decline:102"}));
    commit_status = 0;
    const auto stats = owner.stats();
    CHECK(stats.commits == 1 && stats.commit_refused == 1 && stats.commit_declines == 1);
    CHECK(is(owner.vm_end(), S::Ok));
}

static void last_submission() {
    MagRenderMainOwner owner;
    created(owner);
    defer_until_poll = true;
    uint64_t ticket = 0;
    CHECK(is(owner.reserve(nullptr, 0, &ticket), S::Ok));
    CHECK(is(owner.commit(ticket, &packet), S::Ok));
    CHECK(owner.drain_receipts() == 0);
    clear_log();
    CHECK(is(owner.vm_end(0), S::Ok));
    CHECK(logged({"poll:101", "take:101", "close:42", "release:7"}));
    MagRenderMainCompletion fact{};
    CHECK(owner.take_completions(&fact, 1) == 1);
    CHECK(fact.ticket == ticket && fact.gpu_ok);
}

static void receipt_thread() {
    defer_until_poll = true;
    MagRenderMainOwner owner;
    created(owner);
    CHECK(is(owner.start_receipt_thread(200), S::Ok));
    CHECK(is(owner.start_receipt_thread(200), S::Invalid));
    uint64_t ticket = 0;
    CHECK(is(owner.reserve(nullptr, 0, &ticket), S::Ok));
    CHECK(is(owner.commit(ticket, &packet), S::Ok));
    MagRenderMainCompletion fact{};
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (!owner.take_completions(&fact, 1) && std::chrono::steady_clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    CHECK(fact.ticket == ticket && fact.gpu_ok);
    CHECK(taker != std::thread::id() && taker != std::this_thread::get_id());
    CHECK(is(owner.vm_end(), S::Ok));
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const std::string scenario = argv[1];
    if (scenario == "switch_off") switch_off();
    else if (scenario == "create_failures") create_failures();
    else if (scenario == "single_use") single_use();
    else if (scenario == "early_decline") early_decline();
    else if (scenario == "latch") latch();
    else if (scenario == "vm_end_order") vm_end_order();
    else if (scenario == "last_submission") last_submission();
    else if (scenario == "receipt_thread") receipt_thread();
    else if (scenario == "generations") generations();
    else if (scenario == "abi5") abi5();
    else return 2;
    if (failures) return 1;
    std::printf("ok\n");
    return 0;
}
'''


@unittest.skipUnless(shutil.which('c++'), 'needs a C++ compiler')
class MainOwner(unittest.TestCase):
    binary = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='mag-main-owner-'))
        harness = cls.tmp / 'harness.cpp'
        harness.write_text(HARNESS)
        cls.binary = cls.tmp / 'harness'
        subprocess.run(['c++', '-std=c++20', '-Wall', '-Wextra', '-pthread', f'-I{ROOT / "src"}',
                        f'-I{NATIVE}', f'-I{BRIDGES}', str(harness), str(SOURCE), '-o', str(cls.binary)],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_scenario(self, name):
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, 'ok\n')

    def test_switch_off_does_nothing(self):
        self.run_scenario('switch_off')

    def test_create_reports_the_exact_failure(self):
        self.run_scenario('create_failures')

    def test_decline_is_visible_before_the_worker_returns(self):
        self.run_scenario('early_decline')

    def test_each_ticket_is_used_once(self):
        self.run_scenario('single_use')

    def test_an_indeterminate_result_is_latched_and_never_retried(self):
        self.run_scenario('latch')

    def test_vm_end_order_and_repeat(self):
        self.run_scenario('vm_end_order')

    def test_shutdown_polls_the_last_submission_before_closing(self):
        self.run_scenario('last_submission')

    def test_receipts_drain_on_the_helper_thread(self):
        self.run_scenario('receipt_thread')

    def test_a_reservation_refuses_a_surface_at_another_generation(self):
        self.run_scenario('generations')

    def test_an_abi5_packet_commits_through_the_abi5_entry(self):
        self.run_scenario('abi5')


if __name__ == '__main__':
    unittest.main()
