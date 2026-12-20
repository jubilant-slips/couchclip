#!/usr/bin/env python3
"""The report on a made-up TV: run in tests/Dockerfile."""
import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile

T = tempfile.mkdtemp()
BIN, D = T + "/bin", T + "/media/developer/couchclip"
SERVICES = T + "/media/developer/apps/usr/palm/services/"
OURS = SERVICES + "org.couchclip.app.service"
KEY, TOKEN = "aB-_" * 4, "CLIP234" * 2  # made up, as long as real ones
PRIVATE = ["192.168.7.42", "lamp-server.home", "SERIAL123", "a4:36:c7:01:02:03", "fe80::a636:c7ff:fe01:203",
           "2001:db8:1:2:3:4:5:6", KEY, TOKEN, "NetflixTitle", "HomeWifi", "PRIVATE KEY", ".tls-"]
engine = None


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)


def run(what, **env):
    env = dict(os.environ, COUCHCLIP_TEST_ROOT=T, PATH=BIN + ":" + os.environ["PATH"], **env)
    with open("tools/tv-report.sh") as f:  # as ssh does it
        p = subprocess.run(["sh", "-s", what], stdin=f, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=60, env=env)
    assert p.returncode == 0, p.stdout
    return p.stdout.decode()


def gst(*lacking):
    """gst-launch, which names the first element that it does not have."""
    write(BIN + "/gst-launch-1.0", """#!/bin/sh
[ "$1" != --version ] || { echo gst-launch-1.0; echo "GStreamer 1.24.0"; exit; }
case " %s " in *" $1 "*) e=$1 ;; *) e=$3 ;; esac
echo "WARNING: erroneous pipeline: no element \\"$e\\""; exit 1
""" % " ".join(lacking), 0o755)


