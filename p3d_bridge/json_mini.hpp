#pragma once
// Minimal dependency-free JSON reader/writer for p3d_bridge.

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

struct JsonValue
{
    enum Type { Null, Bool, Number, String, Array, Object };

    Type type = Null;
    bool bval = false;
    double nval = 0.0;
    std::string sval;
    std::vector<JsonValue> arr;
    std::map<std::string, JsonValue> obj;

    JsonValue() : type(Null) {}
    JsonValue(std::nullptr_t) : type(Null) {}
    JsonValue(bool b) : type(Bool), bval(b) {}
    JsonValue(int n) : type(Number), nval(static_cast<double>(n)) {}
    JsonValue(unsigned int n) : type(Number), nval(static_cast<double>(n)) {}
    JsonValue(unsigned long n) : type(Number), nval(static_cast<double>(n)) {}
    JsonValue(long n) : type(Number), nval(static_cast<double>(n)) {}
    JsonValue(float n) : type(Number), nval(static_cast<double>(n)) {}
    JsonValue(double n) : type(Number), nval(n) {}
    JsonValue(const char* s) : type(String), sval(s ? s : "") {}
    JsonValue(const std::string& s) : type(String), sval(s) {}

    static JsonValue MakeArray() { JsonValue v; v.type = Array; return v; }
    static JsonValue MakeObject() { JsonValue v; v.type = Object; return v; }

    void Push(const JsonValue& v) { type = Array; arr.push_back(v); }
    JsonValue& operator[](const std::string& k) { type = Object; return obj[k]; }

    bool Has(const std::string& k) const { return type == Object && obj.find(k) != obj.end(); }
    const JsonValue* Get(const std::string& k) const
    {
        if (type != Object) return nullptr;
        auto it = obj.find(k);
        return (it != obj.end()) ? &it->second : nullptr;
    }

    std::string AsString(const std::string& def = "") const { return type == String ? sval : def; }
    double AsDouble(double def = 0.0) const { return type == Number ? nval : def; }
    float AsFloat(float def = 0.0f) const { return type == Number ? static_cast<float>(nval) : def; }
    int AsInt(int def = 0) const { return type == Number ? static_cast<int>(nval) : def; }
    unsigned long AsULong(unsigned long def = 0) const { return type == Number ? static_cast<unsigned long>(nval) : def; }
    bool AsBool(bool def = false) const
    {
        if (type == Bool) return bval;
        if (type == Number) return nval != 0.0;
        return def;
    }

    static void WriteEscaped(std::string& out, const std::string& s)
    {
        out.push_back('"');
        for (unsigned char c : s)
        {
            switch (c)
            {
                case '"':  out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\b': out += "\\b"; break;
                case '\f': out += "\\f"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    if (c < 0x20 || c >= 0x7f)
                    {
                        char buf[8];
                        std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned int>(c));
                        out += buf;
                    }
                    else
                    {
                        out.push_back(static_cast<char>(c));
                    }
                    break;
            }
        }
        out.push_back('"');
    }

    void DumpTo(std::string& out, int indent = -1, int depth = 0) const
    {
        char buf[64];
        switch (type)
        {
            case Null: out += "null"; break;
            case Bool: out += (bval ? "true" : "false"); break;
            case Number:
                if (!std::isfinite(nval))
                {
                    out += "0";
                }
                else
                {
                    double intpart = 0.0;
                    if (std::modf(nval, &intpart) == 0.0 && nval >= -2147483648.0 && nval <= 4294967295.0)
                    {
                        std::snprintf(buf, sizeof(buf), "%.0f", nval);
                    }
                    else
                    {
                        std::snprintf(buf, sizeof(buf), "%.7g", nval);
                    }
                    out += buf;
                }
                break;
            case String:
                WriteEscaped(out, sval);
                break;
            case Array:
                out.push_back('[');
                for (size_t i = 0; i < arr.size(); ++i)
                {
                    if (i > 0) out.push_back(',');
                    if (indent >= 0 && arr[i].type == Object)
                    {
                        out.push_back('\n');
                        out.append((depth + 1) * indent, ' ');
                    }
                    arr[i].DumpTo(out, indent, depth + 1);
                }
                if (indent >= 0 && !arr.empty() && arr[0].type == Object)
                {
                    out.push_back('\n');
                    out.append(depth * indent, ' ');
                }
                out.push_back(']');
                break;
            case Object:
                out.push_back('{');
                size_t idx = 0;
                for (const auto& kv : obj)
                {
                    if (idx++ > 0) out.push_back(',');
                    if (indent >= 0)
                    {
                        out.push_back('\n');
                        out.append((depth + 1) * indent, ' ');
                    }
                    WriteEscaped(out, kv.first);
                    out += (indent >= 0 ? ": " : ":");
                    kv.second.DumpTo(out, indent, depth + 1);
                }
                if (indent >= 0 && !obj.empty())
                {
                    out.push_back('\n');
                    out.append(depth * indent, ' ');
                }
                out.push_back('}');
                break;
        }
    }

    std::string Dump(int indent = 2) const
    {
        std::string out;
        out.reserve(4096);
        DumpTo(out, indent, 0);
        return out;
    }
};

