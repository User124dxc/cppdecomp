#include "config.h"
#include "util.h"

#include <cstdio>
#include <cstring>

static void print_report(const Config& config, const char* path, int loaded)
{
    char buffer[256];
    std::snprintf(buffer, sizeof(buffer), "config: %s, entries: %d (loaded %d)",
                  path, config.count, loaded);
    log_line("info", buffer);

    for (int i = 0; i < config.count; ++i)
    {
        std::snprintf(buffer, sizeof(buffer), "%s = %s",
                      config.items[i].key, config.items[i].value);
        log_line("cfg", buffer);
    }
}

static int compute_checksum(const Config& config)
{
    const uint32_t value = crc32(config.items, sizeof(ConfigEntry) * static_cast<size_t>(config.count));
    return static_cast<int>(value & 0x7FFFFFFFu);
}

int main(int argc, char** argv)
{
    const char* path = (argc > 1) ? argv[1] : "app.ini";

    Config config;
    config_init(&config);
    const int loaded = config_load(&config, path);
    if (loaded < 0)
    {
        log_line("warn", "cannot read config, using defaults");
        config_set(&config, "port", "8080");
        config_set(&config, "verbose", "1");
        config_set(&config, "name", "demo");
    }

    const int port = parse_int(config_get(&config, "port"), 8080);
    const int verbose = parse_int(config_get(&config, "verbose"), 0);

    print_report(config, path, loaded);

    char message[128];
    std::snprintf(message, sizeof(message), "listening on port %d (verbose=%d, crc=%08X)",
                  port, verbose, compute_checksum(config) & 0xFFFFFFFFu);
    log_line("net", message);

    if (verbose > 1)
    {
        log_line("debug", "verbose mode is on, extra diagnostics enabled");
    }
    return (port > 0) ? 0 : 1;
}
