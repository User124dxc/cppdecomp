#include "config.h"

#include "util.h"

#include <cstdio>
#include <cstring>

void config_init(Config* config)
{
    if (config == nullptr)
    {
        return;
    }
    config->count = 0;
    std::memset(config->items, 0, sizeof(config->items));
}

int config_set(Config* config, const char* key, const char* value)
{
    if (config == nullptr || key == nullptr || value == nullptr)
    {
        return -1;
    }
    for (int i = 0; i < config->count; ++i)
    {
        if (std::strcmp(config->items[i].key, key) == 0)
        {
            std::strncpy(config->items[i].value, value, CONFIG_VALUE_LEN - 1);
            config->items[i].value[CONFIG_VALUE_LEN - 1] = '\0';
            return 0;
        }
    }
    if (config->count >= CONFIG_MAX_ENTRIES)
    {
        return -2;
    }
    ConfigEntry* entry = &config->items[config->count];
    std::strncpy(entry->key, key, CONFIG_KEY_LEN - 1);
    entry->key[CONFIG_KEY_LEN - 1] = '\0';
    std::strncpy(entry->value, value, CONFIG_VALUE_LEN - 1);
    entry->value[CONFIG_VALUE_LEN - 1] = '\0';
    config->count += 1;
    return 0;
}

const char* config_get(const Config* config, const char* key)
{
    if (config == nullptr || key == nullptr)
    {
        return nullptr;
    }
    for (int i = 0; i < config->count; ++i)
    {
        if (std::strcmp(config->items[i].key, key) == 0)
        {
            return config->items[i].value;
        }
    }
    return nullptr;
}

int config_load(Config* config, const char* path)
{
    if (config == nullptr || path == nullptr)
    {
        return -1;
    }
    std::FILE* file = std::fopen(path, "r");
    if (file == nullptr)
    {
        return -3;
    }

    char line[CONFIG_KEY_LEN + CONFIG_VALUE_LEN + 8];
    int loaded = 0;
    while (std::fgets(line, sizeof(line), file) != nullptr)
    {
        trim(line);
        if (line[0] == '\0' || line[0] == '#' || line[0] == ';')
        {
            continue;
        }
        char* separator = std::strchr(line, '=');
        if (separator == nullptr)
        {
            continue;
        }
        *separator = '\0';
        trim(line);
        char* value = separator + 1;
        trim(value);
        if (line[0] == '\0')
        {
            continue;
        }
        if (config_set(config, line, value) == 0)
        {
            loaded += 1;
        }
    }
    std::fclose(file);
    return loaded;
}

int config_save(const Config* config, const char* path)
{
    if (config == nullptr || path == nullptr)
    {
        return -1;
    }
    std::FILE* file = std::fopen(path, "w");
    if (file == nullptr)
    {
        return -3;
    }
    for (int i = 0; i < config->count; ++i)
    {
        std::fprintf(file, "%s=%s\n", config->items[i].key, config->items[i].value);
    }
    std::fclose(file);
    return config->count;
}
