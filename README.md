# tv-replay

Save the last 15 to 60 seconds of what is on a rooted LG webOS TV, like a
console's share button, while PicCap and HyperHDR ambient lighting keep running.

The TV allows only one capture client, so tv-replay is built into PicCap's
capture engine ([hyperion-webos](https://github.com/webosbrew/hyperion-webos),
MIT). One capture feeds two outputs:

- **Ambient:** frames are scaled down to PicCap's configured size and sent to
  HyperHDR exactly as before.
- **Replay:** a separate, lower-priority thread blends video and UI at 720p and
  pipes I420 into a GStreamer child (`rvscale ! rvenc ! splitmuxsink`), which
  keeps rolling 2 s MPEG-TS segments in `/tmp/tvreplay`. If replay falls behind
  it repeats or drops replay frames; the capture thread never waits for it.

`tools/tvreplay-save.sh 30` joins the newest segments and remuxes them to MP4
without re-encoding.

## Layout

| Path | What |
| --- | --- |
| `capture/` | hyperion-webos fork; replay code in `unicapture/replay.c` |
| `tools/tvreplay-save.sh` | Save the last N seconds as MP4 |
| `tools/replay-config.example.json` | Replay keys to merge into PicCap's `config.json` |
| `tests/replay_host_test.c` | Host test for replay pacing and encoder restarts (with `tests/audio_stub.c`) |
| `capture/unicapture/audio.c` | TV sound capture (ALSA `hw:0,10`) and AAC encoding via the TV's own libavcodec |
| `tests/tv-live-test.sh` | Run a build on the TV in PicCap's place for a while, then restart PicCap |
| `tools/ts2mp4.py` | Remux joined segments (H.264 + AAC) to MP4 on the TV |

## Configuration

Replay is off unless `"replay": true` is in PicCap's config
(`/media/developer/apps/usr/palm/services/org.webosbrew.piccap.service/config.json`)
or `--replay` is passed on the command line. Other keys, with defaults:
`replay-width` 1280, `replay-height` 720, `replay-fps` 30, `replay-bitrate`
4000000, `replay-seconds` 60, `replay-segment-seconds` 2 (target; actual length follows the encoder GOP, and old segments are pruned by age), `replay-ui-interval`
3 (refresh the UI layer every N frames), `replay-dir` `/tmp/tvreplay`,
`replay-encoder-opts` (extra `rvenc` properties), `replay-pipeline` (full
`gst-launch` override; with audio, ADTS AAC arrives on fd 3), `replay-audio`
true, `replay-audio-devices` `hw:0,10|hw:0,12`, `replay-audio-bitrate` 128000.

Audio: the TV's output mix is read from the ALSA loopback `hw:0,10` and
encoded to AAC in-process with the TV's `libavcodec.so.59` (dlopen'd; headers
in `capture/third_party/ffmpeg-5.0`). The audio sample count is the replay
clock, so video is paced against it and the two cannot drift. If no device or
encoder is available, replay runs video-only.

The `rvenc` encoder on the B4 is limited to 1280x720 at 30 fps.

## Build

Uses the same pinned toolchain as upstream hyperion-webos CI:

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

## Status

Prototype. Tested on an LG OLED65B4AUA, webOS 10.3.2, firmware 33.31.75:
`rvenc` encodes 720p at about 43 fps; CPU video+UI blend at 720p reached about
15 fps in a single thread, which is why replay blends on its own thread.
Live test on the B4 (0.1.3 + quoted pipeline): replay held 720p30 with 0
encoder restarts while feeding HyperHDR at 24-25 fps (PicCap alone: ~25);
about 1.1 cores with `replay-ui-interval` 3; 60 s buffer about 33 MB.

Live test with sound (0.2.1, 6 min, YouTube): 30 fps encoded, 0 encoder
restarts, sound in every clip (48 kHz stereo AAC), audio/video lip-sync
looked right to the owner, no drift growth between 3 and 6 min. HyperHDR fed at
about 26 fps (PicCap alone about 29.5 in that run); frame acquire (15-17 ms)
is the hotspot. About 1.4 cores total, ring about 35 MB, 60 s clip about
32 MB. Clips are whole segments, so they run up to about 2 s long.

Not yet done: the Sling-button picker, QR delivery and Glasshouse
integration; trimming clips to exact length; tests in Stremio, the browser
and long runs.

Nothing is installed on the TV yet: every run so far was a temporary test.
Numbers, TV details and open issues: [docs/findings.md](docs/findings.md).
