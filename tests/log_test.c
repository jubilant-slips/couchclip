// Host test for the recorder's own log: several threads, and it stays small.
#include "log.h"
#include <assert.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define LINES 4000

static void* writer(void* name)
{
    for (int i = 0; i < LINES; i++) {
        INFO("thread %s line %d, long enough to fill the file a few times over ..........", (const char*)name, i);
    }
    return NULL;
}

// Every line is whole. Returns how many there are.
static int lines_of(const char* path, char* last)
{
    char line[400];
    int n = 0;
    FILE* f = fopen(path, "r");
    assert(f);
    while (fgets(line, sizeof(line), f)) {
        assert(line[10] == 'T' && strstr(line, "Z hyperion-webos ") && line[strlen(line) - 1] == '\n');
        strcpy(last, line);
        n++;
    }
    fclose(f);
    return n;
}

int main(void)
{
    char dir[] = "/tmp/log-test-XXXXXX", path[64], old[70], last[400];
    struct stat st;
    assert(mkdtemp(dir) && freopen("/dev/null", "w", stderr));
    snprintf(path, sizeof(path), "%s/recorder.log", dir);
    snprintf(old, sizeof(old), "%s.1", path);

    WARN("before the file"); // goes nowhere
    log_to_file(path);
    DBG("not at this level");
    ERR("first");
    assert(lines_of(path, last) == 1 && strstr(last, " ERR {} main: first"));
    log_to_file(path); // the recorder starts again: the earlier lines stay
    assert(lines_of(path, last) == 1);

    pthread_t a, b;
    pthread_create(&a, NULL, writer, "a");
    pthread_create(&b, NULL, writer, "b");
    pthread_join(a, NULL);
    pthread_join(b, NULL);
    INFO("last");
    assert(lines_of(old, last) > 1000 && lines_of(path, last) > 0 && strstr(last, "main: last"));
    assert(stat(path, &st) == 0 && st.st_size < LOG_FILE_MAX);
    assert(stat(old, &st) == 0 && st.st_size < LOG_FILE_MAX + 400);
    printf("ok   recorder log\n");
    return 0;
}
