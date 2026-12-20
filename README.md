<h1 align="center"><img src="app/assets/icon130.png" width="72" alt=""><br>CouchClip</h1>

<p align="center"><b>Did you see that?! Press a button, and send the last minute of your TV to family and friends.</b><br>
A console-style share button for rooted LG TVs.</p>

<p align="center"><img src="docs/media/demo.webp" width="900" alt="A cartoon squirrel is caught on TV. A button on the remote brings up a small QR code. An iPhone opens the clip, plays it, and saves it to Photos from the share sheet. Then it taps Watch live, and shows what is on the TV."></p>

<p align="center"><sub>The card and the phone page are the real ones, on a simulated iPhone. The TV is drawn around them. Film: <a href="https://peach.blender.org/about/">Big Buck Bunny</a>, © Blender Foundation, <a href="https://creativecommons.org/licenses/by/3.0/">CC BY 3.0</a>.</sub></p>

- **It is always ready.** Your TV remembers the last minute of whatever is on. You press *after* the good bit.
- **Nothing to install on your phone.** Scan the code, pick 15 seconds, 30 seconds or a minute, and tap Share.
- **Leave the room and keep watching.** Your phone can show what is on the TV live, and turn the TV off if you are not
  coming back.
- **It stays at home.** No account and no cloud. Clips go from your TV to your phone over your own Wi-Fi.
- **It tidies up after itself.** The oldest clips make way for new ones, so your TV does not fill up.
- **It works with ambient lights.** It can feed Hyperion or HyperHDR while it records.

