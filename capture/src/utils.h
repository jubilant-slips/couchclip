#pragma once

#include <stdint.h>

uint64_t getticks_us();
// Keeps a log that is not empty as PATH.1, before a new one takes its place.
void keep_old_log(const char* path);
