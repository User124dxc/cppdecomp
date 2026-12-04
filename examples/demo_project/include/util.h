#pragma once

#include <cstddef>
#include <cstdint>

// DemoTool: small utilities used by the demo project.

uint32_t crc32(const void* data, size_t length);

// Trims leading/trailing whitespace in place, returns new length.
size_t trim(char* text);

int parse_int(const char* text, int fallback);

void log_line(const char* tag, const char* message);