class JsonParser
{
    const char* src;
    size_t len;
    size_t pos;

    JsonParser(const char* s, size_t l) : src(s), len(l), pos(0) {}

    void SkipWS()
    {
        while (pos < len)
        {
            char c = src[pos];
            if (c == ' ' || c == '\t' || c == '\r' || c == '\n') ++pos;
            else break;
        }
    }

    char Peek() const { return pos < len ? src[pos] : '\0'; }
    char Next() { return pos < len ? src[pos++] : '\0'; }

    std::string ParseString()
    {
        if (Next() != '"') throw std::runtime_error("Expected '\"'");
        std::string out;
        while (pos < len)
        {
            char c = Next();
            if (c == '"') return out;
            if (c == '\\')
            {
                char e = Next();
                switch (e)
                {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u':
                    {
                        if (pos + 4 > len) throw std::runtime_error("Invalid \\u escape");
                        char hex[5] = { src[pos], src[pos+1], src[pos+2], src[pos+3], 0 };
                        pos += 4;
                        unsigned int code = static_cast<unsigned int>(std::strtoul(hex, nullptr, 16));
                        if (code < 0x80) out.push_back(static_cast<char>(code));
                        else out.push_back('?');
                        break;
                    }
                    default: out.push_back(e); break;
                }
            }
            else
            {
                out.push_back(c);
            }
        }
        throw std::runtime_error("Unterminated string");
    }

    JsonValue ParseNumber()
    {
        const char* start = src + pos;
        char* end = nullptr;
        double v = std::strtod(start, &end);
        if (end == start) throw std::runtime_error("Invalid number");
        pos = static_cast<size_t>(end - src);
        return JsonValue(v);
    }

    JsonValue ParseArray()
    {
        Next(); // '['
        JsonValue arr = JsonValue::MakeArray();
        SkipWS();
        if (Peek() == ']') { Next(); return arr; }
        while (true)
        {
            SkipWS();
            arr.Push(ParseValue());
            SkipWS();
            char c = Next();
            if (c == ']') break;
            if (c != ',') throw std::runtime_error("Expected ',' or ']' in array");
        }
        return arr;
    }

    JsonValue ParseObject()
    {
        Next(); // '{'
        JsonValue obj = JsonValue::MakeObject();
        SkipWS();
        if (Peek() == '}') { Next(); return obj; }
        while (true)
        {
            SkipWS();
            std::string key = ParseString();
            SkipWS();
            if (Next() != ':') throw std::runtime_error("Expected ':' in object");
            SkipWS();
            obj.obj[key] = ParseValue();
            SkipWS();
            char c = Next();
            if (c == '}') break;
            if (c != ',') throw std::runtime_error("Expected ',' or '}' in object");
        }
        return obj;
    }

    JsonValue ParseValue()
    {
        SkipWS();
        char c = Peek();
        if (c == '"') return JsonValue(ParseString());
        if (c == '[') return ParseArray();
        if (c == '{') return ParseObject();
        if (c == 't' && pos + 4 <= len && std::memcmp(src + pos, "true", 4) == 0) { pos += 4; return JsonValue(true); }
        if (c == 'f' && pos + 5 <= len && std::memcmp(src + pos, "false", 5) == 0) { pos += 5; return JsonValue(false); }
        if (c == 'n' && pos + 4 <= len && std::memcmp(src + pos, "null", 4) == 0) { pos += 4; return JsonValue(nullptr); }
        if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber();
        throw std::runtime_error(std::string("Unexpected character in JSON at offset ") + std::to_string(pos));
    }

public:
    static JsonValue Parse(const std::string& text)
    {
        JsonParser p(text.c_str(), text.size());
        return p.ParseValue();
    }
};
