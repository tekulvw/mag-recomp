#pragma once
// Pure part of the lab-only 2.12 entity pool census (docs/v212-pool-census.md). It reads guest
// memory only through the supplied Read callback and never writes it. Tests drive it with
// synthetic memory.
#include <cstdint>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>

struct CensusGuard { uint32_t address, length; uint64_t fnv64; };
// One decoded element field: an ID or flag at a fixed offset. family 0xffffffff applies to every family.
struct CensusField { uint32_t family, offset, width; const char* name; };
// Pointer scan of an element for objects of given classes (identified by their vtable word at +0).
struct CensusTriggerScan {
    uint32_t max_element_bytes, deref_bytes, max_hits, object_bytes;
    uint32_t handle_table_global, handle_entries_offset, max_handles, max_objects;
};
struct CensusLayout {
    uint32_t manager_ea, state_ea, ready_value;
    uint32_t type_count_offset, records_offset, record_size, stride_offset, capacity_offset;
    uint32_t type_offset, bitmap_offset, bitmap_words, count_offset, storage_offset;
    uint32_t token_offset, object_id_offset, object_id_tag;
};

namespace mag_v212_census {

// Copies n guest bytes at ea into dst. Returns false, without faulting, when they are not readable.
using Read = std::function<bool(uint32_t ea, void* dst, uint32_t n)>;

inline uint64_t fnv64(const uint8_t* p, size_t n, uint64_t h = UINT64_C(14695981039346656037)) {
    for (size_t i = 0; i < n; ++i) h = (h ^ p[i]) * UINT64_C(1099511628211);
    return h;
}
inline uint32_t be32(const std::vector<uint8_t>& b, uint32_t off) {
    return uint32_t(b[off]) << 24 | uint32_t(b[off+1]) << 16 | uint32_t(b[off+2]) << 8 | uint32_t(b[off+3]);
}
inline std::string hex32(uint32_t v) { char s[11]; std::snprintf(s, sizeof s, "0x%08x", v); return s; }
inline std::string hex_bytes(const std::vector<uint8_t>& b) {
    static const char* d = "0123456789abcdef"; std::string s; s.reserve(b.size()*2);
    for (uint8_t c : b) { s += d[c >> 4]; s += d[c & 15]; }
    return s;
}
inline std::string quote(const std::string& s) {
    std::string o = "\"";
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += char(c); }
        else if (c < 0x20 || c > 0x7e) { char e[8]; std::snprintf(e, sizeof e, "\\u%04x", c); o += e; }
        else o += char(c);
    }
    return o + '"';
}

// Read budget shared by one poll or one snapshot.
class Budget {
public:
    Budget(const Read& read, uint64_t cap) : read_(read), cap_(cap) {}
    bool get(uint32_t ea, void* dst, uint32_t n) {
        if (!ea || !n || uint64_t(ea) + n > UINT64_C(0x100000000) || n > cap_ - used_) return false;
        used_ += n;
        return read_(ea, dst, n);
    }
    bool get(uint32_t ea, std::vector<uint8_t>& v, uint32_t n) {
        v.assign(n, 0);
        if (get(ea, v.data(), n)) return true;
        v.clear(); return false;
    }
    uint64_t used() const { return used_; }
private:
    const Read& read_; uint64_t cap_, used_ = 0;
};

struct Record {
    uint32_t type = 0, ea = 0;
    bool readable = false;
    std::vector<uint8_t> raw;
    uint32_t stride = 0, capacity = 0, record_type = 0, count = 0, storage = 0, population = 0;
    bool configured() const { return readable && (capacity || storage); }
};

struct Manager {
    bool readable = false, ready = false;
    uint32_t state = 0, type_count = 0, records = 0;
    std::string error;
    std::vector<Record> records_read;
};

