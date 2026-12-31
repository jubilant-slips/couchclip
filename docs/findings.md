# Findings from the TV

## Hardware and software

- LG OLED65B4AUA (B4, 2024), board K24_ATSC, webOS TV 10.3.2
  (Rockhopper 10.3.2-33), kernel 5.4.268.
- SoC: Realtek RTD2885P, 4x Cortex-A55 at up to 1.8 GHz, Mali-G57 MC1.
- **32-bit userspace** (armv7 hard-float, `/lib/ld-linux.so.3`) running on an
  aarch64 kernel.
- RAM: 1.69 GB usable. About 430 MB is available with Chromium open, and swap
  is in use.
- `/tmp` is tmpfs (716 MB nominal; it shares RAM). `/media` is eMMC ext4 with
  3.4 GB free.
- Tools on the TV: gst-launch-1.0 (GStreamer 1.24), python3, node, busybox,
  curl. No ffmpeg.

## Capture

- Video plane: `libvtcapture` (`/dev/video60`). **One client at a time.**
  When a second client opens it, the kernel log shows the first client's
  device being closed.
- UI plane: `libhalgal` (`HAL_GAL_CaptureFrameBuffer`, ARGB).
- PicCap 0.5.3 runs hyperion-webos (commit 00c932f) with these settings:
  libvtcapture + libhalgal, 384x216 NV12 at 30 fps, priority 150, sending to
  HyperHDR at 127.0.0.1:19400.

## Encoder

- GStreamer `rvenc` ("Realtek Video Encoder"):
  - H.264 only; output caps at most 1280x720 and 30 fps.
  - `target-bitrate` defaults to 3.65 Mbps.
  - Keyframe every 20 frames.
- Plain system-memory NV12 input into `rvenc` fails on the first frame. Input has to go
  through `rvscale` into `video/x-raw(memory:DMABuf)`.
- Throughput (videotestsrc → rvscale → rvenc):
  - about 43 fps at 720p with a cheap source;
  - 20.7 fps with the CPU-drawn "ball" pattern, which was limited by the
    source, not the encoder.
- Available: `rawvideoparse`, `splitmuxsink` (with `muxer-factory` and
  `max-files`), `mpegtsmux`, `mp4mux`, `tsdemux`.

## Second capture next to PicCap (60 s)

- Command: `hyperion-webos -x 1280 -y 720 -f 30 -b libvtcapture -u libhalgal -r -s -t -v`.
- Frame rate: 14.5 fps on average (10 to 15.2).
- Time per frame: about 22 ms to convert (UI ARGB → NV12) and about 15 ms to
  process (alpha extraction and blend).
- CPU: about 70% of one core.
- PicCap lost the video device while the test ran. It got it back after the
  first run. After a second, short run, its process exited.

## What follows from this

- Replay has to live in the same process as the HyperHDR capture: a fork of
  hyperion-webos.
- The cost of blending on the CPU is the thing to reduce. That means caching
  the UI layer and skipping the blend when the UI layer is fully transparent or
  fully opaque.

## Update 2026-12-18: live tests

