# For AI agents

CouchClip saves the last minute of what is on a rooted LG webOS TV, and shows a QR code so a
phone can pick a length and share it. It is for people who want to send clips to family and
friends, so assume the person you help may not know webOS, SSH or GStreamer.

The [README](README.md) is for them. This file is for you, whether you help someone
[install or fix it](#helping-someone-use-it) or [work on the code](#working-on-the-code).
Details are in [docs/reference.md](docs/reference.md), lights in [docs/lights.md](docs/lights.md),
and measurements in [docs/findings.md](docs/findings.md).

## Rules

- **Ask before you change the TV.** `check` and `report` only read. Installing, removing,
  editing settings, restarting the TV and deleting clips each need the person's yes.
- **One capture app at a time.** Never start PicCap, or another program that captures the screen,
  while CouchClip is installed, and never start the recorder next to a running PicCap. One of
  them loses the video.
- **Do not root a TV for them.** Point them to <https://www.webosbrew.org/rooting/>. It can go
  wrong, and it is their decision.
- **Do not guess the sound device.** Some are microphones, and opening a wrong one can crash the TV.
  The recorder finds it by itself. See [Sound](docs/reference.md#sound).
- **Reports become public.** Show the person what is in one before it goes into an issue, and let
  them post it or say that you may. Never post `config.json`, `clips/.key`, `clips/.tls-*.pem` or
  raw TV logs: only the report has private values taken out.
- **Say what is not known.** One model has been tried. A passing `check` means that the parts are
  there, not that it works.

## Helping someone use it

### Install

Someone without a computer can add the list in the [README](README.md#with-only-the-tv) to Homebrew
Channel, and open the app, which does steps 4 and 5. With one:

1. Ask for the TV's model and address, and whether they use PicCap, Hyperion or HyperHDR.
2. Check that `ssh root@TV_ADDRESS true` works. If not: SSH is turned on in Homebrew Channel's
   settings. If it asks for a password, the person types it. It is `alpine` until they change it or
   add an [SSH key](docs/reference.md#ssh-key).
3. Get the package from [Releases](https://github.com/jubilant-slips/couchclip/releases) and check
   it against its `.sha256`. If there is no release, [build one](docs/reference.md#build). The
   installer does not work from a plain checkout, because the recorder has to be compiled.
4. Run `./install-tv.sh TV_ADDRESS check`, and read `## Result` at the end. Stop if something is
   missing. No `rvenc` means that this TV cannot run it, and no setting changes that.
5. Install:

   | They have | Command |
   | --- | --- |
   | No ambient lights | `./install-tv.sh TV_ADDRESS` |
   | PicCap, and want to keep their lights | `./install-tv.sh TV_ADDRESS lights` |
   | PicCap, and do not need the lights | Turn off PicCap and its autostart, then the first one |

   It worked if it ends with `clip server running`. With lights it also prints `lights: connected
   to`. If it fails, it puts PicCap back by itself.
6. Check the line that starts with `sound:`. If no device was found, clips are silent: see
   [No sound?](docs/reference.md#no-sound)
7. They point a remote button at the app `io.github.jubilantslips.couchclip`, for example with Glasshouse.
8. Wait a minute for the buffer to fill, then have them press it, scan the code, and play the clip.
9. Offer to help them say how their TV did in a
   [new issue](https://github.com/jubilant-slips/couchclip/issues/new/choose). That is the most
   useful thing for others, also when it did not work.

### Fix

Run `./install-tv.sh TV_ADDRESS report` first, **before anyone restarts the TV**: the recorder's
logs do not survive that. It saves `couchclip-report-DATE.txt` in the current folder. Read
`## Result`, then `## CouchClip`, then the logs.

| What you see | Likely cause | What to do |
| --- | --- | --- |
| Card: "Nothing to save" (`off`) | No new segment for 10 s: the recorder is starting, stopped, or its encoder fails | `recorder` and `buffer` in the report, then the encoder log |
| Card: "PicCap is on" (`piccap`) | PicCap runs and CouchClip does not record | Turn PicCap and its autostart off, restart the TV. For lights, install with `lights` |
| Card: "The TV is out of space" (`full`) | Under 200 MB free, also after old clips were deleted | Delete clips or an app |
| Card: "CouchClip is not running" (`none`) | Nothing answers on port 8095 | Clip server log |
| Card: "The clip was not saved" (`failed`) | Joining or converting the clip failed | `Last failed save` and the clip server log |
| `elevated` is false, or no `videoBackend` | Homebrew Channel did not give the recorder its rights. The clip server tries again every two minutes | Install again. Update Homebrew Channel if that does not help |
| No picture but the menus are there, or the reverse | One of the two capture libraries does not work on this model | Report it: this is per model |
| Phone: "The TV did not turn off" | The TV refused standby, and was still on afterwards | `turn off:` in the clip server log has its answer. The remote still works |
| Clip without sound | Nothing was playing, the TV's device is not known, or another program has it | `soundDevice` and `soundHeard` in the report, then the sound recorder log. An older `replay-audio` or `replay-audio-device` in the settings still counts |
| Clips of HDR video too bright or pale | The correction was measured on one model, with HDR10 | `"replay-hdr": false` in the settings, and report the model. See [HDR](docs/reference.md#hdr) |
| Silent only in Chrome | The TV has no `libavcodec.so.59`, so the sound is AC-3 | Nothing to fix. It plays in VLC |
| Phone cannot open the link | Other network, guest Wi-Fi, or a new TV address | Same Wi-Fi, and a fixed address in the router |
| The certificate warning is back | The TV's address changed, or about two years passed | Accept it again. Give the TV a fixed address |
| No Share button | HTTPS is not up (needs `openssl` on the TV), or the browser cannot share files | Clip server log. Download still works |
| Lights flicker, and clips miss the video | PicCap captures too. The report then says `running, and captures by itself`, and the recorder logs `Permission denied` | Install again with `lights`, which turns off PicCap's own `autostart` |
| Lights stopped | PicCap was opened, or the lighting server does not answer | `connected` in the report, then [docs/lights.md](docs/lights.md) |
| Old clips disappeared | Meant to happen: the oldest go when clips pass their limit | `COUCHCLIP_MAX_MB` below |

### On the TV

| Path | What |
| --- | --- |
| `/media/developer/apps/usr/palm/services/io.github.jubilantslips.couchclip.service/` | The programs: recorder, clip server and `setup.py`. Replaced by updates |
| `/media/developer/couchclip/config.json` | Settings, kept by updates. [All keys](docs/reference.md#settings) |
| `/media/developer/couchclip/clips/` | Saved clips, with `.index.json`, `.key` (links) and `.tls-*.pem` (certificate) |
| `/media/developer/couchclip/server.log` | Clip server log |
| `/media/developer/couchclip/install-error.txt` | Why the last install failed |
| `/media/developer/couchclip/piccap-off` | There while CouchClip has taken over from PicCap |
| `/tmp/couchclip/` | The last minute, in memory, with `encoder.log` and `arecord.log` |
| `/var/lib/webosbrew/init.d/70-couchclip` | Starts it with the TV: a link to `run.sh` |

App `io.github.jubilantslips.couchclip`, recorder service the same with `.service`, ports 8095 (HTTP)
and 8096 (HTTPS). There is no `-` in it, as in the GitHub name, because the TV refuses that in a service. Up to 0.3.0 the app was `org.couchclip.app`, and its programs were in
`/media/developer/couchclip`. Setting up a later version removes both, and a button for the old app has to
be pointed at the new one.

### How storage works

- The recorder keeps about 60 seconds in 2-second segments in `/tmp/couchclip`, which is memory
  (about 35 MB), so it does not wear the TV's storage.
- A press hard-links those segments, then joins them to one MP4 of about 32 MB, without encoding
  again. The TV always saves the whole minute; 15 and 30 seconds are cut while they are sent.
- Before and after each save, `make_room()` in `app/server.py` deletes the oldest clips while all
  of them take more than half of (clips + free space). The newest always stays. There is no age
  limit, and a clip that was downloaded is treated like any other.
- `COUCHCLIP_MAX_MB` sets a fixed limit instead. Export it in `run.sh` on the TV, which an update
  overwrites.
- `remove` keeps the clips and settings.

## Working on the code

Read [CONTRIBUTING.md](CONTRIBUTING.md) for tests, pull requests and releases, and the
[layout](docs/reference.md#layout) for what is where.

- The tests need Docker and no TV. Run those for what you changed, and add to them.
- You cannot see from the tests whether something works on a TV. Say so in the pull request, or
  ask the person to try it.
- `capture/` is C with CMake, for a 32-bit ARM TV. `time_t` has 32 bits there.
- The capture thread feeds the lights and must never wait for the recording.
- `app/index.html` runs on the TV: plain ES5, no libraries. `app/server.py` and `app/setup.py` use
  only Python's standard library. `tools/tv-report.sh` must run in BusyBox `sh` and only read.
- Homebrew Channel runs nothing of ours when it installs, updates or removes the app. Opening the app
  does the rest (`setUp()` in `app/index.html`, `start()` in `app/setup.py`), and the clip server
  watches for a new package or none (`watch_package()`). Leave nothing behind that still runs or breaks
  the boot, because [their repository](https://github.com/webosbrew/apps-repo) does not take such apps.
- Phones can do two things to the TV: delete clips, and turn it off. Both are a POST behind the key.
- Only `/api/` on the TV itself may save. Keep the check in `from_tv_app()`, and keep every link
  behind a random token.
- Users see what the card and the phone page say, so write it for someone holding a remote.
- If you change how the card or the phone page looks, the pictures in `docs/media/` are out of
  date. [docs/demo](docs/demo/README.md) says how they are made.
- Keep the README short and for people. Details go in `docs/`, and what agents need goes here.
