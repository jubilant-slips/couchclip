# The pictures in the README

`docs/media/demo.webp` shows the real card, phone page and clip server. The phone is a screen
recording of Safari in the iPhone simulator. The TV is drawn, and shows Big Buck Bunny. For Watch
live, the clip server got the same film in real time, and the phone is as far behind the drawn TV
as it was behind that. A recording of a real TV is better, see below.

`docs/media/stills` has a picture of each step from the same recording, for posts. Keep the film's credit
in them. They go out of date with the demo.

`make.mjs` makes `phone.png`, and an older `demo.webp` with a drawn match, phone and chat. It writes
over both. It needs Google Chrome and Docker, and nothing else on ports 8095 and 8096:

```sh
docker build -t couchclip-hosttest tests
node docs/demo/make.mjs
```

## Filming the real thing

**What to play.** The result is public, so play something that may be shown: your own video, or
[Big Buck Bunny](https://peach.blender.org/about/) (CC BY 3.0, say "Big Buck Bunny, Blender
Foundation" under the picture). Not a film, a show or a match. Pick a moment with an obvious
punchline in the last 15 seconds.

**Before you start.** Let it record for a minute, and delete clips you do not want
to be seen, because the phone page lists them. On the phone, turn on Do Not Disturb, and go past
the certificate warning once, so that Share takes one tap.

| | Shot | Seconds |
| --- | --- | --- |
| 1 | The TV, phone on a tripod, sideways. The good bit plays | 4 |
| 2 | Same shot: a hand with the remote comes in and presses. The card appears | 3 |
| 3 | Same shot: the phone is held up to the code | 2 |
| 4 | Screen recording of the phone: the page opens, the clip plays, pick 15 s | 4 |
| 5 | Screen recording: Share, and the clip lands in a chat made for this | 4 |
| 6 | Screen recording: Watch live, with the TV in the same shot if you can | 6 |

Film 1 to 3 in one go, in a dim room without a lamp in the screen. Lock the focus and exposure on
the TV. If dark bands roll over the picture, film at 30 fps instead of 60, or the reverse. Leave
real names, faces and messages out of shot 5.

**The code in shot 2** has your TV's home address and a link to your clips. It only works on your
own network, and deleting that clip on the phone page afterwards makes the link useless.

**Photos worth having too:** the card on the TV from the sofa, and the whole phone page.

Put the recordings side by side or one after the other, about 25 seconds in all, and save it as
`docs/media/demo.webp`, 900 pixels wide and under 5 MB:

```sh
ffmpeg -i demo.mp4 -vf "fps=12,scale=900:-2" -c:v libwebp_anim -q:v 55 -loop 0 docs/media/demo.webp
```

Then change the line under the picture in the README, which says that the match is drawn. A longer
version with sound can be dragged into the README on GitHub's site, which hosts and plays it.