These are about 0.2.1, which recorded AAC sound through the TV's `libavcodec`
(`capture/unicapture/audio.c` in commit `5571e99`). The recorder after it used
`arecord` and GStreamer's AC-3 encoder, and now encodes AAC again, with AC-3 as the
fallback, see the [reference](reference.md#sound). Since then the clips also
play on a phone, the app is installed on the TV, one press gives every length, and
a refused capture reports an error.

### What works in 0.2.1 (6-minute run, YouTube playing, PicCap replaced)

| | Result |
| --- | --- |
| Video | 1280x720, 29.7-30.2 fps encoded (mean 29.99), 358 repeated frames, 0 encoder restarts |
| Sound | 48 kHz stereo AAC, about 131 kbps. Lip-sync looked right to the owner |
| Ambient feed | mean 26.3 fps, dips to 21. PicCap alone just before: about 29.5 |
| CPU | capture process 77-92% of a core, `gst-launch` about 56% |
| Memory | 23 MB + 10 MB RSS, 60 s ring about 35 MB; at least 384 MB stayed available |
| Clips | 15/30/60 s saved at about 3 and 6 minutes; up to about 2 s longer than asked |

The sound track is 50-59 ms shorter than the video in every clip, with no growth
between 3 and 6 minutes.

### Permissions

PicCap's Luna role is tied to the executable path, so a copy run from `/tmp` is
refused ("Invalid permissions for org.webosbrew.piccap.service") and video
capture then crashes. For tests, `tests/tv-live-test.sh` bind-mounts the build
over PicCap's folder in a private mount namespace: only the test process sees
it, PicCap's files are untouched, and PicCap is restarted at the end.

### Encoder input

- NV12 piped straight into `rvscale` encodes as noise at 19-39 Mbps. I420 through
  `videoconvert` into `rvscale` with DMABuf output is clean and honours the
  bitrate.
- `video/x-raw(memory:DMABuf)` must be quoted in a shell pipeline.
- `tsdemux` does not link to `h264parse ! mp4mux` here, hence `tools/ts2mp4.py`.
- Segments follow the 20-frame GOP, so they are pruned by age, not by count.

### Sound

- `hw:0,10` is the digital output mix (S16_LE, 48 kHz, stereo). One client at a
  time; `btaudiosrc` names the same device, so Bluetooth output may compete.
- `hw:0,12` gives the same sound and can be read at the same time as `hw:0,10`.
- `hw:0,13` (`MARS CAPTURE_TEST`) carries it too. Read for 5 seconds next to `hw:0,12`, while the
  recorder had `hw:0,10` and YouTube played: both gave 240000 frames at the same level, with a
  correlation of 1.000 (20 December 2026).
- Installed with the device on `auto`, the recorder chose `0,13` within a few seconds. A clip saved a
  minute later had 57.9 s of video and of sound, at 30 fps and without encoder restarts. Packets of
  silence are 6 to 23 bytes there, and of sound over 300, which is how a silent clip is recognised.
- `hw:1,0` ("FARFIELD") looks like the microphone. Do not use it.
- The stream needs `snd_pcm_start()`; `snd_pcm_wait()` does not start it.
- GStreamer has no AAC encoder element, but `libavcodec.so.59` does: about 15%
  of a core at 160 kbps.

### Sound on other models

What others found, read on 20 December 2026. Not tried with CouchClip:

| TV | Device | Source |
| --- | --- | --- |
| OLED C6 (o26, webOS 26) | `hw:0,13`, also for HDMI and when muted. `0,10` and `0,12` are static when read as stereo, and opening `hw:1,1` (SpeakerFeedback) crashed the TV | [lgtv_research](https://github.com/shanewastaken/lgtv_research) |
| OLED B6 (k26, webOS 26) | `hw:0,13` | [WEBOS-USB-AUDIO, issue 5](https://github.com/ohmybahgosh/WEBOS-USB-AUDIO/issues/5) |
| 43UR8050 (k8lpn, webOS 25) | `hw:0,13` | [webos-usb-dac-audio](https://github.com/Quadry92/webos-usb-dac-audio) |
| A Realtek TV, model not given | `hw:0,13` | [webos-audiostream-remote](https://github.com/nickvsnetworking/webos-audiostream-remote) |
| OLED C1 (o20n, webOS 6) | `hw:0,12`, named "Capture for dsnoop" | [webos-usb-dac-audio](https://github.com/Quadry92/webos-usb-dac-audio) |

WEBOS-USB-AUDIO also found devices that run at twice the speed, or only give a trickle, while the TV
does not use them itself. Its idea to check the speed is used here.

### Not tested yet

- Stremio, the browser and Glasshouse sounds; TV speakers and Bluetooth output.
- Runs longer than 6 minutes, standby and resume, HDMI inputs.
- Playing a clip on a phone.
- Installing it on the TV. Every run so far was temporary.

### Open issues

- The ambient feed is about 11% slower than PicCap alone. The "acquire" step
  takes 15-17 ms per frame at 720p, against about 2 ms at PicCap's 384x216.
- `couchclip-save.sh export` removes its snapshot, so one press gives one length.
- `libvtcapture.cpp` returns success when creating the capture driver throws, so
  a refused permission ends in a crash instead of an error message.

### Logs

- Programs log to `/var/log/dbg-log`, which is in memory and gone after a restart. The
  TV turns it over every few minutes and keeps three or so older parts.
- The TV's logger blocks a program that logs a lot. The last line then is
  `NL_LOG_BLOCKED`. It blocked the recorder one second after a start. So the recorder
  has its own log, `recorder.log` next to the segments, of at most twice 256 kB.

## Update 2026-12-19: blending and saving

Measured on the TV, with the recorder, sound and lights running. The first two rows are
`tests/replay_bench.c` with made-up frames and no encoder, next to the installed recorder.

| | Before | After |
| --- | --- | --- |
| Preparing a 720p picture with UI over a third of it | 11.8 ms, 42% of a core in all | 5.3 to 6.1 ms, 25% |
| The same, video only | 5.4 ms, 25% | 4.7 ms, 22% |
| Most memory to convert a minute (33 MB) to MP4 | 104 MB, and a 33 MB joined copy in `/tmp` | 39 MB, no joined copy |
| Time to convert it | 2.2 s | 2.3 s |
| YouTube playing, without UI: capture process | 72% of a core, 3,330 context switches/s | 66%, 2,650 |
| The same: `gst-launch` | 60%, 6,840 | 62%, 6,470 |
| Sound minus picture (`replay_av_test`, `REAL_ENCODER=1`) | -19 ms | -32 ms |

- libyuv has no NEON `BlendPlane`, so it blended one pixel at a time (`BlendPlaneRow_C`).
  `unicapture/blend.c` gives the same result. It only helps while some UI is on screen.
- 1.4 MB pictures went through a 64 kB pipe to the encoder. It is 1 MB now.
- The live rows are one sample of 25 s each, so small differences mean little.
- The sound offset depends on where the flash falls in a 33 ms frame, and changes with every start.
  On a computer, four starts of each version gave -4 to -23 ms before and +2 to -31 ms after.
- Through the save button's server: an answer after 0.15 s, and the clip (49 s) ready after 4 s.
- On a computer, `ts2mp4.py` was not slower than `ffmpeg -c copy` (0.13 s and 0.12 s), so another
  language would not make saving faster.
- Not measured: the memory of the preloaded app, and why `gst-launch` needs 60% of a core
  (measured [later](#update-2026-12-31-where-the-cpu-goes)).

## Update 2026-12-19: the countdown on the card

What a moving countdown on the card costs, with the recorder, sound and lights running. One press
each, so small differences mean little. The busy figures are for all four cores.

| Countdown | Captured before | While the card is up | Busy before, and with the card |
| --- | --- | --- | --- |
| Ring, moving on every frame | 30 fps | 25.6 to 30 fps | 66%, 93% |
| Ring, once a second | 30 fps | 26.3 to 30 fps, at the rate again after the save | 62 to 65%, 67 to 71% |
| Line, one pixel at a time (12 a second) | 25 fps, the video's own rate | 24 to 25 fps | 51%, 61% |

- The card has the line: a ring is about 1,080 pixels around, so once a second it visibly jumps.
- In the recorded picture the line never moved more than 2 of 720p's pixels at once.
- The line was not measured with a 30 fps video.

## Update 2026-12-20: Watch live

On the OLED65B4AUA, webOS 10.3.2, with lights on:

- 40 s of the live stream, read from the TV over the network: 1200 pictures and 1875 sound
  packets, 1280x720 at 30 fps with AAC, with even steps across all segments.
- Every segment in the list was 2.000 s long.
- While it was read, the clip server took under 1% of a core by `top`, and the recorder 47-55%.
- With a made-up source, an iPhone simulator played 11 s behind it.
- `tvpower/power/powerOff` with reason `remoteKey` turned the TV off. Turned on with the remote, it
  had not rebooted, and recording and lights came back by themselves.
- The newest segment is empty until GStreamer first writes to it, so its start time cannot be
  read then.

## Update 2026-12-31: where the CPU goes

On the OLED65B4AUA, webOS 10.3.2, recording with lights while Chromium played a 720p video. 15 s
samples, in percent of one core:

| | |
| --- | --- |
| Recorder and `gst-launch` together | about 115% |
| `gst-launch`: reading pictures from the pipe | 26%, of which 23% in the kernel |
| `gst-launch`: `videoconvert` and `rvscale` | 30% |
| `gst-launch`: `rvenc` | 1% |

- The encoder itself costs almost nothing, so a lower bitrate would not help.
- Reading took 2.6 reads and 1,382 page faults per picture, and converting another 483. A picture is
  337 pages. It did not fit the 1 MB pipe, so GStreamer copied the parts together, and glibc gets
  anything over 512 kB from the kernel each time in a 32-bit program.
- With a 2 MB pipe and glibc keeping its memory, the same steps in a 32-bit ARM container (glibc 2.36,
  GStreamer 1.22, no `rvscale` or `rvenc`) went from 1,060 to 55 page faults per picture.
- The recorder swaps pictures between its threads now, where it copied them up to three times.
  `tests/replay_bench.c` on an ARM computer, percent of one core, two runs each: video only 5.8 to
  3.6, a full-screen app 5.8 to 4.4, UI over part of the video 5.5 to 5.0.
- On the TV, 40 s each, minutes apart, with the same live video at 30 fps in a Chromium window:

  | | Before | After |
  | --- | --- | --- |
  | Recorder | 61% of a core | 54% |
  | `gst-launch` | 69% | 45% |
  | Page faults per second, `gst-launch` | 41,400 | 10,700 |
  | Whole TV busy | 75% | 64% |
  | Memory, recorder and `gst-launch` | 23 and 12 MB | 26 and 17 MB |

  Lights and clips stayed at 30 fps. The minute recorded after it had 1,800 evenly spaced pictures and
  sound. Not tried with it: HDMI, standby, and hours of use.
- What is left of `gst-launch` is mostly `videoconvert` and `rvscale` (28%), and of the recorder one
  thread at 25%.
- By thread, 15 s, percent of one core: `queue0` (`videoconvert` and `rvscale`) 30, capture 25,
  AAC 18, waiting for the next picture 11, blending and writing 9.
- `com.webos.service.videooutput/getStatus` says `connected` for a video in a Chromium window that is
  not full screen.

### Four more savings

On the same TV after a restart, 40 s each, a minute apart, with the same 720p test video in a Chromium window
and a UI that stood still:

| | Before | After |
| --- | --- | --- |
| Recorder and `gst-launch` | 104% of a core | 52% |
| `queue0` (`videoconvert` and `rvscale`) | 27% | 6% |
| Capture | 23% | 10% |
| AAC | 10% | 6% |
| Waiting for the next picture | 11% | 3% |
| Blending and writing | 14% | 7% |

On the Home screen, without video, it took 41%. Lights and clips stayed at 30 fps. 40 s of the recording had
1,200 evenly spaced pictures with the right colours and UI, and sound; the change from Chromium to Home
was clean. Not tried: a UI that keeps moving, and hours of use.

- **HDMI:** a PS5 at 2560x1440, 60 Hz, HDR10 took 47%. A minute of the recording had 1,800 evenly spaced
  pictures, and sound. Capture restarted at the switch to HDMI and was back in about 2 s.
- **Standby:** after about a minute suspended, recording, UI capture and lights came back within 5 s of waking,
  in the same process. Video and sound followed once something played.
- While Chromium started a video after that, up to 15 s of the recording had repeated pictures. Not
  compared with the version before.
- **HDR clips were dark and flat.** The recorder had no HDR conversion. HyperHDR corrects the colours for the
  lights only. See [HDR](#update-2026-12-31-hdr).

- **NV12 without conversion.** `rvscale` scales in hardware and takes only DMA memory: its library has
  the message `non-dma in src buf`. `rawvideoparse` hands on ordinary memory, which is why NV12 encoded
  as noise. `videoconvert` takes the memory that `rvscale` offers, so it is needed for the copy, not
  for the conversion. The TV has no `liborc`, so converting is slow. With NV12 on both sides and
  another transfer function in the output caps, it copies through its fast path. Checked with the TV's
  own GStreamer in an emulated container: every byte the same. On an ARM computer without ORC, 1.3 ms
  per picture became 0.07. `rvenc` writes no colour information either way.
- **`aac_coder=fast`.** The default, `twoloop`, took about 1.6 times the CPU over seven samples at
  160 kbps, and three times with the TV's `libavcodec`, emulated. The result was closer to the
  original in all seven (SDR, which is not the same as how it sounds), at about the same size.
- **Waiting for a picture** asked the driver every millisecond. It now sleeps through three quarters of
  the usual time between pictures first: about 290 times a second at 30 fps, and as quick to notice.
- **A UI that stays the same** is no longer copied. One row in 8 is compared, others each time, so
  a change of 8 rows shows at once and a smaller one within 8 grabs (0.8 s). Every 5 s it is copied
  even so. While the UI keeps changing, this saves nothing.

### A crash can lock the graphics engine

A test build that crashed about a second after each start, 15 times in a row, left the TV's graphics engine
locked by a process that was gone (`[SE]GET Command Queue FAIL` in `dmesg`). Until the TV is
restarted, `HAL_GAL_Init` fails, so clips and lights have the video without the UI. The capture
library used a function of the recorder by a C++ name that nobody has. `scripts/check_backends.py`
checks for that in every build now.

### Do not use the TV's own screen encoder

`libhal_venc` (`HAL_VENC_*`) can encode the screen without any copying, and
[webos-jetkvm](https://github.com/sundermann/webos-jetkvm) uses it on some Realtek TVs. Tried once here,
with the recorder stopped and a video playing: `Open`, `Connect`, `SetParam` and
`RegisterEncoderCallback` returned 0, and `HAL_VENC_Start` froze the whole TV until it was restarted.

## Update 2026-12-31: HDR

On the OLED65B4AUA, webOS 10.3.2, with a made-up test video of known colours in the TV's browser, once as
HDR10 (HEVC, BT.2020, PQ, 1,000 nits) and once as SDR. Compared with what the recorder made of it:

| Sent, nits | 6 | 22 | 72 | 124 | 210 | 353 | 588 | 973 | 1,608 and more |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Y in PQ, as sent | 72 | 96 | 120 | 132 | 144 | 156 | 168 | 180 | 192 to 235 |
| Y as captured | 35 | 55 | 88 | 111 | 137 | 165 | 195 | 220 | 226 |

- **Captured pictures are what the panel shows, not what the source sent** (`DISPLAY_OUTPUT` in
  `libvtcapture.cpp`). In HDR the TV has already taken PQ out and mapped the brightness: they fit gamma 2.2
  with full scale at about 1,000 nits, and a BT.709 matrix. The same colour gave the same result on every
  page of the test, but all pages were about equally bright.
- So ordinary white in HDR, about 200 nits, is captured at 55%, where an SDR screen expects nearly 100%. That is
  what looks dark and flat.
- **Labelling clips as HDR is wrong here.** A player would take PQ out a second time. It would also treat the
  menus, and any SDR part of the clip, as HDR.
- **Converting when saving** would mean encoding a minute again on the TV, and leave Watch live dark.
- **Converting while recording** (`unicapture/hdr.c`) takes two tables of 33 and 32 bytes, 16 pixels at a time
  with NEON. On an ARM computer the recorder went from 2.9% to 3.9% of a core with video only, and from 4.8% to
  5.4% with UI over part of it (`tests/replay_bench.c`, `HDR=1`). The mean error against the
  colours as sent, brought to BT.709 with the same curve, went from 0.13 to 0.03 (of 1), over the 203 colours that
  SDR can show.
- On the TV, 25 s each: 49% of a core for the recorder and `gst-launch` with Chromium in SDR, 56% with a PS5 in
  HDR10. The thread that corrects and blends went from 5% to 10%. Recording stayed at 30 fps,
  and a clip of the PS5 looked right to the owner on a phone.
- SDR is captured with the TV's picture settings in it too: in Filmmaker mode, white came out at Y 206 instead of
  235, and yellowish. Clips are not corrected for that.
- `dynamicRange` in the picture settings became `hdr` 0.24 s after `videooutput` said `HDR10`, and `sdr` 0.3 s
  before it said `none`. For the PS5 it became `hdrALLM` 4.6 s after `HDR10`, so a clip of that moment could start
  uncorrected.
- Not tried: HLG, Dolby Vision, other picture modes, and the TV's dynamic tone mapping
  on scenes of very different brightness.
