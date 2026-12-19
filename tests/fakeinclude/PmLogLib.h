// Stands in for the TV's logger, to test src/log.c on a computer.
#pragma once
typedef void* PmLogContext;
typedef int PmLogLevel;
#define PmLogGetContext(name, context) ((void)(name), (void)(context))
#define _PmLogMsgKV(...) ((void)0)
