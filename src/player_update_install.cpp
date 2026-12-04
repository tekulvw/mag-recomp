#include "player_update_install.h"
#include "player_sha256.h"
#include "player_update_json.h"
#include "player_update_storage.h"
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <map>
#include <set>
#include <stdexcept>
#include <thread>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <aclapi.h>
#include <windows.h>
#else
#include <fcntl.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#endif
namespace mag::update {
#ifdef _WIN32
namespace {
std::wstring desktop_environment;
}
#endif
namespace fs = std::filesystem;
namespace {
constexpr std::size_t expanded_limit = 256u * 1024 * 1024, member_limit = 2048;
[[noreturn]] void reject(const std::string &s) { throw std::runtime_error(s); }
fs::path utf8_path(const std::string &s) {
#ifdef __cpp_char8_t
  return fs::path(
      std::u8string(reinterpret_cast<const char8_t *>(s.data()), s.size()));
#else
  return fs::u8path(s);
#endif
}
std::string path_text(const fs::path &p) {
  auto s = p.u8string();
  return std::string(reinterpret_cast<const char *>(s.data()), s.size());
}
std::string digest(const std::string &s) {
  return mag::sha256_hex(reinterpret_cast<const uint8_t *>(s.data()), s.size());
}
bool hex(const std::string &s, std::size_t n) {
  return s.size() == n && std::all_of(s.begin(), s.end(), [](char c) {
           return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
         });
}
std::string text(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::String ||
      v->text.find('\0') != std::string::npos)
    reject(std::string("Invalid field: ") + k);
  return v->text;
}
uint64_t number(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::Number || v->text.empty() ||
      v->text.size() > 18 ||
      !std::all_of(v->text.begin(), v->text.end(),
                   [](char c) { return c >= '0' && c <= '9'; }))
    reject(std::string("Invalid integer: ") + k);
  return std::stoull(v->text);
}
void true_field(const JsonValue &j, const char *k) {
  auto v = j.get(k);
  if (!v || v->kind != JsonValue::Kind::Bool || !v->boolean)
    reject(std::string("Release missing ") + k);
}
void ordinary(const fs::path &p, bool directory = false) {
  auto s = fs::symlink_status(p);
  if (directory ? !fs::is_directory(s) : !fs::is_regular_file(s))
    reject("Update path must be ordinary: " + path_text(p));
#ifdef _WIN32
  auto a = GetFileAttributesW(p.c_str());
  if (a == INVALID_FILE_ATTRIBUTES || (a & FILE_ATTRIBUTE_REPARSE_POINT))
    reject("Update path is a reparse point");
#endif
}
void ancestry(const fs::path &p) {
  if (!p.is_absolute())
    reject("Update path must be absolute");
  for (auto q = p; !q.empty(); q = q.parent_path()) {
    ordinary(q, true);
    if (q == q.parent_path())
      break;
  }
}
void private_directory(const fs::path &p) {
  ancestry(p);
#ifndef _WIN32
  struct stat st{};
  if (lstat(p.c_str(), &st) || st.st_uid != getuid() || (st.st_mode & 0077))
    reject("Update cache must be owned by this user and private");
#else
  HANDLE token = nullptr;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token))
    reject("Cannot inspect current update user");
  DWORD bytes = 0;
  GetTokenInformation(token, TokenUser, nullptr, 0, &bytes);
  std::vector<unsigned char> user(bytes);
  bool known = bytes && GetTokenInformation(token, TokenUser, user.data(),
                                            bytes, &bytes);
  CloseHandle(token);
  if (!known)
    reject("Cannot inspect current update user");
  PSID current = ((TOKEN_USER *)user.data())->User.Sid, owner = nullptr;
  PACL acl = nullptr;
  PSECURITY_DESCRIPTOR sd = nullptr;
  if (GetNamedSecurityInfoW(
          const_cast<wchar_t *>(p.c_str()), SE_FILE_OBJECT,
          DACL_SECURITY_INFORMATION | OWNER_SECURITY_INFORMATION, &owner,
          nullptr, &acl, nullptr, &sd) != ERROR_SUCCESS ||
      !acl || !owner) {
    if (sd)
      LocalFree(sd);
    reject("Cannot verify update cache permissions");
  }
  bool unsafe = !EqualSid(owner, current);
  for (DWORD i = 0; i < acl->AceCount; ++i) {
    void *raw = nullptr;
    if (!GetAce(acl, i, &raw)) {
      unsafe = true;
      break;
    }
    auto *h = (ACE_HEADER *)raw;
    if (h->AceType == ACCESS_DENIED_ACE_TYPE)
      continue;
    if (h->AceType != ACCESS_ALLOWED_ACE_TYPE) {
      unsafe = true;
      break;
    }
    auto *a = (ACCESS_ALLOWED_ACE *)raw;
    PSID sid = &a->SidStart;
    if (a->Mask && !EqualSid(sid, current) &&
        !IsWellKnownSid(sid, WinLocalSystemSid) &&
        !IsWellKnownSid(sid, WinBuiltinAdministratorsSid))
      unsafe = true;
  }
  LocalFree(sd);
  if (unsafe)
    reject("Update cache is not private to the desktop user");