try:
    # A TV that was never touched: an answer, and no errors.
    gst("rvenc", "rvscale")
    out = run("check")
    assert "cannot record" in out and "element rvenc, the video encoder" in out and "rvscale" in out, out
    assert "element h264parse" not in out and "Homebrew Channel\n" in out, out
    out = run("report")
    assert "not running" in out and "(none found in" in out and "No such file" not in out, out

    # One that has everything.
    gst()
    write(T + "/var/run/nyx/device_info.json", '{\n  "product_id": "OLED65B4AUA",\n  "serial_number": "SERIAL123",\n'
          '  "wifi_addr": "a4:36:c7:01:02:03",\n  "board_type": "K24_ATSC"\n}\n')
    pcm = "00-10: MARS PCM : MARS PCM : capture 1\n00-12: MARS DSNOOP : MARS DSNOOP : capture 1\n"
    for more, device in (("00-13: MARS CAPTURE_TEST : MARS CAPTURE_TEST : capture 1\n", "hw:0,13"), ("", "hw:0,12"),
                         ("00-13: Mic Capture : Mic Capture : capture 1\n", "hw:0,12")):
        write(T + "/proc/asound/pcm", pcm + more)
        assert re.search("TV sound:? +" + device, run("check")), run("check")
    write(T + "/proc/asound/pcm", "01-00: MARS2 FARFIELD : MARS PCM : capture 1\n")
    assert "no known device" in run("check"), run("check")
    write(T + "/var/run/nyx/os_info.json", '{\n  "core_os_release": "10.3.2-33",\n'
          '  "webos_manufacturing_version": "33.31.75"\n}\n')
    write(SERVICES + "org.webosbrew.hbchannel.service/elevate-service", "")
    for lib in ("libvtcapture.so.1", "libhalgal.so.0", "gstreamer-1.0/libgstrtk.so"):
        write(T + "/usr/lib/" + lib, "")
    os.makedirs(SERVICES + "org.webosbrew.piccap.service")
    out = run("check")
    assert "This TV has the parts" in out and "PicCap is on" not in out and "Settings" not in out, out
    for value in ("OLED65B4AUA", "K24_ATSC", "10.3.2-33", "33.31.75", "libvtcapture.so.1"):
        assert value in out, (value, out)
    write(SERVICES + "org.webosbrew.piccap.service/config.json", '{"autostart": false}')
    assert "PicCap is on" not in run("check")
    write(SERVICES + "org.webosbrew.piccap.service/config.json", '{"address": "", "autostart": true}')
    out = run("check")
    assert "captures when started" in out and "PicCap is on" in out, out
    os.remove(SERVICES + "org.webosbrew.piccap.service/config.json")
    write(T + "/var/lib/webosbrew/init.d/piccapautostart", "")
    assert "PicCap is on" in run("check")

    # Installed, with private things wherever they could be.
    shutil.copytree("app", D + "/app")
    write(D + "/app/version.txt", "1.2.3\n")
    write(D + "/config.json", json.dumps({"address": "lamp-server.home", "port": 19400, "replay": True}))
    write(D + "/clips/.key", KEY)
    write(D + "/clips/.tls-192.168.7.42.pem", "-----BEGIN PRIVATE KEY-----")
    write(D + "/clips/replay-20261219-120000-1-60s.mp4", "")
    write(D + "/server.log", "GET /r/%s/clips\nGET /C/%s from 192.168.7.42\nsave: remux failed\n" % (KEY, TOKEN))
    write(D + "/install-error.txt", "the recorder did not start\n")
    write(T + "/tmp/couchclip/encoder.log", "ERROR: from element rvenc0: no memory\n")
    write(T + "/tmp/couchclip/encoder.log.1", "ERROR: an earlier one, sent to 192.168.7.42\n")
    write(T + "/tmp/couchclip/seg000001.ts", "x")
    def said(time, text, program="hyperion-webos"):
        return "2026-12-19T%sZ [51.02] user.info %s [] %s\n" % (time, program, text)
    os.makedirs(T + "/var/log")
    with gzip.open(T + "/var/log/dbg-log.0.gz", "wt") as f:
        f.write(said("11:00:00", "hyperion-webos INFO {} main: Starting up (version: 1.2.2)...")
                + said("11:00:01", "capture ERR {} vtDriver.cpp: first run failed: 11") * 3)
    write(T + "/var/log/dbg-log", "\x01" + said("12:00:00", "joined HomeWifi", "wifi")
          + said("12:00:01", "NetflixTitle next to hyperion-webos", "sam")
          + said("T12:00:02Z", "hyperion-webos INFO {} main: Starting up (version: 1.2.3)...")
          + said("12:00:03", "hyperion-webos INFO {} http://lamp-server.home:8090 a4:36:c7:01:02:03 fe80::a636:c7ff:fe01:203")
          + said("12:00:04", "hyperion-webos INFO {} to 2001:db8:1:2:3:4:5:6")
          + said("12:00:05", "hyperion-webos INFO {} replay: composed 29.9 fps") * 500)
    asked = T + "/asked"
    write(BIN + "/luna-send", "#!/bin/sh\ntouch %s\necho '{\"videoBackend\": \"libvtcapture\", \"framerate\": 29.5}'\nsleep 5\n"
          % asked, 0o755)
    out = run("report")
    assert "not running" in out and not os.path.exists(asked), "asking for the status starts the recorder"
    os.makedirs(OURS)
    shutil.copy(shutil.which("sleep"), OURS + "/hyperion-webos")
    engine = subprocess.Popen([OURS + "/hyperion-webos", "600"])
    out = run("report")
    for value in ("1.2.3", "      3 capture ERR {} vtDriver.cpp: first run failed: N", "Starting up (version: 1.2.3)", "save: remux failed", "no memory", "an earlier one", "did not start",
                  '"address": "[hidden]"', '"port": 19400', '"framerate": 29.5', "1 segments", "T12:00:02Z", "rtk"):
        assert value in out, (value, out)
    for value in PRIVATE:
        assert value not in out, (value, out)
    start = out[out.index("from its last start"):out.index("Recorder, latest")]
    assert "1.2.3" in start and "1.2.2" not in start, out
    assert out.count("replay: composed") == 5 and len(out) < 60000, out

    # The recorder's own log goes on where the TV blocks it, next to what the TV has of the library.
    write(T + "/tmp/couchclip/recorder.log.1", "2026-12-19T12:00:02.5Z hyperion-webos INFO {} main: Log opened by version 1.2.3\n")
    write(T + "/tmp/couchclip/recorder.log", "2026-12-19T12:30:00.5Z hyperion-webos ERR {} too late for the TV, 192.168.7.42\n")
    out = run("report")
    start = out[out.index("from its last start"):out.index("Recorder, latest")]
    assert "Log opened by version 1.2.3" in start and "too late for the TV, [address]" in start, out
    assert "      1 hyperion-webos ERR {} too late" in out and "      3 capture ERR {}" in out, out
    assert "Starting up" not in out and "lamp-server" not in out, out

    # Lights on the TV itself: that says something, and is not private.
    write(D + "/config.json", '{"address":"127.0.0.1","port":19400}')
    assert '{"address":"127.0.0.1","port":19400}' in run("report")
    print("ok   report")
finally:
    if engine:
        engine.kill()
        engine.wait()
    shutil.rmtree(T)
