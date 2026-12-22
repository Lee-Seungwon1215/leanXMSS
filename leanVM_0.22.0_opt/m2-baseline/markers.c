#include <os/signpost.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static os_log_t log_handle;
static os_signpost_id_t interval;
static int marker_fd = -1;
static const char marker[197] = {0};

void m2_mark_begin(void) {
    if (!log_handle) {
        log_handle = os_log_create("org.leanvm.m2", OS_LOG_CATEGORY_POINTS_OF_INTEREST);
        marker_fd = open("/dev/null", O_WRONLY | O_CLOEXEC);
        if (marker_fd < 0) abort();
        fprintf(stderr, "M2_MARKER_FD\t%d\n", marker_fd);
    }
    interval = os_signpost_id_generate(log_handle);
    os_signpost_interval_begin(log_handle, interval, "M2Measured");
    // System Call Trace can delimit the same interval when the unified log is unavailable.
    if (write(marker_fd, marker, 193) != 193) abort();
}

void m2_mark_end(void) {
    if (write(marker_fd, marker, 197) != 197) abort();
    os_signpost_interval_end(log_handle, interval, "M2Measured");
}
