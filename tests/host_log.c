// Stands in for capture/src/log.c, which needs the TV's PmLogLib.
#include "log.h"

void log_printf(LogLevel level, const char* module, const char* fmt, ...)
{
    if (level > Info) {
        return;
    }
    va_list args;
    va_start(args, fmt);
    fprintf(stderr, "[%s] ", module);
    vfprintf(stderr, fmt, args);
    fputc('\n', stderr);
    va_end(args);
}
