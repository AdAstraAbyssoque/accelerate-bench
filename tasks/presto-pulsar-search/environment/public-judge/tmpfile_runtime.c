/* Cairo's PostScript backend calls libc tmpfile(), which ignores TMPDIR.
 * Keep temporary streams inside the judge-provided per-invocation directory.
 * The stream is unlinked immediately and has normal read/write/seek behavior. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
FILE *tmpfile(void) {
    const char *directory = getenv("TMPDIR");
    char *name = NULL;
    if (!directory || directory[0] != '/') { errno = EINVAL; return NULL; }
    if (asprintf(&name, "%s/.cairo-tmp-XXXXXX", directory) < 0) return NULL;
    int descriptor = mkostemp(name, O_CLOEXEC);
    if (descriptor < 0) { int error = errno; free(name); errno = error; return NULL; }
    if (unlink(name) < 0) { int error = errno; close(descriptor); free(name); errno = error; return NULL; }
    free(name);
    FILE *stream = fdopen(descriptor, "w+b");
    if (!stream) { int error = errno; close(descriptor); errno = error; }
    return stream;
}
FILE *tmpfile64(void) { return tmpfile(); }