#endif
}
std::string read(const fs::path &p, std::size_t limit) {
  ordinary(p);
  if (fs::hard_link_count(p) != 1)
    reject("Update files must not have hard-link aliases");
  auto n = fs::file_size(p);
  if (n > limit)
    reject("Update file exceeds limit");
  std::ifstream f(p, std::ios::binary);
  std::string s((std::size_t)n, '\0');
  if (!f.read(s.data(), (std::streamsize)n) || f.peek() != EOF)
    reject("Update file changed or could not be read");
  return s;
}
JsonValue json(const std::string &s, std::size_t limit) {
  JsonValue j;
  if (!parse_json_document(s, j, limit) || j.kind != JsonValue::Kind::Object)
    reject("Invalid update JSON");
  return j;
}
#ifdef _WIN32
std::wstring wide(const std::string &s) {
  int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(),
                              (int)s.size(), nullptr, 0);
  if (!n && !s.empty())
    reject("Invalid UTF-8 argument");
  std::wstring w(n, L'\0');
  if (n)
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), (int)s.size(),
                        w.data(), n);
  return w;
}
std::wstring quote(const std::wstring &s) {
  std::wstring q = L"\"";
  size_t bs = 0;
  for (wchar_t c : s) {
    if (c == L'\\') {
      ++bs;
      continue;
    }
    q.append(c == L'"' ? bs * 2 + 1 : bs, L'\\');
    bs = 0;
    q += c;
  }
  q.append(bs * 2, L'\\');
  return q + L'"';
}
fs::path system_tool(const wchar_t *name) {
  wchar_t p[MAX_PATH];
  auto n = GetSystemDirectoryW(p, MAX_PATH);
  if (!n || n >= MAX_PATH)
    reject("Cannot locate system tools");
  return fs::path(p) / name;
}
#endif
// No shell; every argument is a separate value. Output is capped while running
// and wall time bounded. The detached installer inherits the supervisor's
// normal desktop environment.
void process(const std::vector<std::string> &args, std::string *out = nullptr,
             bool detached = false, const fs::path &working_directory = {}) {
#ifdef _WIN32
  std::wstring cmd;
  for (const auto &a : args) {
    if (!cmd.empty())
      cmd += L' ';
    cmd += quote(wide(a));
  }
  HANDLE rd = nullptr, wr = nullptr;
  SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
  if (out) {
    if (!CreatePipe(&rd, &wr, &sa, 0))
      reject("Cannot create extractor pipe");
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
  }
  STARTUPINFOW si{};
  si.cb = sizeof(si);
  if (out) {
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
  }
  PROCESS_INFORMATION pi{};
  DWORD flags = detached ? (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP |
                            CREATE_UNICODE_ENVIRONMENT)
                         : CREATE_NO_WINDOW;
  if (detached) {
    if (desktop_environment.empty())
      reject("Normal desktop environment was not captured");
    BOOL in_job = FALSE;
    if (!IsProcessInJob(GetCurrentProcess(), nullptr, &in_job))
      reject("Cannot inspect update process job");
    if (in_job)
      flags |= CREATE_BREAKAWAY_FROM_JOB;
  }
  if (!CreateProcessW(wide(args[0]).c_str(), cmd.data(), nullptr, nullptr,
                      out != nullptr, flags,
                      detached
                          ? const_cast<wchar_t *>(desktop_environment.c_str())
                          : nullptr,
                      working_directory.empty() ? nullptr : working_directory.c_str(), &si, &pi)) {
    if (rd)
      CloseHandle(rd);
    if (wr)
      CloseHandle(wr);
    reject("Cannot start verified update process");
  }
  if (wr)
    CloseHandle(wr);
  CloseHandle(pi.hThread);
  if (detached) {
    CloseHandle(pi.hProcess);
    return;
  }
  auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
  bool bad = false;
  for (;;) {
    if (out) {
      DWORD avail = 0;
      if (PeekNamedPipe(rd, nullptr, 0, nullptr, &avail, nullptr) && avail) {
        char b[65536];
        DWORD n = 0;
        if (ReadFile(rd, b, std::min<DWORD>(sizeof b, avail), &n, nullptr)) {
          out->append(b, n);
          if (out->size() > expanded_limit) {
            bad = true;
            break;
          }
        }
      }
    }
    if (WaitForSingleObject(pi.hProcess, 0) == WAIT_OBJECT_0) {
      if (out) {
        DWORD avail = 0;
        if (PeekNamedPipe(rd, nullptr, 0, nullptr, &avail, nullptr) && avail)
          continue;
      }
      break;
    }
    if (std::chrono::steady_clock::now() > deadline) {
      bad = true;
      break;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
  }
  if (bad)
    TerminateProcess(pi.hProcess, 1);
  DWORD status = 1;
  GetExitCodeProcess(pi.hProcess, &status);
  if (rd)
    CloseHandle(rd);
  CloseHandle(pi.hProcess);
  if (bad || status)
    reject("Extractor failed, exceeded size limit or timed out");
#else
  int pipefd[2] = {-1, -1}, execfd[2];
  if (pipe(execfd))
    reject("Cannot create update status pipe");
  fcntl(execfd[1], F_SETFD, FD_CLOEXEC);
  if (out && pipe(pipefd)) {
    close(execfd[0]);
    close(execfd[1]);
    reject("Cannot create extractor pipe");
  }
  pid_t pid = fork();
  if (pid < 0)
    reject("Cannot fork update process");
  if (!pid) {
    close(execfd[0]);
    if (detached) {
      if (setsid() < 0)
        _exit(126);
      pid_t child = fork();
      if (child < 0)
        _exit(126);
      if (child)
        _exit(0);
      int nullfd = open("/dev/null", O_RDWR);
      if (nullfd >= 0) {
        dup2(nullfd, 0);
        dup2(nullfd, 1);
        dup2(nullfd, 2);
        if (nullfd > 2)
          close(nullfd);
      }
    }
    if (out) {
      close(pipefd[0]);
      dup2(pipefd[1], 1);
      close(pipefd[1]);
    }
    // Release inherited session-lock descriptors on exec, including the
    // supervisor's flock.
    if (detached) {
      long maximum = sysconf(_SC_OPEN_MAX);
      if (maximum < 0)
        maximum = 65536;
      for (int fd = 3; fd < maximum; ++fd)
        if (fd != execfd[1])
          close(fd);
    }
    if (!working_directory.empty() && chdir(working_directory.c_str())) {
      char failed = 1;
      (void)!write(execfd[1], &failed, 1);
      _exit(127);
    }
    std::vector<char *> v;
    for (const auto &a : args)
      v.push_back(const_cast<char *>(a.c_str()));
    v.push_back(nullptr);
    execv(v[0], v.data());
    char failed = 1;
    (void)!write(execfd[1], &failed, 1);
    _exit(127);
  }
  close(execfd[1]);
  if (out) {
    close(pipefd[1]);
    fcntl(pipefd[0], F_SETFL, O_NONBLOCK);
  }
  fcntl(execfd[0], F_SETFL, O_NONBLOCK);
  auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
  int status = 0;
  bool bad = false, done = false;
  for (;;) {
    if (out) {
      char b[65536];
      ssize_t n;
      while ((n = ::read(pipefd[0], b, sizeof b)) > 0) {
        out->append(b, (size_t)n);
        if (out->size() > expanded_limit) {
          bad = true;
          break;
        }
      }
    }
    if (bad)
      break;
    if (!done) {
      auto r = waitpid(pid, &status, WNOHANG);
      if (r == pid) {
        done = true;
        if (out)
          continue;
      } else if (r < 0) {
        bad = true;
        break;
      }
    }
    if (done) {
      if (!detached)
        break;
      char flag;
      auto n = ::read(execfd[0], &flag, 1);
      if (n == 0)
        break;
      if (n > 0) {
        bad = true;
        break;
      }
    }
    if (std::chrono::steady_clock::now() > deadline) {
      bad = true;
      break;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
  }
  if (bad && !done) {
    kill(pid, SIGKILL);
    waitpid(pid, &status, 0);
  }
  if (out)
    close(pipefd[0]);
  char flag;
  auto failed = ::read(execfd[0], &flag, 1);
  close(execfd[0]);
  if (bad || failed > 0 || !WIFEXITED(status) || WEXITSTATUS(status))
    reject("Extractor/update process failed, exceeded limit or timed out");
#endif
}
struct Member {
  uint64_t size;
  unsigned mode;
};
using Members = std::map<std::string, Member>;
void member(Members &m, std::set<std::string> &folded, const std::string &name,
            uint64_t size, unsigned mode, uint64_t &total) {
  if (!safe_archive_path(name) || m.size() >= member_limit ||
      size > expanded_limit || total > expanded_limit - size ||
      (mode != 0644 && mode != 0755))
    reject("Unsafe archive member, mode or expansion");
  auto f = name;
  std::transform(f.begin(), f.end(), f.begin(),
                 [](unsigned char c) { return char(std::tolower(c)); });
  if (!folded.insert(f).second)
    reject("Duplicate or colliding archive member");
  total += size;
  m.emplace(name, Member{size, mode});
}
uint64_t octal(const std::string &s, size_t p, size_t n) {
  uint64_t v = 0;
  bool end = false;
  for (size_t i = p; i < p + n; ++i) {
    char c = s.at(i);
    if (c == '\0' || c == ' ') {
      end = true;
      continue;
    }
    if (end || c < '0' || c > '7' || v > (UINT64_MAX >> 3))
      reject("Malformed TAR integer");
    v = v * 8 + (c - '0');
  }
  return v;
}
std::string tartext(const std::string &s, size_t p, size_t n) {
  auto z = s.find('\0', p);
  if (z == std::string::npos || z >= p + n)
    reject("Malformed TAR path");
  for (size_t i = z; i < p + n; ++i)
    if (s[i])
      reject("Malformed TAR padding");
  return s.substr(p, z - p);
}
Members preflight_tar(const std::string &s) {
  Members m;
  std::set<std::string> folded;
  uint64_t total = 0;
  size_t p = 0;
  bool trailer = false;
  while (p + 512 <= s.size()) {
    if (std::all_of(s.begin() + p, s.begin() + p + 512,
                    [](char c) { return !c; })) {
      trailer = true;
      break;
    }
    auto h = s.substr(p, 512);
    if (h.compare(257, 6, std::string("ustar\0", 6)) ||
        (h[156] != '0' && h[156] != '\0'))
      reject("Only plain USTAR regular files are allowed");
    uint64_t sum = 8 * 32;
    for (size_t i = 0; i < 512; ++i)
      if (i < 148 || i >= 156)
        sum += (unsigned char)h[i];
    if (octal(h, 148, 8) != sum)
      reject("TAR checksum mismatch");
    auto name = tartext(h, 0, 100), prefix = tartext(h, 345, 155);
    if (!prefix.empty())
      name = prefix + "/" + name;
    auto n = octal(h, 124, 12);
    member(m, folded, name, n, (unsigned)octal(h, 100, 8), total);
    p += 512;
    if (n > s.size() - p)
      reject("Truncated TAR member");
    p += (size_t)n;
    size_t pad = (512 - n % 512) % 512;
    if (pad > s.size() - p)
      reject("Truncated TAR padding");
    for (size_t i = 0; i < pad; ++i)
      if (s[p + i])
        reject("Nonzero TAR padding");
    p += pad;
  }
  // Python's canonical USTAR writer appends two zero blocks, then rounds the
  // archive to a 10240-byte record. At the worst alignment this is 10752 zero
  // bytes after the final member (1024 end blocks plus 9728 record padding).
  if (!trailer || s.size() - p < 1024 || s.size() - p > 10752 ||
      !std::all_of(s.begin() + p, s.end(), [](char c) { return !c; }))
    reject("Malformed TAR trailer");
  return m;
}
uint32_t le(const std::string &s, size_t p, size_t n) {
  if (p > s.size() || n > s.size() - p)
    reject("Truncated ZIP");
  uint32_t v = 0;
  for (size_t i = 0; i < n; ++i)
    v |= uint32_t((unsigned char)s[p + i]) << (8 * i);
  return v;
}
Members preflight_zip(const std::string &s) {
  if (s.size() < 22)
    reject("Truncated ZIP");
  size_t end = s.size() - 22;
  if (le(s, end, 4) != 0x06054b50 || le(s, end + 4, 4) || le(s, end + 20, 2) ||
      le(s, end + 8, 2) != le(s, end + 10, 2))
    reject("Unsupported ZIP trailer");
  auto count = le(s, end + 10, 2), size = le(s, end + 12, 4),
       start = le(s, end + 16, 4);
  if (count > member_limit || uint64_t(start) + size != end)
    reject("Malformed ZIP directory");
  Members m;
  std::set<std::string> folded;
  uint64_t total = 0;
  size_t p = start, local = 0;
  for (uint32_t i = 0; i < count; ++i) {
    if (le(s, p, 4) != 0x02014b50 || le(s, p + 8, 2) & ~0x800u ||
        le(s, p + 34, 2) || (le(s, p + 10, 2) != 0 && le(s, p + 10, 2) != 8))
      reject("Unsupported ZIP member");
    auto n = le(s, p + 28, 2), extra = le(s, p + 30, 2),
         comment = le(s, p + 32, 2), packed = le(s, p + 20, 4),
         unpacked = le(s, p + 24, 4), off = le(s, p + 42, 4),
         attr = le(s, p + 38, 4);
    if (!n || extra || comment || off != local || le(s, p + 4, 2) >> 8 != 3 ||
        ((attr >> 16) & 0170000) != 0100000)
      reject("ZIP must contain ordinary files only");
    if (p + 46 + n > end)
      reject("Truncated ZIP name");
    auto name = s.substr(p + 46, n);
    member(m, folded, name, unpacked, (attr >> 16) & 07777, total);
    if (le(s, off, 4) != 0x04034b50 || le(s, off + 6, 2) != le(s, p + 8, 2) ||
        le(s, off + 8, 2) != le(s, p + 10, 2) ||
        le(s, off + 14, 4) != le(s, p + 16, 4) ||
        le(s, off + 18, 4) != packed || le(s, off + 22, 4) != unpacked ||
        le(s, off + 26, 2) != n || le(s, off + 28, 2) ||
        s.substr(off + 30, n) != name)
      reject("ZIP local/central header mismatch");
    local = uint64_t(off) + 30 + n + packed;
    if (local > start)
      reject("Overlapping ZIP members");
    p += 46 + n;
  }
  if (p != end || local != start)
    reject("Unexpected ZIP content");
  return m;
}
std::string binary_path(const std::string &p) {
  if (p == "macos-arm64")
    return "MAG Installer.app/Contents/MacOS/mag-installer";
  if (p == "windows-x86_64")
    return "mag-installer.exe";
  if (p == "linux-x86_64")
    return "mag-installer";
  reject("Unsupported update platform");
}
void verify_tree(const fs::path &stage, const std::string &prefix,
                 const Members &members, const Config &c,
                 const std::string &tag, const std::string &source) {
  std::set<std::string> actual;
  for (auto &i : fs::recursive_directory_iterator(stage)) {
    auto s = i.symlink_status();
    if (fs::is_directory(s)) {
      ordinary(i.path(), true);
      continue;
    }
    ordinary(i.path());
    // Archive and inventory names always use '/', including on Windows.
    const auto relative = i.path().lexically_relative(stage).generic_u8string();
    actual.emplace(reinterpret_cast<const char *>(relative.data()), relative.size());
  }
  if (actual.size() != members.size())
    reject("Extracted inventory has extra/missing files");
  for (auto &[name, record] : members) {
    if (!actual.count(name))
      reject("Missing extracted file");
    auto path = stage / utf8_path(name);
    ordinary(path);
    if (fs::file_size(path) != record.size)
      reject("Extracted size mismatch");
#ifndef _WIN32
    struct stat st{};
    if (lstat(path.c_str(), &st) || (st.st_mode & 07777) != record.mode)
      reject("Extracted mode mismatch");
#endif
  }
  auto base = stage / utf8_path(prefix);
  auto provenance = json(read(base / "PROVENANCE.json", 65536), 65536);
  if (provenance.keys.size() != 13 ||
      number(provenance, "schema_version") != 2 ||
      text(provenance, "version") != tag ||
      text(provenance, "target") != c.platform ||
      text(provenance, "kind") != "release" ||
      text(provenance, "source_revision") != source ||
      text(provenance, "source_repository") != c.repository ||
      text(provenance, "source_encoding") != "UTF-8-LF" ||
      !hex(text(provenance, "tooling_revision"), 40) ||
      !hex(text(provenance, "source_registry_sha256"), 64) ||
      text(provenance, "pyinstaller_version").empty() ||
      text(provenance, "python_version").empty())
    reject("Installer provenance mismatch");
  true_field(provenance, "smoke_verified");
  true_field(provenance, "release_ready");
  auto inventory =
      json(read(base / "INVENTORY.json", 2u * 1024 * 1024), 2u * 1024 * 1024);
  auto files = inventory.get("files");
  if (number(inventory, "schema_version") != 1 || inventory.keys.size() != 2 ||
      !files || files->kind != JsonValue::Kind::Object ||
      files->keys.size() + 1 != members.size())
    reject("Invalid exact installer inventory");
  auto binary = binary_path(c.platform);
  bool executable = false;
  for (size_t i = 0; i < files->keys.size(); ++i) {
    auto &name = files->keys[i];
    auto &r = files->values[i];
    if (!safe_archive_path(name) || r.kind != JsonValue::Kind::Object ||
        r.keys.size() != 3)
      reject("Invalid inventory record");
    auto it = members.find(prefix + "/" + name);
    unsigned mode = name == binary ? 0755 : 0644;
    if (it == members.end() || it->second.size != number(r, "size") ||
        it->second.mode != number(r, "mode") || it->second.mode != mode ||
        digest(read(base / utf8_path(name), expanded_limit)) !=
            text(r, "sha256"))
      reject("Installer inventory hash, size or mode mismatch");
    if (name == binary)
      executable = it->second.size > 0;
  }
  if (!executable || !members.count(prefix + "/INVENTORY.json") ||
      members.at(prefix + "/INVENTORY.json").mode != 0644)
    reject("Installer executable/inventory absent");
#ifdef __APPLE__
  if (c.platform == "macos-arm64")
    process({"/usr/bin/codesign", "--verify", "--deep", "--strict",
             path_text(base / "MAG Installer.app")});
#endif
}
} // namespace
std::filesystem::path default_update_cache(const std::string &platform) {
#ifdef _WIN32
  (void)platform;
  const wchar_t *v = _wgetenv(L"LOCALAPPDATA");
  return v && *v ? fs::path(v) / L"MAG" / L"updates" : fs::path();
#else
  const char *h = getenv("HOME");
  if (!h || *h != '/')
    return {};
  if (platform.rfind("macos-", 0) == 0)
    return fs::path(h) / "Library/Caches/MAG/updates";
  const char *x = getenv("XDG_CACHE_HOME");
  return (x && *x == '/' ? fs::path(x) : fs::path(h) / ".cache") /
         "MAG/updates";
#endif
}
bool safe_archive_path(const std::string &path) {
  if (path.empty() || path.size() > 1024 || path.front() == '/' ||
      path.back() == '/')
    return false;
  size_t p = 0;
  while (p < path.size()) {
    auto end = path.find('/', p);
    if (end == std::string::npos)
      end = path.size();
    auto part = path.substr(p, end - p);
    if (part.empty() || part == "." || part == ".." || part.back() == '.' ||
        part.back() == ' ')
      return false;
    for (unsigned char c : part)
      if (c < 32 || c > 126 || c == '\\' || c == ':' || c == '<' || c == '>' ||
          c == '"' || c == '|' || c == '?' || c == '*')
        return false;
    auto stem = part.substr(0, part.find('.'));
    std::transform(stem.begin(), stem.end(), stem.begin(),
                   [](unsigned char c) { return char(std::tolower(c)); });
    if (stem == "con" || stem == "prn" || stem == "aux" || stem == "nul" ||
        (stem.size() == 4 &&
         (stem.substr(0, 3) == "com" || stem.substr(0, 3) == "lpt") &&
         stem[3] >= '1' && stem[3] <= '9'))
      return false;
    p = end + 1;
  }
  return true;
}
bool launch_update(const Config &c, const fs::path &request,
                   const fs::path &root, const fs::path &cache, uint64_t pid,
                   std::string &error) {
  fs::path stage;
  try {
    Version current;
    if (c.keys.empty() || !parse_version(c.version, current) || !pid)
      reject("Update configuration is disabled");
    ancestry(root);
    private_directory(cache);
    auto req = json(read(request, 16384), 16384);
    if (req.keys.size() != 9 || number(req, "schema_version") != 1 ||
        text(req, "from_version") != c.version ||
        utf8_path(text(req, "output")).lexically_normal() !=
            root.lexically_normal())
      reject("Update request does not name this installation/version");
    auto tag = text(req, "tag"), archive = text(req, "archive"),
         source = text(req, "source_revision");
    Version next;
    if (!parse_version(tag, next, true) || compare(next, current) <= 0 ||
        archive != archive_name(tag, c.platform) || !hex(source, 40))
      reject("Update tag/archive/source mismatch");
    auto tagdir = cache / utf8_path(tag);
    private_directory(tagdir);
    auto sums = read(tagdir / "SHA256SUMS.txt", sums_limit),
         signature = read(tagdir / "SHA256SUMS.txt.minisig", signature_limit);
    std::string comment, why, signedtag, signedsource, sha;
    if (!verify_minisign(sums, signature, c.keys, comment, why) ||
        !parse_release_comment(comment, signedtag, signedsource) ||
        signedtag != tag || signedsource != source ||
        digest(sums) != text(req, "sums_sha256") ||
        !archive_sum(sums, tag, archive, sha, why) ||
        sha != text(req, "archive_sha256"))
      reject("Update signed metadata mismatch: " + why);
    auto bytes = read(tagdir / utf8_path(archive), archive_limit);
    if (bytes.empty() || bytes.size() != number(req, "archive_size") ||
        digest(bytes) != sha)
      reject("Update archive hash/size mismatch");
    // Fresh private extraction directory. Copy verified bytes there so cache
    // replacement cannot race the system extractor. Never reuse or extract over
    // an existing directory.
    for (unsigned i = 0; i < 100; ++i) {
      auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
      const auto candidate = cache / ("install-" + std::to_string(pid) + "-" +
                       std::to_string(stamp) + "-" + std::to_string(i));
      std::error_code creation_error;
      if (storage::create_private_directory(candidate, creation_error)) {
        stage = candidate;
        break;
      }
      if (creation_error)
        reject("Cannot create private update staging: " + creation_error.message());
      stage.clear();
    }
    if (stage.empty())
      reject("Cannot create private update staging");
#ifndef _WIN32
    if (chmod(stage.c_str(), 0700))
      reject("Cannot protect update staging");
#endif
    private_directory(stage);
    auto copy = stage / utf8_path(archive);
    {
      std::ofstream f(copy, std::ios::binary);
      if (!f.write(bytes.data(), (std::streamsize)bytes.size()))
        reject("Cannot stage verified archive");
    }
    Members members;
    if (c.platform != "linux-x86_64")
      members = preflight_zip(bytes);
    else {
      std::string unpacked;
      process({"/usr/bin/gzip", "-dc", path_text(copy)}, &unpacked);
      members = preflight_tar(unpacked);
    }
    std::string prefix = archive.substr(
        0, archive.size() - (c.platform == "linux-x86_64" ? 7 : 4));
    for (auto &[name, m] : members) {
      (void)m;
      if (name.rfind(prefix + "/", 0) != 0)
        reject("Archive has unexpected top-level root");
    }
    std::map<std::string, std::string> spellings;
    for (const auto &entry : members) {
      const auto &name = entry.first;
      for (size_t end = name.find('/');; end = name.find('/', end + 1)) {
        auto part = name.substr(0, end), folded = part;
        std::transform(folded.begin(), folded.end(), folded.begin(),
                       [](unsigned char c) { return char(std::tolower(c)); });
        auto inserted = spellings.emplace(folded, part);
        if (!inserted.second && inserted.first->second != part)
          reject("Archive directory case collision");
        if (end == std::string::npos)
          break;
        if (members.count(part))
          reject("Archive file is used as a directory");
      }
    }
    auto payload = stage / "payload";
    std::error_code payload_error;
    if (!storage::create_private_directory(payload, payload_error))
      reject("Cannot create extraction directory: " + payload_error.message());
#ifdef _WIN32
    // The system tar may use the legacy code page for its argv paths. Keep its
    // arguments ASCII and pass the private Unicode staging path through the
    // wide CreateProcessW working-directory parameter instead.
    process({path_text(system_tool(L"tar.exe")), "-xf", archive, "-C", "payload"},
            nullptr, false, stage);
#else
    // Every member has already been restricted to ordinary files with exactly
    // 0644 or 0755 modes. Preserve those approved modes even under umask 077;
    // exact post-extraction verification still checks every file.
    process({"/usr/bin/tar", "-xpf", path_text(copy), "-C", path_text(payload)});
#endif
    verify_tree(payload, prefix, members, c, tag, source);
    // Verify bytes a final time immediately before executing, including the
    // exact executable.
    if (digest(read(copy, archive_limit)) != sha)
      reject("Staged installer archive changed");
    verify_tree(payload, prefix, members, c, tag, source);
    auto binary =
        payload / utf8_path(prefix) / utf8_path(binary_path(c.platform));
    process({path_text(binary), "update", "--output", path_text(root),
             "--from-version", c.version, "--expect-version", tag,
             "--expect-source", source, "--wait-pid", std::to_string(pid),
             "--relaunch", "--handoff-window"},
            nullptr, true);
    return true;
  } catch (const std::exception &e) {
    error = e.what();
    if (!stage.empty()) {
      std::error_code ignored;
      fs::remove_all(stage, ignored);
    }
    return false;
  }
}
} // namespace mag::update

#ifdef _WIN32
extern "C" void mag_update_capture_environment(void) {
  auto block = GetEnvironmentStringsW();
  if (!block)
    return;
  const wchar_t *end = block;
  while (*end)
    end += wcslen(end) + 1;
  ++end;
  mag::update::desktop_environment.assign(block, (size_t)(end - block));
  FreeEnvironmentStringsW(block);
}
#endif
