#!/usr/bin/env bash
# Keep resource samples visible in CI even if a compiler fails.
while true; do
    echo "=== build resources $(date -u +%FT%TZ) ==="
    free -m
    df -h "${RUNNER_TEMP:-/tmp}"
    cat /sys/fs/cgroup/memory.events 2>/dev/null || true
    ps -eo pid,comm,rss --sort=-rss | head -n 9
    sleep 60
done
