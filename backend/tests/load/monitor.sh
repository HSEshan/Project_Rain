#!/bin/sh
# Resource samples on the box under test, one line every INTERVAL seconds.
# Run on the droplet: sh monitor.sh 5 > monitor.log
# Columns: time, host CPU busy % since the last line, host memory available
# (MB), load average, then CPU% and memory per project-rain container.
INTERVAL=${1:-5}
prev=$(awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8+$9, $5+$6}' /proc/stat)
while true; do
  ts=$(date +%H:%M:%S)
  now=$(awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8+$9, $5+$6}' /proc/stat)
  busy=$(echo "$prev $now" | awk '{t=$3-$1; i=$4-$2; print (t>0)?int(100*(t-i)/t):0}')
  prev=$now
  avail=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  load=$(cut -d' ' -f1 /proc/loadavg)
  containers=$(docker stats --no-stream --format '{{.Name}}={{.CPUPerc}}/{{.MemUsage}}' \
    | grep project-rain | sed 's/project-rain-//; s/-1=/=/; s/ \/ [0-9.]*[GM]iB//' | tr '\n' ' ')
  echo "$ts busy=${busy}% avail=${avail}MB load=$load $containers"
  sleep "$INTERVAL"
done
