#!/bin/sh
# Cumulative CPU microseconds so far: per project-rain container (cgroup v2
# usage_usec), host Nginx worker, docker-proxy, and host total. Take one before
# and one after a run; the difference divided by deliveries is the cost of a
# delivery. Run on the droplet, needs no sudo.
for c in $(docker ps --format '{{.Names}}' | grep project-rain); do
  id=$(docker inspect -f '{{.Id}}' $c)
  echo "$(echo $c | sed 's/project-rain-//; s/-1$//') $(awk '/usage_usec/{print $2}' /sys/fs/cgroup/system.slice/docker-$id.scope/cpu.stat)"
done
t=0; for p in $(pgrep -f 'nginx: worker' | head -1); do t=$(awk '{print ($14+$15)*10000}' /proc/$p/stat); done; echo "host_nginx $t"
t=0; for p in $(pgrep docker-proxy); do t=$((t + $(awk '{print ($14+$15)*10000}' /proc/$p/stat))); done; echo "docker_proxy $t"
awk '/^cpu /{print "host_busy", ($2+$3+$4+$7+$8)*10000; print "host_total", ($2+$3+$4+$5+$6+$7+$8+$9)*10000}' /proc/stat
