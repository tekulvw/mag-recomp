/* Synthetic check of the 2.12 WWS job I/O capture (src/mag_jobio_wws.cpp) against a stand-in
 * native job manager and recorder. Manufactured contexts and modules only; no title data.
 * argv[1]: "inert" (no capture variables), "lifted" (capture variables without native policy
 * modules), "record" (MAG_JOB_IO_DIR/MODULES/COUNT/SKIP set by the test), "arm" (with an arm file),
 * "halt" (a recorded job that halts). */
#include "mag_extension.h"
#include "spu_context.h"
#include "spurs_native_pm.h"
#include "diagnostics/job_io_recorder.h"

#include <csetjmp>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

static int failures;
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) { std::printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #cond); ++failures; }   \
    } while (0)

/* ---- stand-in runtime ------------------------------------------------------------------- */
static spurs_native_pm_payload_fn hook_fn;
static int previous_calls, job_runs, halts;
static bool job_halts;
static std::jmp_buf halt_bracket;
static spu_context* recording;
static uint32_t recording_tag, recording_pc;
static unsigned recorder_files;
static std::string recorder_dir;
static const spurs_native_services* table_seen_in_job;

extern "C" {
void* ps3_jobio_active;
int ps3_jobio_begin(spu_context* c, uint32_t tag, const char* directory) {
    if (ps3_jobio_active) return 2;
    recording = c; recording_tag = tag; recording_pc = static_cast<uint32_t>(c->pc); recorder_dir = directory;
    ps3_jobio_active = c;
    return 0;
}
void ps3_jobio_event(spu_context*, uint32_t, uint32_t, uint32_t, uint64_t, uint32_t, const uint8_t*, uint32_t) {}
int ps3_jobio_end(spu_context* c) {
    if (ps3_jobio_active != c) return -1;
    ps3_jobio_active = nullptr;
    /* the recorder's header: magic, version, tag, entry pc, LS bytes, register bytes, truncated, events */
    char name[64];
    std::snprintf(name, sizeof name, "/job-%04u.jobio", recorder_files);
    std::FILE* f = std::fopen((recorder_dir + name).c_str(), "wb");
    if (!f) return -1;
    const uint32_t head[8] = {0x4A4F4249u, 1, recording_tag, recording_pc, 0x40000, 0x800, 0, 0};
    std::fwrite(head, sizeof head, 1, f);
    std::fclose(f);
    ++recorder_files;
    return 0;
}
void spu_halt(spu_context*) { ++halts; std::longjmp(halt_bracket, 1); }
void spurs_native_pm_set_payload_hook(spurs_native_pm_payload_fn fn) { hook_fn = fn; }
spurs_native_pm_payload_fn spurs_native_pm_payload_hook(void) { return hook_fn; }

/* The job: two service calls (get-buffer, finish) through the installed table, then a store. */
static int job(spu_context* c) {
    ++job_runs;
    table_seen_in_job = c->native_services;
    for (unsigned w = 0; w < 4; ++w) c->gpr[4]._u32[w] = 7;
    c->gpr[5] = spu_make_preferred_u32(2);
    c->native_services->slot[1](c);
    c->native_services->slot[5](c);
    c->ls[0x6000] = 0xAB;
    if (job_halts) return SPURS_NATIVE_PM_JOB_HALTED;
    c->pc = SPURS_NATIVE_PM_JOB_RETURN_LS;
    return 0;
}
int spurs_native_pm_enter_job(spu_context* c, uint32_t entry, uint32_t stack, uint32_t stack_bytes, uint32_t context,
                              uint32_t arg) {
    c->gpr[0] = spu_make_preferred_u32(SPURS_NATIVE_PM_JOB_RETURN_LS);
    c->gpr[1] = spu_make_preferred_u32(stack);
    c->gpr[1]._u32[1] = stack_bytes;
    for (unsigned w = 0; w < 4; ++w) c->gpr[3]._u32[w] = context;
    c->gpr[4] = spu_make_preferred_u32(arg);
    if (hook_fn && hook_fn(c, entry)) return 0;
    c->pc = entry;
    return job(c);
}
}

static int svc_get_buffer(spu_context* c) {
    c->gpr[3]._u32[0] = 0x11; c->gpr[3]._u32[1] = c->gpr[4]._u32[0]; c->gpr[3]._u32[2] = c->gpr[5]._u32[0]; c->gpr[3]._u32[3] = 0x44;
    return SPURS_NATIVE_SERVICE_RETURN;
}
static int svc_finish(spu_context* c) {
    c->gpr[3] = spu_make_preferred_u32(0xFFFFFFFFu);
    return SPURS_NATIVE_SERVICE_RETURN;
}
static const spurs_native_services services = {{nullptr, svc_get_buffer, nullptr, nullptr, nullptr, svc_finish}};

static int previous_hook(spu_context*, uint32_t entry) { ++previous_calls; return entry == 0x7000 ? 1 : 0; }

/* ---- helpers ------------------------------------------------------------------------------ */
constexpr uint32_t kModuleA = 0x01000000, kModuleB = 0x02000000, kOther = 0x03000000;
constexpr uint32_t kEntry = 0x5000, kStack = 0x3F990, kStackBytes = 0x1980, kContext = 0x1330;

