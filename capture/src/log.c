#include "log.h"
#include "utils.h"
#include <PmLogLib.h>
#include <pthread.h>
#include <stdint.h>
#include <sys/time.h>
#include <time.h>

uint64_t start = 0;
PmLogContext context;
LogLevel current_log_level = Info;

void log_init(void)
{
    PmLogGetContext("hyperion-webos", &context);
}

void log_set_level(LogLevel level)
{
    current_log_level = level;
}

// The TV's logger blocks a program that logs a lot (NL_LOG_BLOCKED, webOS 10), and a
// service has no stderr. So the recorder keeps its own log, in the same format.
static pthread_mutex_t file_lock = PTHREAD_MUTEX_INITIALIZER;
static char file_path[512];
static FILE* file;

void log_to_file(const char* path)
{
    pthread_mutex_lock(&file_lock);
    if (file != NULL) {
        fclose(file);
    }
    snprintf(file_path, sizeof(file_path), "%s", path);
    file = fopen(file_path, "ae");
    pthread_mutex_unlock(&file_lock);
}

static void write_file(const char* level, const char* text)
{
    pthread_mutex_lock(&file_lock);
    if (file != NULL) {
        struct timeval now;
        struct tm utc;
        char when[32];
        gettimeofday(&now, NULL);
        gmtime_r(&now.tv_sec, &utc);
        strftime(when, sizeof(when), "%Y-%m-%dT%H:%M:%S", &utc);
        fprintf(file, "%s.%06ldZ hyperion-webos %s {} %s\n", when, (long)now.tv_usec, level, text);
        fflush(file);
        if (ftell(file) >= LOG_FILE_MAX) {
            char old[sizeof(file_path) + 2];
            snprintf(old, sizeof(old), "%s.1", file_path);
            fclose(file);
            rename(file_path, old);
            file = fopen(file_path, "ae");
        }
    }
    pthread_mutex_unlock(&file_lock);
}

void log_printf(LogLevel level, const char* module, const char* fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    const char* level_str;
    const char* color_str;

    if (start == 0)
        start = getticks_us();

    if (level == Debug) {
        level_str = "DBG";
        color_str = "\x1b[34m";
    } else if (level == Info) {
        level_str = "INFO";
        color_str = "\x1b[36m";
    } else if (level == Warning) {
        level_str = "WARN";
        color_str = "\x1b[33m";
    } else {
        level_str = "ERR";
        color_str = "\x1b[31m";
    }

    char formatted[1024];
    int prefix = snprintf(formatted, 1024, "%s: ", module);

    if (prefix < 0 || prefix > 1024) {
        // This shall only happen if module is 1020 characters long.
        fprintf(stderr, "Log message truncated...\n");
        return;
    }

    vsnprintf(formatted + prefix, 1024 - prefix, fmt, args);

    _PmLogMsgKV(context, (PmLogLevel)level, 0, level == Debug ? NULL : level_str, 0, NULL, NULL, formatted);

    if (level <= current_log_level) {
        write_file(level_str, formatted);
        fprintf(stderr, "%10.3fs %s[%4s %-20s]\x1b[0m %s\n", (getticks_us() - start) / 1000000.0, color_str, level_str, module, formatted + prefix);
    }

    va_end(args);
}
