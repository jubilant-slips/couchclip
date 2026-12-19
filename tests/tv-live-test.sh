#!/bin/sh
# Run a couchclip build in PicCap's place for SECONDS, then restart PicCap.
#
#   tv-live-test.sh TAG SECONDS UI_INTERVAL [orig]
#
# Runs on the TV as root. Build with PICCAP=ON scripts/build.sh, and unpack the
# package into /tmp/couchclip-test/pkg first.
# "orig" runs PicCap's own binary instead, to measure its normal frame rate.
# The build is bind-mounted over PicCap's folder in a private mount namespace,
# so PicCap's files never change. PicCap is restarted when the time is up, when
# the build exits, when memory or the ambient rate gets too low, or when
# /tmp/couchclip-test/stop exists. Logs go to /tmp/couchclip-test/TAG/. Start it
# with setsid and nohup so that losing the SSH connection cannot stop it.
T=/tmp/couchclip-test; D=/media/developer/apps/usr/palm/services/org.webosbrew.piccap.service; B=$D/hyperion-webos
TAG=$1; SECS=$2; L=$T/$TAG; mkdir -p $L; exec >$L/ctl.log 2>&1
hh(){ curl -s -m 3 -X POST -d '{"command":"serverinfo","tan":1}' http://127.0.0.1:8090/json-rpc | python3 -c 'import sys,json;d=json.load(sys.stdin)["info"];print("hyperhdr",[(p.get("origin"),p.get("active"),p.get("visible")) for p in d.get("priorities",[])])'; }
mem(){ awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
OUR=
restore(){ trap - EXIT INT TERM HUP; echo "$(date +%T) restoring"
 [ -n "$OUR" ] && kill -INT $OUR 2>/dev/null; i=0; while [ -n "$OUR" ] && kill -0 $OUR 2>/dev/null && [ $i -lt 8 ]; do sleep 1; i=$((i+1)); done
 [ -n "$OUR" ] && kill -0 $OUR 2>/dev/null && { echo "forced kill"; kill -9 $OUR; sleep 1; }
 echo "clean stop took ${i}s"; luna-send -n 1 -f luna://org.webosbrew.piccap.service/isRunning '{}' >/dev/null 2>&1; sleep 4
 P=$(pidof hyperion-webos); echo "piccap pid $P"; cat /proc/$P/mountinfo | grep -c couchclip; md5sum $B $D/config.json; hh; echo "mem $(mem)"; echo DONE; }
trap restore EXIT; trap 'exit 1' INT TERM HUP
P=$(pidof hyperion-webos); [ -n "$P" ] || { echo "piccap not running"; exit 1; }
rm -rf $T/inst; cp -r $T/pkg $T/inst; cp $D/services.json $T/inst/
python3 - $P $D $T $3 <<'PY'
import json,sys
p,d,t,ui=sys.argv[1:]
c=json.load(open(d+'/config.json')); r=json.load(open(t+'/pkg/replay-config.example.json')); r['replay-ui-interval']=int(ui); r['replay-audio']=True; assert r['replay-pipeline']==''; c.update(r); json.dump(c,open(t+'/inst/config.json','w'))
env=[e for e in open('/proc/%s/environ'%p,'rb').read().split(b'\0') if b'=' in e]
open(t+'/env','wb').write(b'\0'.join(env))
open(t+'/launch.py','w').write("import os\ne=dict(x.split(b'=',1) for x in open('%s/env','rb').read().split(b'\\0'))\nos.chdir('/')\nos.execve('%s/hyperion-webos',['%s/hyperion-webos','-v'],e)\n"%(t,d,d))
PY
echo "baseline mem $(mem)"; hh
kill -INT $P; i=0; while kill -0 $P 2>/dev/null && [ $i -lt 8 ]; do sleep 1; i=$((i+1)); done; kill -0 $P 2>/dev/null && kill -TERM $P && sleep 2; kill -0 $P 2>/dev/null && { echo "piccap did not stop"; exit 1; }
echo "$(date +%T) piccap stopped after ${i}s"
if [ "$4" = orig ]; then python3 $T/launch.py >$L/run.log 2>&1 & else unshare -m sh -c "mount --make-rprivate / && mount --bind $T/inst $D && exec python3 $T/launch.py" >$L/run.log 2>&1 & fi
OUR=$!; sleep 6; grep -c couchclip /proc/mounts; ls -la /proc/$OUR/exe
t=6; while [ $t -lt $SECS ]; do
 kill -0 $OUR 2>/dev/null || { wait $OUR; echo "BUILD EXITED rc=$? at ${t}s"; OUR=; exit 1; }
 m=$(mem); echo "t=$t mem=$m segs=$(ls /tmp/couchclip/seg*.ts 2>/dev/null | wc -l) ring_kb=$(du -sk /tmp/couchclip 2>/dev/null | cut -f1) rss_kb=$(awk '/VmRSS/{print $2}' /proc/$OUR/status)"
 [ $m -lt 90 ] && { echo "LOW MEMORY"; exit 1; }
 [ $((t%60)) -eq 6 ] && hh; [ -f $T/stop ] && exit 0
 F=$(grep -o 'Framerate: [0-9.]*' $L/run.log | tail -3 | awk '{s+=$2;n++} END{if(n)printf "%.1f",s/n}'); PI=$(pgrep -P $OUR gst-launch | head -1); echo "  fps=$F $(top -b -n 2 -d 3 -p $OUR${PI:+,$PI} | awk '/^top/{n++} n==2 && /hyperion|gst/{printf "%s cpu=%s res=%s ",$12,$9,$6}')"
 LOW=$(awk -v f="${F:-30}" -v l="${LOW:-0}" 'BEGIN{print (f<18)?l+1:0}'); [ "$4" != orig ] && [ $LOW -ge 4 ] && { echo "AMBIENT LOW"; exit 1; }
 sleep 6; t=$((t+10)); done; exit 0