static std::unique_ptr<spu_context> context_for(uint32_t module) {
    auto c = std::make_unique<spu_context>();
    std::memset(c.get(), 0, sizeof *c);
    c->ls = c->ls_store;
    c->resident_code[0].lsa = 0x4000;
    c->resident_code[0].size = 0x10000;
    c->resident_code[0].source_ea = module;
    c->resident_code[0].image_id = 9;
    c->native_services = &services;
    c->pc = 0x1234;   /* the manager's own pc: the recording must not carry it */
    return c;
}

/* One job of `module` as the native job manager enters it; returns enter_job's result. */
static int run_job(uint32_t module, uint32_t entry = kEntry) {
    auto c = context_for(module);
    return spurs_native_pm_enter_job(c.get(), entry, kStack, kStackBytes, kContext, 0);
}

static std::string slurp(const std::string& path) {
    std::FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) return {};
    std::string s;
    char buf[4096];
    for (std::size_t n; (n = std::fread(buf, 1, sizeof buf, f)) > 0;) s.append(buf, n);
    std::fclose(f);
    return s;
}

static void start() {
    hook_fn = previous_hook;   /* as native Edge geometry installs its hook from a static constructor */
    if (mag_extension()->start) mag_extension()->start("mage_g.elf");
}

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "";
    const char* dir = std::getenv("MAG_JOB_IO_DIR");
    if (mode == "inert" || mode == "lifted") {
        CHECK(mode == "lifted" || mag_extension()->start == nullptr);
        start();
        CHECK(hook_fn == previous_hook);
        CHECK(run_job(kModuleA) == 0 && job_runs == 1 && previous_calls == 1 && recorder_files == 0);
    } else if (mode == "record") {
        start();
        CHECK(hook_fn != previous_hook && hook_fn != nullptr);
        /* not listed: the previous hook decides, and may take the job */
        CHECK(run_job(kOther) == 0 && previous_calls == 1 && job_runs == 1);
        CHECK(run_job(kOther, 0x7000) == 0 && previous_calls == 2 && job_runs == 1);
        /* an entry outside every resident region is not listed either */
        CHECK(run_job(kModuleA, 0x3000) == 0 && previous_calls == 3 && recorder_files == 0);
        /* MAG_JOB_IO_SKIP=1: the first listed job passes */
        CHECK(run_job(kModuleA) == 0 && previous_calls == 4 && recorder_files == 0 && job_runs == 3);
        /* the next two of module A are recorded (MAG_JOB_IO_COUNT=2), then no more of A */
        CHECK(run_job(kModuleA) == 0 && recorder_files == 1);
        CHECK(table_seen_in_job != &services && table_seen_in_job != nullptr);   /* the logging table */
        for (int i = 0; i < 2; ++i) CHECK(run_job(kModuleA) == 0);
        CHECK(recorder_files == 2 && job_runs == 6 && previous_calls == 5);
        CHECK(recording_tag == kModuleA && recording_pc == kEntry);
        CHECK(table_seen_in_job == &services);   /* the last, unrecorded job saw the manager's table */
        /* module B: recorded twice */
        CHECK(run_job(kModuleB) == 0 && run_job(kModuleB) == 0 && recorder_files == 4 && recording_tag == kModuleB);
        CHECK(ps3_jobio_active == nullptr);
        const std::string side = slurp(std::string(dir) + "/job-0000.services.json");
        CHECK(side.find("\"recording\":\"job-0000.jobio\"") != std::string::npos);
        CHECK(side.find("\"module_ea\":16777216,\"entry\":20480") != std::string::npos);
        CHECK(side.find("{\"slot\":1,\"rc\":0,\"in\":[[4912,4912,4912,4912],[7,7,7,7],[2,0,0,0],[0,0,0,0]],"
                        "\"r3_out\":[17,7,2,68]}") != std::string::npos);
        CHECK(side.find("{\"slot\":5,\"rc\":0,") != std::string::npos);
        CHECK(side.find("\"r3_out\":[4294967295,0,0,0]}]}") != std::string::npos);
        CHECK(!slurp(std::string(dir) + "/job-0003.services.json").empty());
        CHECK(slurp(std::string(dir) + "/job-0004.services.json").empty());
    } else if (mode == "arm") {
        start();
        const std::string arm = std::getenv("MAG_JOB_IO_ARM");
        CHECK(run_job(kModuleA) == 0 && recorder_files == 0);
        std::fclose(std::fopen(arm.c_str(), "wb"));
        CHECK(run_job(kModuleA) == 0 && recorder_files == 1);
        std::remove(arm.c_str());
        CHECK(run_job(kModuleA) == 0 && recorder_files == 1);
    } else if (mode == "halt") {
        start();
        job_halts = true;
        auto c = context_for(kModuleA);
        if (setjmp(halt_bracket) == 0) {
            spurs_native_pm_enter_job(c.get(), kEntry, kStack, kStackBytes, kContext, 0);
            CHECK(!"a halted job must reach the halt bracket");
        }
        CHECK(halts == 1 && recorder_files == 1 && ps3_jobio_active == nullptr && c->native_services == &services);
    } else {
        CHECK(!"unknown mode");
    }
    if (!failures) std::printf("PASS jobio-wws %s\n", mode.c_str());
    return failures ? 1 : 0;
}