> [!IMPORTANT]
> **Do you use PicCap, Hyperion or HyperHDR for ambient lights?** Only one app at a time can capture an LG TV's
> screen, so CouchClip has to take PicCap's place. It copies PicCap's settings and keeps your lights going. Install
> it [with `lights`](#2-install-it), or say yes when the app asks, and do not open PicCap afterwards. [More about lights](docs/lights.md)

## Will it work on my TV?

You need an LG TV that is [rooted](https://www.webosbrew.org/rooting/) and has
[Homebrew Channel](https://github.com/webosbrew/webos-homebrew-channel), and a particular video encoder that only
some LG TVs have. This is a beta, and **only one model has been tried so far**:

| TV | webOS | Works? |
| --- | --- | --- |
| LG B4 (OLED65B4AUA, 2024) | 10.3.2 | ✅ Picture, sound, lights and HDMI |
| Yours? | | [Check it](#1-check-your-tv), then [tell us](https://github.com/jubilant-slips/couchclip/issues/new/choose) or [see what others found](https://github.com/jubilant-slips/couchclip/issues?q=is%3Aissue+%22TV%3A%22+in%3Atitle) |

The encoder belongs to TVs with a Realtek chip, so expect a no on others. The check tells you without changing
anything on the TV.

Not tried yet: protected video, and days of use.

## Get started

There are two ways. Both end up the same, and you can switch between them.

### With only the TV

1. In Homebrew Channel, open the settings, choose **Add repository**, and enter:

   ```text
   https://raw.githubusercontent.com/jubilant-slips/couchclip/homebrew/repo.json
   ```
2. Go back, and install **CouchClip** from the list. Updates show up there too.
3. Open CouchClip. It checks whether your TV can run it, and sets itself up when you say so. If PicCap is on, it offers
   to keep your lights going.

Then [pick a button](#3-pick-a-button).

### With a computer

You need a computer with a terminal (Mac, Linux, or WSL on Windows), and SSH turned on in Homebrew Channel's settings.
If it asks for a password, that is `alpine`, unless you changed it. Anyone on your network can try that one too, so
[use an SSH key instead](docs/reference.md#ssh-key) when you can.

Would you rather have an AI agent do it with you? Point it at [AGENTS.md](AGENTS.md).

### 1. Check your TV

Download the package from [Releases](https://github.com/jubilant-slips/couchclip/releases), unpack it, and open a
terminal in its folder. Replace `TV_ADDRESS` with your TV's IP address:

```sh
./install-tv.sh TV_ADDRESS check
```

### 2. Install it

Pick one:

```sh
./install-tv.sh TV_ADDRESS          # you have no ambient lights
```

```sh
./install-tv.sh TV_ADDRESS lights   # you use PicCap for ambient lights
```

### 3. Pick a button

Point a button of your remote at the **CouchClip** app, for example with
[Glasshouse](https://github.com/rorygallagher2024/glasshouse).

## Using it

**Press the button** when something good happened. A small card with a QR code comes up in the corner, and the last
minute is saved. The card is never in the clip.

<img src="docs/media/phone.png" width="260" align="right" alt="The phone page: the clip, a choice of 15 seconds, 30 seconds or 1 minute, Share, Download, a small Watch live button, and a list of recent clips with a bin next to each.">

**Phone at hand?** Scan the code. Pick a length, then Share or Download.

**No phone?** Press OK, or just leave it. The clip is saved, and waits for you in the list on your phone.

**Leaving the room?** Tap Watch live on the phone page to take what is on with you, anywhere on your Wi-Fi. The TV has to
stay on, and the phone is 10 to 15 seconds behind it. Streaming apps that protect their video may show a black picture.
Not coming back? Turn off TV is under the picture.

**Keep the page.** Add it to your phone's home screen, and you can open your clips and Watch live without a code.

**The first time you share**, your phone warns that the connection is not private. Phones only allow sharing over
HTTPS, and your TV makes its own certificate for that. Continue past the warning. The page also tells you how to get
rid of it for good. Give your TV a fixed address in your router, or the warning comes back when the address changes.

**On Firefox**, Share works by way of a download.

<br clear="right">

## Where do my clips go?

| | Where | How long |
| --- | --- | --- |
| **The last minute**, always being recorded | The TV's memory, about 35 MB | Overwritten all the time, and gone when the TV restarts |
| **Clips you save**, about 32 MB each | The TV's storage | Until you delete them, or they are the oldest and space is needed |
| **Clips you share or download** | Your phone, or wherever you sent them | Up to you |

**What is deleted by itself?** Clips may use up to half of the space they and the TV's free space make up together.
Over that, saving a new clip deletes the oldest. On the TV this was made on, with 3.4 GB free, that is about 50 clips.
There is no time limit, and no warning before a clip goes, so **download the ones you want to keep**.

**Deleting them yourself:** tap the bin next to a clip on the phone page, or Delete all.

**If the TV is nearly full** (under 200 MB left), the clip is not saved, and the TV tells you so.

## Who can see them?

Nothing is sent to us or anyone else, and only the TV itself can save a clip. Anyone on your home network who has
opened one of your clips can see and delete all of them, watch what is on your TV, and turn the TV off, so share the
clip and not the link. Do not open the TV's ports 8095 or 8096 to the internet.

Please share with care: what is on your TV usually belongs to someone, and a short clip to a family chat is not the
same as posting it in public.

## Something wrong?

| The TV or phone says | Try this |
| --- | --- |
| **Nothing to save** | It has just started. Wait a minute and press again |
| **PicCap is on** | Turn off PicCap and its autostart, then restart the TV. For lights, install with `lights` |
| **The TV is out of space** | Delete clips on your phone, or remove an app |
| **CouchClip is not running** | Restart the TV |
| **The recorder did not start** | Your TV may not work with CouchClip. Everything is back as it was. Please make a report |
| **Cannot reach the TV** | Is the TV on, and your phone on the same Wi-Fi? |
| There is no sound | CouchClip may not know your model's sound yet. [What to do](docs/reference.md#no-sound) |

Still stuck? Make a report **before you restart the TV**, because some logs do not survive that:

```sh
./install-tv.sh TV_ADDRESS report
```

This saves a text file with your TV's model, CouchClip's settings and its logs. Drop it into a
[new issue](https://github.com/jubilant-slips/couchclip/issues/new/choose). It leaves out your serial number, network
addresses and clip links, but issues are public, so have a look through it first.

## Removing it

Uninstall it in Homebrew Channel, and leave the TV on for a minute. Or from a computer:

```sh
./install-tv.sh TV_ADDRESS remove
```

Both turn PicCap back on if CouchClip had turned it off. Your saved clips stay on the TV, so use Delete all on your
phone first if you do not want them.

## More

- [Ambient lights](docs/lights.md): moving from PicCap, Hyperion or HyperHDR, and HDR colours
- [Reference](docs/reference.md): all settings, how it works, building it, and what was measured
- [AGENTS.md](AGENTS.md): for AI agents that help you install, fix or change it
- [Contributing](CONTRIBUTING.md): telling us how your TV does helps the most

## Thanks

CouchClip is built on [hyperion-webos](https://github.com/webosbrew/hyperion-webos), the capture engine in PicCap, and
would not exist without it or the [webOS Brew](https://www.webosbrew.org) community. The QR code drawing is from
[Glasshouse](https://github.com/rorygallagher2024/glasshouse).

[MIT licensed](LICENSE), and it includes [other people's work](docs/reference.md#licenses). This is a hobby project,
not made or supported by LG. Rooting and changing your TV is at your own risk.
