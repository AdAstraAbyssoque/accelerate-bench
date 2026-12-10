#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <unistd.h>

/* Install the parent-death signal after setpriv has changed credentials. */
int main(int argc, char **argv) {
    char *end = NULL;
    long expected;
    if (argc < 3) return 124;
    errno = 0;
    expected = strtol(argv[1], &end, 10);
    if (errno || !end || *end || expected < 1 || expected > INT_MAX) return 124;
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) != 0) return 125;
    if (getppid() != (pid_t)expected) return 125;
    execvp(argv[2], &argv[2]);
    return 126;
}
