#pragma once

// Very small key/value configuration store, no STL on purpose.

enum
{
    CONFIG_MAX_ENTRIES = 16,
    CONFIG_KEY_LEN = 32,
    CONFIG_VALUE_LEN = 64
};

struct ConfigEntry
{
    char key[CONFIG_KEY_LEN];
    char value[CONFIG_VALUE_LEN];
};

struct Config
{
    ConfigEntry items[CONFIG_MAX_ENTRIES];
    int count;
};

void config_init(Config* config);

int config_set(Config* config, const char* key, const char* value);

const char* config_get(const Config* config, const char* key);

// Returns number of loaded entries or a negative error code.
int config_load(Config* config, const char* path);

int config_save(const Config* config, const char* path);