inline Record read_record(const CensusLayout& L, Budget& budget, uint32_t records, uint32_t type) {
    Record r; r.type = type; r.ea = records + type * L.record_size;
    if (!budget.get(r.ea, r.raw, L.record_size)) return r;
    r.readable = true;
    r.stride = be32(r.raw, L.stride_offset); r.capacity = be32(r.raw, L.capacity_offset);
    r.record_type = be32(r.raw, L.type_offset); r.count = be32(r.raw, L.count_offset);
    r.storage = be32(r.raw, L.storage_offset);
    for (uint32_t w = 0; w < L.bitmap_words; ++w) {
        uint32_t bits = be32(r.raw, L.bitmap_offset + 4*w);
        for (uint32_t b = 0; b < 32; ++b) if (bits >> b & 1) ++r.population;
    }
    return r;
}

// Reads the manager and the records of `types` (all types when empty).
inline Manager read_manager(const CensusLayout& L, Budget& budget, const std::vector<uint32_t>& types, uint32_t max_types) {
    Manager m;
    std::vector<uint8_t> state, head;
    if (!budget.get(L.state_ea, state, 4)) { m.error = "manager state unreadable"; return m; }
    m.state = be32(state, 0);
    m.ready = m.state == L.ready_value;
    if (!m.ready) return m;
    uint32_t head_size = (L.type_count_offset > L.records_offset ? L.type_count_offset : L.records_offset) + 4;
    if (!budget.get(L.manager_ea, head, head_size)) { m.error = "manager header unreadable"; return m; }
    m.type_count = be32(head, L.type_count_offset); m.records = be32(head, L.records_offset);
    if (!m.type_count || m.type_count > max_types || !m.records || (m.records & 3) ||
            uint64_t(m.records) + uint64_t(m.type_count) * L.record_size > UINT64_C(0x100000000)) {
        m.error = "manager type table out of bounds"; return m;
    }
    m.readable = true;
    if (types.empty()) for (uint32_t t = 0; t < m.type_count; ++t) m.records_read.push_back(read_record(L, budget, m.records, t));
    else for (uint32_t t : types) if (t < m.type_count) m.records_read.push_back(read_record(L, budget, m.records, t));
    return m;
}

// Allocation digest and allocated total of the settle set.
inline uint64_t settle_digest(const CensusLayout& L, const Manager& m, uint32_t* allocated) {
    uint64_t h = fnv64(nullptr, 0); uint32_t total = 0;
    for (const auto& r : m.records_read) {
        uint32_t words[4] = {r.type, r.capacity, r.storage, r.count};
        h = fnv64(reinterpret_cast<const uint8_t*>(words), sizeof words, h);
        if (r.readable) h = fnv64(r.raw.data() + L.bitmap_offset, 4u * L.bitmap_words, h);
        if (r.readable) total += r.population;
    }
    if (allocated) *allocated = total;
    return h;
}

// Decides when a settled snapshot is due (docs/v212-pool-census.md, "Polling").
class Settler {
public:
    explicit Settler(unsigned needed) : needed_(needed) {}
    bool step(bool ready, uint32_t allocated, uint64_t digest) {
        if (!ready || !allocated) { stable_ = 0; have_last_ = false; if (have_written_) unloaded_ = true; return false; }
        if (have_last_ && digest == last_) ++stable_; else { last_ = digest; have_last_ = true; stable_ = 1; }
        if (stable_ < needed_ || (have_written_ && digest == written_ && !unloaded_)) return false;
        written_ = digest; have_written_ = true; unloaded_ = false;
        return true;
    }
private:
    unsigned needed_, stable_ = 0;
    uint64_t last_ = 0, written_ = 0;
    bool have_last_ = false, have_written_ = false, unloaded_ = false;
};

