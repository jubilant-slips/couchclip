# Reference

The details behind the [README](../README.md). What was measured on the TV is in
[findings.md](findings.md).

- [How it works](#how-it-works)
- [Installing](#installing)
- [The button, the card and the phone page](#the-button-the-card-and-the-phone-page)
- [Settings](#settings)
- [SSH key](#ssh-key)
- [HDR](#hdr)
- [Sound](#sound)
- [Tested TVs](#tested-tvs)
- [Status](#status)
- [Build](#build)
- [Layout](#layout)
- [Licenses](#licenses)

## How it works

The TV allows only one capture client, so couchclip is built on PicCap's
capture engine ([hyperion-webos](https://github.com/webosbrew/hyperion-webos),
MIT), and takes PicCap's place if you have lights. One capture feeds both:

- **Ambient** (only with a Hyperion or HyperHDR server set): frames are scaled
  down to the configured size and sent on, as PicCap does.
- **Replay:** a separate, lower-priority thread blends video and UI at 720p and
  pipes NV12 into a GStreamer child (`videoconvert ! rvscale ! rvenc ! splitmuxsink`), which
  keeps rolling 2 s MPEG-TS segments in `/tmp/couchclip`. If replay falls behind
  it repeats or drops replay frames; the capture thread never waits for it.

`tools/couchclip-save.sh 30` joins the newest segments and remuxes them to MP4
without re-encoding.

## Installing

Homebrew Channel unpacks the package and runs nothing from it. So the app does the rest the first time
it is opened, as root through Homebrew Channel: it checks the TV, gives the recorder its rights, starts
it, and links `/var/lib/webosbrew/init.d/70-couchclip` to `run.sh` in the package, which starts the clip
server with the TV. If the recorder does not start, all of that is undone. `install-tv.sh` does the same
from a computer (`app/setup.py`).

While it runs, the clip server looks every 5 seconds whether the package is still the same:

- **Updated:** an update takes the recorder's rights away, so it gives them again and starts the new version.
- **Gone for 30 seconds:** the app was removed. It stops the recorder, takes away the link at boot, frees the
  buffer and turns PicCap back on if CouchClip had turned it off. If the TV is unplugged before that, PicCap
  stays off until you turn it on, with its autostart.

Settings and clips are outside the package, in `/media/developer/couchclip`, so they stay in both cases. Delete
the clips on your phone before you uninstall, if you do not want them.

## The button, the card and the phone page

The package has the CouchClip app, the recorder as its service, and a clip
server that starts both at boot, see [Installing](#installing). Point a remote button at the app, for
example with [Glasshouse](https://github.com/rorygallagher2024/glasshouse)
(Remote, then the button, then CouchClip).

Pressing the button saves the last minute and shows a small card with a QR code
in the top right corner. The line under the code runs out in 20 seconds, and then
the card goes. The buffer is held before the card is drawn, so the card is not in the
clip.

- **With a phone:** scan the code. The card closes, and the phone shows the last 15
  seconds, which can be changed to 30 seconds or the whole minute and shared or
  downloaded.
- **Without one:** the clip is saved anyway. OK, or any other button, puts the card
  away, and it goes by itself when the line has run out. "Saved for later" then says
  that the clip is there.

The phone page also lists the earlier clips, to watch, download or delete one, or
to delete all of them. Add it to the home screen to open it without a code.

The TV keeps the whole minute, about 32 MB, in `/media/developer/couchclip/clips`,
and cuts the shorter lengths as it sends them (`app/mp4cut.py`). Clips may take half
of the space they and the free space make up together, so the TV always keeps at
least as much free as they use. Over that, saving one deletes the oldest, so download
the ones worth keeping. `COUCHCLIP_MAX_MB`, set in `run.sh`, sets a fixed limit
instead.

**Share** opens the phone's share sheet with the clip, to send it in a message or
save it to Photos. Phones only allow that over HTTPS, so the server has the same pages
on port 8096, with a certificate the TV makes for itself (it needs the TV's
`openssl`). The first time, the phone warns about that certificate. Pass the warning,
or follow "Never show this warning" on the page to install it. After that the page
moves to HTTPS by itself, and Share takes one tap, or two if the clip is slow to
arrive. The certificate is only valid for the TV's address and its signing key is
thrown away, so give the TV a fixed address in your router: a new address, or a new
certificate after about two years, means accepting it again.

Firefox for Android does not let a page share files, so there Share downloads the clip
and says how to send it from Firefox's list of downloads (version 138 or later). That
needs no certificate. Firefox on a computer can only download.

**Watch live** plays what is on the TV now, for walking out of the room. The server lists the
recorder's segments as an HTTP Live Stream (`playlist()` in `app/server.py`), so nothing is
encoded a second time, and the TV keeps nothing extra. It has the quality of the clips, runs 10
to 15 seconds behind, and can go back about a minute. The TV has to stay on, and the remote still
decides what plays. Where the recorder gets no picture, live has none either. It always uses port
8095, because iPhones may refuse a stream over the TV's own certificate. The page starts the
stream again when it stops, for example after the recorder restarted. Tried for a few minutes with
an LG B4 and a simulated iPhone: 720p30 with sound, without gaps, and the clip server used under 1%
of the TV's processor. It also worked on the owner's phone. Not tried yet: hours of watching, and protected video.

**Turn off TV**, on the same page, asks once and then puts the TV in standby as the remote does
(`turn_off()`, with `tvpower/power/powerOff`). It waits for a clip that is being saved. Some TVs
answer that it failed and go off all the same, so the server looks at the power state before it
says so. On the B4 the TV went off, and recording and lights came back when it was turned on. The phone cannot turn the TV on again.

There is no separate code for Watch live: a press saves a clip and shows the code for the same page. With
the page on the home screen, no press is needed.

Starting the app takes the TV two to four seconds, so the server keeps it loaded
without a window (`"preload": "full"`) and the button only has to show it.
A TV that is short of memory ends it. The server notices within about 5 seconds and loads it again, but waits
longer each time (10 seconds, up to two minutes) when the TV keeps ending it soon after. A press meanwhile
still works, and takes as long as starting the app does.

The server listens on ports 8095 and 8096. Only the app on the TV can save. Any phone that has
opened a clip gets the link to all of them, can delete them, can watch live, and can turn the TV off; the links hold random
tokens. To shut everyone out, delete `clips/.key` and restart the TV to make a new one. Port 8095 is
plain HTTP, and neither port is meant for the internet, so do not forward them. Clips with AC-3 sound (see [Sound](#sound)) are silent in
Chrome; the phone page says so.

## Settings

Settings are in `/media/developer/couchclip/config.json` on the TV, and survive updates. Restart
the TV after a change. `address` and `port` are the [lighting server](lights.md)'s; without an
`address` it only records.

Setting it up sets `"replay": true` and `"autostart": true`. Other keys, with defaults:
`replay-width` 1280, `replay-height` 720, `replay-fps` 30, `replay-bitrate`
4000000, `replay-seconds` 60, `replay-segment-seconds` 2 (target; actual length follows the encoder GOP, and old segments are pruned by age), `replay-ui-interval`
3 (refresh the UI layer every N frames), `replay-dir` `/tmp/couchclip`,
`replay-encoder-opts` (extra `rvenc` properties), `replay-pipeline` (full
`gst-launch` override; it gets NV12 pictures on its standard input), `replay-hdr` true
([HDR](#hdr) made to look right on an ordinary screen).

The `rvenc` encoder on the B4 refuses anything above 1280x720 at 30 fps. Measured
next to a running PicCap, with made-up frames (`tests/replay_bench.c`):

| Mode | Blending (UI over video) | Encoder |
| --- | --- | --- |
| 720p30 | 28 fps, 16 ms per frame | works; 42.5 fps at most on its own |
| 720p60 | 54 fps, 13 ms | refused |
| 1080p30 | 26 fps, 28 ms | refused |
| 1080p60 | 15 fps, 30 ms | refused |

That was before the blending used NEON (`unicapture/blend.c`), which
[about halved it](findings.md#update-2026-12-19-blending-and-saving) at 720p30.

With real video, sound and the lights on, 720p30 ran at 30 fps and kept the TV
about 60% busy. Reading frames out of graphics memory is the expensive part: a
720p UI grab takes 7 ms plus 13 ms to copy, so it is done every third frame and
the copy is spread over those three frames. A UI that did not change is not
copied. Video costs under 1 ms per frame.

The TV's driver delivers every Nth frame and works N out only when capture
starts. Started on a 60 fps video, it then captured a 30 fps one at 15 fps, for
the lights as well. So the engine compares the rate it gets with the rate of the
video playing, and restarts the capture when they do not fit
(`unicapture/rate_check.c`), about 2.5 seconds after such a change. The lights
keep their last colours for that moment. This runs only with `libvtcapture`.

The engine can only open `libvtcapture` when it runs as an installed service that
Homebrew Channel has elevated; from `/tmp`, for example, it cannot capture the
video layer.

## HDR

Clips are always SDR, so that they look the same in every app and on every phone. While the TV shows
video in HDR, the recorder brightens each picture before the menus, which are SDR, go over it
(`unicapture/hdr.c`). So clips that go from SDR to HDR, menus, and Watch live need nothing else. For SDR it
does nothing. The lights get the picture as it was captured, and HyperHDR corrects that by itself.

The curve fits what was [measured on a B4](findings.md#update-2026-12-31-hdr) with an HDR10 test video,
and a clip of a PS5 looked right. HLG, Dolby Vision and other models may need another one. If HDR clips look
too bright or pale on your TV, set `"replay-hdr": false`, restart the TV, and
[tell us](https://github.com/jubilant-slips/couchclip/issues/new/choose).

## SSH key

Homebrew Channel lets `root` in with the password `alpine` until the TV has an SSH key. With a key,
and after a restart, the password no longer works, and `install-tv.sh` does not ask for one. If you
have no key yet, make one with `ssh-keygen`. Then put it on the TV:

```sh
ssh root@TV_ADDRESS 'mkdir -p -m 700 ~/.ssh && cat >> ~/.ssh/authorized_keys' < ~/.ssh/id_ed25519.pub
```

**Before you restart the TV,** check that the key works, or you lock yourself out. This has to print
`ok` without asking for a password:

```sh
ssh -o PasswordAuthentication=no root@TV_ADDRESS echo ok
```

## Sound

On by default, as 48 kHz stereo AAC. Which device carries the TV's sound differs between models, so
the recorder looks for it (`unicapture/replay_audio.c`):

1. `hw:0,13`, then `hw:0,12` if the TV names it "dsnoop". Those were seen to carry the sound on
   [several models](findings.md#sound-on-other-models). Nothing else is opened: some devices are
   microphones, and opening a wrong one has crashed a TV.
2. It has to run at the right speed for 2.5 seconds. Some give sound twice as fast, or a trickle.
3. While it only gives silence, the next one is tried, after 30 seconds and then less and less often.

If none works, clips are silent and the video is not affected. The same goes while another program
has the device, for example one that copies the TV's sound to a USB DAC.

### No sound?

The phone page says so when a clip has only silence. That is right if nothing was playing.
Otherwise run `./install-tv.sh TV_ADDRESS report` and look at:

- `soundDevice`: the device in use. `null` means that none was found.
- `soundHeard`: whether more than silence came from it.
- `## Sound devices`: what the TV has.
  [Add the report to an issue](https://github.com/jubilant-slips/couchclip/issues/new/choose), so
  that your model can work by itself.

If you know the right device, set `replay-audio-device`, for example to `hw:0,10`, and it is used
without these checks. Do not try one that is called Mic, FARFIELD, WoV, PDM or Feedback, and listen
to a first clip before you share any.

### Turn it off

Then restart the TV:

```sh
ssh root@TV_ADDRESS python3 - <<'EOF'
import json
path = "/media/developer/couchclip/config.json"
with open(path) as f:
    config = json.load(f)
config["replay-audio"] = False
with open(path, "w") as f:
    json.dump(config, f, indent=2)
EOF
```

### Other sound settings

The TV's GStreamer has no AAC encoder, so the engine uses the TV's
`libavcodec.so.59` (`unicapture/replay_aac.c`). A TV without that version, or
`"replay-audio-codec": "ac3"`, records AC-3 instead, which Chrome does not play. The phone page
cannot tell whether an AC-3 clip is silent.
`replay-audio-delay-ms` (default 0) moves the sound later, or earlier if negative.

If the encoder has to restart, the buffer starts over.

## Tested TVs

| Model | webOS | Firmware | Chip | Result |
| --- | --- | --- | --- | --- |
| LG OLED65B4AUA (B4, 2024) | 10.3.2 | 33.31.75 | Realtek RTD2885P | Works: 720p30 with sound, with and without lights. See [Status](#status) for what was not tried |

The encoder that CouchClip uses, `rvenc`, is Realtek's, so expect TVs with another
chip to be refused by the installer. `check` tells. Others have written about their TV in
[issues that start with "TV:"](https://github.com/jubilant-slips/couchclip/issues?q=is%3Aissue+%22TV%3A%22+in%3Atitle);
add yours, whether it works or not.

## Status

Beta. The standalone package, installed with `lights` on the TV above, captured
video and UI, fed HyperHDR and saved a clip with sound, in a run of a few minutes.
After a reboot the lights came on and the save button worked. Installing without
`lights` recorded and saved a clip, and `remove` turned PicCap back on. A clip from
an HDMI device worked too. Installed by Homebrew Channel and set up on the TV's screen,
it replaced 0.3.0, recorded with sound and lights and saved a clip, and an update
started again by itself. After a restart of the TV, recording and the lights came back.
The request that Homebrew Channel uses to remove an app left only the clips and settings, and
turned PicCap back on. 0.4.0 was then installed from Homebrew Channel's own list, and updated
to 0.4.1 there. Standby was tried once, with Turn off TV. Not tried yet: runs of hours.

With the engine inside PicCap, it worked on an LG OLED65B4AUA, webOS 10.3.2,
firmware 33.31.75: 720p30 with sound, next to HyperHDR. With made-up
flashes and beeps (`tests/replay_av_test.c`, `REAL_ENCODER=1`) the TV's recorder
puts the sound within about 10 ms of the picture. Not checked yet: long runs,
protected sources, Bluetooth sound, and the offset with real video, which adds
the TV's own capture delays.

## Build

With Docker, this makes `dist/couchclip-VERSION.tar.gz` with `install-tv.sh`, and the package in it also by
itself, as `.ipk`:

```sh
docker build --platform linux/amd64 -t couchclip-build docker
docker run --rm --platform linux/amd64 -v "$PWD:/work" couchclip-build
```

`-e PICCAP=ON` builds only the engine, under PicCap's service name, to replace the
one inside PicCap by hand.

Without Docker, it uses the same pinned toolchain as upstream hyperion-webos CI:

```sh
curl -LO https://github.com/openlgtv/buildroot-nc4/releases/download/webos-b17b4cc/arm-webos-linux-gnueabi_sdk-buildroot.tar.gz
echo "1f69af43caac4b6898d8f0323c975be60af04abdd1e1c144773072b28c961c20  arm-webos-linux-gnueabi_sdk-buildroot.tar.gz" | sha256sum -c -
tar xf arm-webos-linux-gnueabi_sdk-buildroot.tar.gz -C /opt
/opt/arm-webos-linux-gnueabi_sdk-buildroot/relocate-sdk.sh
export PATH=/opt/arm-webos-linux-gnueabi_sdk-buildroot/bin:$PATH
cmake -S capture -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_TOOLCHAIN_FILE=/opt/arm-webos-linux-gnueabi_sdk-buildroot/share/buildroot/toolchainfile.cmake
cmake --build build -j
```

Outputs: `build/hyperion-webos` and `build/lib*_backend.so`.

## Layout

| Path | What |
| --- | --- |
| `capture/` | hyperion-webos fork; replay code in `unicapture/replay.c` |
| `app/` | The card on the TV, the clip server and the phone page |
| `tools/install-tv.sh` | Install or remove a package on a TV; `app/setup.py` is its half on the TV |
| `scripts/ipk.py` | Makes the package, and the list that Homebrew Channel reads |
| `tools/tv-report.sh` | What `check` and `report` run on the TV. It only reads |
| `tools/couchclip-save.sh` | Save the last N seconds as MP4 |
| `tools/replay-config.example.json` | The replay settings, with their defaults |
| `tests/replay_host_test.c` | Host test for replay pacing and encoder restarts |
| `tests/app_test.py`, `tests/setup_test.py`, `tests/report_test.py` | Tests of the clip server, the installer and the report (need Docker) |
| `tests/ts2mp4_test.py` | Test of the MP4 converter: the same clip from parts as from one file, and its memory |
| `tests/blend_test.c` | Host test that the NEON blending gives what libyuv gives. Only an ARM computer tests the NEON code |
| `tests/hdr_test.c` | Host test of the HDR correction: its curve, every pixel value, and greys measured on a TV |
| `tests/log_test.c` | Host test of the recorder's own log |
| `tests/capture_test.c` | Host test of the capture loop, with and without lights, and of restarting the video capture. `tests/run.sh tsan` runs it under ThreadSanitizer |
| `tests/tv-live-test.sh` | Run a build on the TV in PicCap's place for a while, then restart PicCap |
| `docs/findings.md` | What was measured on the TV, and how its hardware behaves |
| `tests/run.sh` | All host tests, including sound and picture sync (needs Docker) |

## Licenses

[MIT](../LICENSE). It includes or is built with other people's work, which keeps its
own license:

| What | License |
| --- | --- |
| `capture/`, from [hyperion-webos](https://github.com/webosbrew/hyperion-webos) | [MIT](../capture/LICENSE), webOS Brew |
| `capture/tv-native-apis/` | [Unlicense](../capture/tv-native-apis/LICENSE) |
| `app/qr.js`, from [Glasshouse](https://github.com/rorygallagher2024/glasshouse) | MIT, Rory Gallagher, in the file |
| `capture/third_party/ffmpeg-5.0/`, headers only | [LGPL 2.1](../capture/third_party/ffmpeg-5.0/COPYING.LGPLv2.1), FFmpeg |
| [libyuv](https://github.com/lemenkov/libyuv), in the built recorder | [BSD](../licenses/libyuv.txt) |
| [flatcc](https://github.com/dvidelabs/flatcc), in the built recorder | [Apache 2.0](../licenses/flatcc.txt) |

Packages carry the licenses of what is in the recorder in `licenses/`. FFmpeg itself
is not included: the recorder uses the TV's copy.
