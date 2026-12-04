#pragma once
// Shared bounded JSON reader. Duplicate keys and excessive nesting are
// rejected.
#include <cstddef>
#include <string>
#include <vector>
namespace mag::update {
struct JsonValue {
  enum class Kind {
    Null,
    Bool,
    Number,
    String,
    Array,
    Object
  } kind = Kind::Null;
  bool boolean = false;
  std::string text;
  std::vector<JsonValue> items;
  std::vector<std::string> keys;
  std::vector<JsonValue> values;
  const JsonValue *get(const std::string &key) const {
    for (std::size_t i = 0; i < keys.size(); ++i)
      if (keys[i] == key)
        return &values[i];
    return nullptr;
  }
};
bool parse_json_document(const std::string &, JsonValue &, std::size_t limit);
} // namespace mag::update
