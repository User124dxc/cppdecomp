#include "util.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>

uint32_t crc32(const void* data, size_t length)
{
    const unsigned char* bytes = static_cast<const unsigned char*>(data);
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < length; ++i)
    {
        crc ^= bytes[i];
        for (int bit = 0; bit < 8; ++bit)
        {
            const uint32_t mask = static_cast<uint32_t>(-static_cast<int32_t>(crc & 1u));
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return ~crc;
}

size_t trim(char* text)
{
    if (text == nullptr)
    {
        return 0;
    }
    size_t length = std::strlen(text);
    while (length > 0)
    {
        const char last = text[length - 1];
        if (last != '\n' && last != '\r' && last != ' ' && last != '\t')
        {
            break;
        }
        text[--length] = '\0';
    }

    size_t start = 0;
    while (text[start] == ' ' || text[start] == '\t')
    {
        ++start;
    }
    if (start > 0)
    {
        std::memmove(text, text + start, length - start + 1);
        length -= start;
    }
    return length;
}

int parse_int(const char* text, int fallback)
{
    if (text == nullptr || text[0] == '\0')
    {
        return fallback;
    }
    char* end = nullptr;
    const long value = std::strtol(text, &end, 10);
    if (end == text)
    {
        return fallback;
    }
    if (value < -2147483647L || value > 2147483647L)
    {
        return fallback;
    }
    return static_cast<int>(value);
}

void log_line(const char* tag, const char* message)
{
    std::printf("[%s] %s\n", tag != nullptr ? tag : "info", message != nullptr ? message : "");
}
