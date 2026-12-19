#pragma once
#include <stdarg.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

// Shorthand for PmLogLevel: https://github.com/openwebos/pmloglib/blob/master/include/public/PmLogLib.h.in#L163
typedef enum {
    Error = 3,
    Warning = 4,
    Info = 6,
    Debug = 7,
} LogLevel;

void log_init(void);
void log_set_level(LogLevel level);
// Also log to this file. At LOG_FILE_MAX it becomes PATH.1, and a new one starts.
void log_to_file(const char* path);
#define LOG_FILE_MAX (256 * 1024)
void log_printf(LogLevel level, const char* module, const char* fmt, ...) __attribute__((format(printf, 3, 4)));

#define LOG(level, ...) log_printf(level, __func__, __VA_ARGS__)
#define ERR(...) LOG(Error, __VA_ARGS__)
#define WARN(...) LOG(Warning, __VA_ARGS__)
#define INFO(...) LOG(Info, __VA_ARGS__)
#define DBG(...) LOG(Debug, __VA_ARGS__)

#ifdef __cplusplus
}
#endif