struct Meta {
    std::string trigger, label, utc, elf_sha256;
    bool has_label = false;
    uint32_t sequence = 0, offset_ms = 0;
    uint64_t uptime_ms = 0;
};
struct Limits {
    uint32_t max_types = 256; uint64_t max_raw_read = UINT64_C(16) << 20; uint32_t raw_bytes = 0;
    std::vector<uint32_t> raw_families;  // empty: raw prefixes (when raw_bytes) for every family
    std::vector<CensusField> fields;
    std::vector<uint32_t> scan_families, scan_vtables;
    // Families whose elements are scanned for words pointing at the start of another pooled element.
    std::vector<uint32_t> ref_families;
    uint32_t ref_bytes = 0;
    bool refs(uint32_t type) const {
        for (uint32_t t : ref_families) if (t == type) return true;
        return false;
    }
    CensusTriggerScan scan{0, 0, 0, 0, 0, 0, 0, 0};
    bool scans(uint32_t type) const {
        for (uint32_t t : scan_families) if (t == type) return true;
        return false;
    }
    bool raw_for(uint32_t type) const {
        if (!raw_bytes) return false;
        if (raw_families.empty()) return true;
        for (uint32_t t : raw_families) if (t == type) return true;
        return false;
    }
};

inline std::string snapshot(const CensusLayout& L, const Read& read, const Meta& meta, const Limits& limits) {
    Budget budget(read, limits.max_raw_read);
    std::vector<std::string> errors;
    Manager m = read_manager(L, budget, {}, limits.max_types);
    std::string o = "{\"format\":\"mag_v212_pool_census\",\"schema_version\":1,";
    o += "\"image\":{\"target\":\"retail-v2.12\",\"image\":\"mage_g\",\"elf_sha256\":" + quote(meta.elf_sha256) + "},";
    o += "\"trigger\":" + quote(meta.trigger) + ",\"sequence\":" + std::to_string(meta.sequence) + ",";
    if (meta.trigger == "timed") o += "\"offset_ms\":" + std::to_string(meta.offset_ms) + ",";
    o += "\"label\":" + (meta.has_label ? quote(meta.label) : std::string("null")) + ",";
    o += "\"utc\":" + quote(meta.utc) + ",\"uptime_ms\":" + std::to_string(meta.uptime_ms) + ",";
    o += "\"stability\":\"concurrent_best_effort\",\"raw_prefix_bytes\":" + std::to_string(limits.raw_bytes) + ",";
    o += "\"raw_families\":[";
    for (size_t i = 0; i < limits.raw_families.size(); ++i) { if (i) o += ','; o += std::to_string(limits.raw_families[i]); }
    o += "],";
    o += "\"manager\":{\"ea\":" + quote(hex32(L.manager_ea)) + ",\"state\":" + std::to_string(m.state) +
        ",\"ready\":" + (m.ready ? "true" : "false") + ",\"type_count\":" + std::to_string(m.type_count) +
        ",\"records_ea\":" + quote(hex32(m.records)) + "},";
    if (!m.error.empty()) errors.push_back(m.error);
    else if (!m.ready) errors.push_back("manager not ready");
    o += "\"families\":[";
    const uint32_t identity_end = (L.token_offset > L.object_id_offset ? L.token_offset : L.object_id_offset) + 4;
    // Element storage ranges of every configured family, for element-reference scans.
    struct Range { uint32_t type, storage, stride, capacity; };
    std::vector<Range> ranges;
    for (const auto& r : m.records_read)
        if (r.configured() && r.stride && r.storage && r.record_type == r.type) ranges.push_back({r.type, r.storage, r.stride, r.capacity});
    bool first_family = true;
    for (const auto& r : m.records_read) {
        if (!first_family) o += ',';
        first_family = false;
        std::vector<std::string> ferr;
        o += "{\"type\":" + std::to_string(r.type) + ",\"record_ea\":" + quote(hex32(r.ea));
        if (!r.readable) {
            o += ",\"configured\":false,\"rows\":[],\"errors\":[\"record unreadable\"]}";
            errors.push_back("type " + std::to_string(r.type) + " record unreadable");
            continue;
        }
        o += ",\"configured\":" + std::string(r.configured() ? "true" : "false");
        if (!r.configured()) { o += ",\"rows\":[],\"errors\":[]}"; continue; }
        o += ",\"capacity\":" + std::to_string(r.capacity) + ",\"stride\":" + std::to_string(r.stride) +
            ",\"count\":" + std::to_string(r.count) + ",\"storage_ea\":" + quote(hex32(r.storage)) +
            ",\"allocated\":" + std::to_string(r.population) + ",\"bitmap_hex\":" +
            quote(hex_bytes(std::vector<uint8_t>(r.raw.begin() + L.bitmap_offset,
                r.raw.begin() + L.bitmap_offset + 4u * L.bitmap_words))) + ",\"rows\":[";
        bool rows_ok = true;
        if (r.record_type != r.type) { ferr.push_back("record names type " + std::to_string(r.record_type)); rows_ok = false; }
        if (r.capacity > L.bitmap_words * 32) { ferr.push_back("capacity exceeds bitmap"); rows_ok = false; }
        if (r.stride < identity_end || r.stride > (1u << 20) || !r.storage ||
                uint64_t(r.storage) + uint64_t(r.capacity) * r.stride > UINT64_C(0x100000000)) {
            ferr.push_back("storage geometry out of bounds"); rows_ok = false;
        }
        if (r.population != r.count) ferr.push_back("count differs from bitmap (concurrent allocation)");
        bool first_row = true, unreadable = false, field_beyond = false;
        const bool raw = limits.raw_for(r.type);
        uint32_t prefix = raw && limits.raw_bytes > identity_end ? limits.raw_bytes : identity_end;
        std::vector<const CensusField*> fields;
        for (const auto& f : limits.fields) {
            if (f.family != r.type && f.family != 0xffffffffu) continue;
            if (uint64_t(f.offset) + f.width > r.stride) { field_beyond = true; continue; }
            fields.push_back(&f);
            if (f.offset + f.width > prefix) prefix = f.offset + f.width;
        }
        if (field_beyond) ferr.push_back("decoded field beyond element stride");
        for (uint32_t slot = 0; rows_ok && slot < L.bitmap_words * 32; ++slot) {
            uint32_t bits = be32(r.raw, L.bitmap_offset + 4*(slot / 32));
            if (!(bits >> (slot % 32) & 1)) continue;
            if (slot >= r.capacity) { ferr.push_back("allocated slot beyond capacity"); break; }
            std::vector<uint8_t> e;
            const uint32_t n = prefix < r.stride ? prefix : r.stride;
            if (!first_row) o += ',';
            first_row = false;
            o += "{\"slot\":" + std::to_string(slot);
            if (!budget.get(r.storage + slot * r.stride, e, n)) {
                o += ",\"error\":\"unreadable\"}"; unreadable = true; continue;
            }
            const uint32_t id = be32(e, L.object_id_offset), token = be32(e, L.token_offset);
            // Automatic allocation sets the local tag (0x800000); a creator that names its slot passes the
            // untagged form, which vehicles and emplacements carry as their network handle.
            const uint32_t automatic = r.type << 24 | L.object_id_tag | slot, named = r.type << 24 | slot;
            const uint32_t expect = id == named ? named : automatic;
            o += ",\"object_id\":" + quote(hex32(id)) + ",\"token\":" + quote(hex32(token));
            if (id == named) o += ",\"explicit_id\":true";
            if (id != expect) o += ",\"id_mismatch\":true";
            if (!fields.empty()) {
                o += ",\"fields\":{";
                for (size_t i = 0; i < fields.size(); ++i) {
                    uint32_t v = 0;
                    for (uint32_t b = 0; b < fields[i]->width; ++b) v = v << 8 | e[fields[i]->offset + b];
                    if (i) o += ',';
                    o += quote(fields[i]->name) + ":" + std::to_string(v);
                }
                o += '}';
            }
            if (limits.refs(r.type) && limits.ref_bytes) {
                // Words that point exactly at the start of an allocated-or-not pooled element: {offset, family, slot}.
                const uint32_t body_n = (r.stride < limits.ref_bytes ? r.stride : limits.ref_bytes) & ~3u;
                std::vector<uint8_t> body;
                o += ",\"element_refs\":[";
                if (budget.get(r.storage + slot * r.stride, body, body_n)) {
                    bool first_ref = true;
                    for (uint32_t off = 0; off + 4 <= body_n; off += 4) {
                        const uint32_t p = be32(body, off);
                        if (p < 0x10000 || (p & 3)) continue;
                        for (const auto& g : ranges) {
                            if (p < g.storage || uint64_t(p) >= uint64_t(g.storage) + uint64_t(g.capacity) * g.stride) continue;
                            if ((p - g.storage) % g.stride) continue;
                            if (g.type == r.type && (p - g.storage) / g.stride == slot) continue;  // itself
                            if (!first_ref) o += ',';
                            first_ref = false;
                            o += "{\"offset\":" + std::to_string(off) + ",\"family\":" + std::to_string(g.type) +
                                ",\"slot\":" + std::to_string((p - g.storage) / g.stride) + "}";
                        }
                    }
                } else ferr.push_back("element body unreadable for the reference scan");
                o += ']';
            }
            if (limits.scans(r.type) && !limits.scan_vtables.empty()) {
                // Pointers to trigger objects held directly in the element (depth 0) or in a buffer an element
                // word points to (depth 1), in offset then index order. Only IDs are emitted; bodies in raw mode.
                const uint32_t body_n = (r.stride < limits.scan.max_element_bytes ? r.stride : limits.scan.max_element_bytes) & ~3u;
                std::vector<uint8_t> body;
                auto is_target = [&](uint32_t p) {
                    if (p < 0x10000 || (p & 3)) return false;
                    std::vector<uint8_t> v;
                    if (!budget.get(p, v, 4)) return false;
                    const uint32_t vt = be32(v, 0);
                    for (uint32_t t : limits.scan_vtables) if (t == vt) return true;
                    return false;
                };
                o += ",\"triggers\":[";
                if (budget.get(r.storage + slot * r.stride, body, body_n)) {
                    uint32_t hits = 0;
                    auto emit = [&](uint32_t off, uint32_t depth, uint32_t index, uint32_t p) {
                        std::vector<uint8_t> object;
                        const uint32_t want = raw ? limits.scan.object_bytes : 8;
                        const bool got = budget.get(p, object, want);
                        if (hits++) o += ',';
                        o += "{\"offset\":" + std::to_string(off) + ",\"depth\":" + std::to_string(depth) +
                            ",\"index\":" + std::to_string(index);
                        if (got) o += ",\"handle\":" + std::to_string(be32(object, 4));
                        if (got && raw) o += ",\"object_hex\":" + quote(hex_bytes(object));
                        o += '}';
                    };
                    for (uint32_t off = 0; off + 4 <= body_n && hits < limits.scan.max_hits; off += 4) {
                        const uint32_t p = be32(body, off);
                        if (p < 0x10000 || (p & 3)) continue;
                        if (is_target(p)) { emit(off, 0, 0, p); continue; }
                        std::vector<uint8_t> buffer;
                        if (!budget.get(p, buffer, limits.scan.deref_bytes)) continue;
                        for (uint32_t k = 0; k + 4 <= limits.scan.deref_bytes && hits < limits.scan.max_hits; k += 4) {
                            const uint32_t q = be32(buffer, k);
                            if (q >= 0x10000 && !(q & 3) && is_target(q)) emit(off, 1, k / 4, q);
                        }
                    }
                } else ferr.push_back("element body unreadable for the trigger scan");
                o += ']';
            }
            if (raw) { e.resize(limits.raw_bytes < n ? limits.raw_bytes : n); o += ",\"prefix_hex\":" + quote(hex_bytes(e)); }
            o += '}';
            if (id != expect && (ferr.empty() || ferr.back() != "object ID does not encode type and slot"))
                ferr.push_back("object ID does not encode type and slot");
        }
        if (unreadable) ferr.push_back("element storage unreadable");
        o += "],\"errors\":[";
        for (size_t i = 0; i < ferr.size(); ++i) { if (i) o += ','; o += quote(ferr[i]); }
        o += "]}";
        if (!ferr.empty()) errors.push_back("type " + std::to_string(r.type) + ": " + ferr.front());
    }
    o += "],";
    // Objects of the scanned classes reached through the global handle table, in handle-index order.
    if (limits.scan.handle_table_global && !limits.scan_vtables.empty()) {
        o += "\"trigger_objects\":[";
        std::vector<uint8_t> cell, table;
        uint32_t listed = 0;
        bool table_ok = false;
        if (budget.get(limits.scan.handle_table_global, cell, 4)) {
            const uint32_t base = be32(cell, 0);
            const uint32_t n = limits.scan.max_handles;
            // Read the entry array in 4 KiB pieces and stop at the first unreadable one.
            for (uint32_t done = 0; base && !(base & 3) && done < 4 * (n + 1); done += 4096) {
                std::vector<uint8_t> piece;
                const uint32_t want = 4 * (n + 1) - done < 4096 ? 4 * (n + 1) - done : 4096;
                if (!budget.get(base + limits.scan.handle_entries_offset + done, piece, want)) break;
                table.insert(table.end(), piece.begin(), piece.end());
            }
            if (table.size() >= 8) {
                table_ok = true;
                const uint32_t entries = uint32_t(table.size() / 4) - 1;
                const bool raw = limits.raw_for(13);
                for (uint32_t i = 1; i <= entries && listed < limits.scan.max_objects; ++i) {
                    const uint32_t p = be32(table, 4 * i);
                    if (p <= 0xffff || (p & 3)) continue;
                    std::vector<uint8_t> head;
                    if (!budget.get(p, head, 8)) continue;
                    bool match = false;
                    for (uint32_t t : limits.scan_vtables) if (be32(head, 0) == t) match = true;
                    if (!match || (uint32_t(head[4]) << 8 | head[5]) != i) continue;
                    if (listed++) o += ',';
                    o += "{\"handle\":" + std::to_string(be32(head, 4));
                    std::vector<uint8_t> object;
                    if (raw && budget.get(p, object, limits.scan.object_bytes)) o += ",\"object_hex\":" + quote(hex_bytes(object));
                    o += '}';
                }
            }
        }
        o += "],\"trigger_objects_status\":" + quote(table_ok ? "read" : "handle table unreadable") + ",";
    }
    // Every record again, to show whether allocation moved while the rows were read.
    std::vector<uint32_t> changed;
    bool reread_failed = false;
    for (const auto& r : m.records_read) {
        if (!r.readable) continue;
        std::vector<uint8_t> again;
        if (!budget.get(r.ea, again, L.record_size)) { reread_failed = true; continue; }
        if (again != r.raw) changed.push_back(r.type);
    }
    o += "\"integrity\":" + quote(!m.readable ? "not_observed" : reread_failed ? "reread_failed" :
        changed.empty() ? "headers_unchanged" : "headers_changed") + ",\"changed_types\":[";
    for (size_t i = 0; i < changed.size(); ++i) { if (i) o += ','; o += std::to_string(changed[i]); }
    o += "],\"raw_bytes_read\":" + std::to_string(budget.used()) + ",\"errors\":[";
    for (size_t i = 0; i < errors.size(); ++i) { if (i) o += ','; o += quote(errors[i]); }
    o += "]}\n";
    return o;
}

}  // namespace mag_v212_census
