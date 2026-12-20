# Ambient lights

An LG TV lets only one app capture its screen. PicCap is such an app, and so is CouchClip.
So with ambient lights, CouchClip does both: it records, and sends the picture to your
lights.

## If you use PicCap now

Choose "Set up, and keep my lights" when the app asks, or install with
`./install-tv.sh TV_ADDRESS lights`. CouchClip copies PicCap's
settings, turns PicCap off, and sends the same picture to the same Hyperion or
HyperHDR server. PicCap stays installed with its settings. Removing CouchClip turns it
back on, and so does the setup if the recorder does not start. Do not open PicCap
meanwhile: that starts its capture, and the TV allows only one.

Without `lights`, the installer stops if PicCap is on.

**If your lights flicker,** PicCap is probably capturing as well. Its service starts when anything
asks for its status, such as Glasshouse or Home Assistant. That does no harm as long as PicCap's
autostart is off, which installing with `lights` sees to. Do not turn PicCap on from there either.

## If you have no lights yet

Install without `lights`. To add lights later, set up a lighting server, put its `address`
and `port` in CouchClip's [settings](reference.md#settings), and restart the TV. You do not
need PicCap.

## Which lighting server?

CouchClip sends the picture to a server, which drives the lights. It works with
[HyperHDR](https://github.com/awawa-dev/HyperHDR) and
[Hyperion](https://github.com/hyperion-project/hyperion.ng), on the TV or on
another computer. Both take the same settings here, port 19400 by default, and
both drive WLED, Philips Hue, Nanoleaf and the common LED strips.

- **Starting fresh:** use HyperHDR. It can correct the colours of HDR and Dolby
  Vision, which Hyperion does not do for pictures sent to it. It is also the one
  tried with CouchClip.
- **Hyperion already works for you:** keep it.
- **You use Home Assistant:** its built-in Hyperion integration
  [does not work with HyperHDR](https://github.com/awawa-dev/HyperHDR/issues/1605).

For HDR with HyperHDR:

1. In HyperHDR, under Network Services, Flatbuffers Server, turn on "HDR to SDR
   tone mapping" and leave it on. CouchClip tells HyperHDR when the TV changes
   between SDR, HDR and Dolby Vision, through HyperHDR's port 8090.
2. Set `"nv12": true` in CouchClip's `config.json`.
3. HyperHDR needs a colour table for each: `lut_lin_tables.3d`,
   `lut_lin_tables_hdr.3d` and `lut_lin_tables_dv.3d` (or the same names ending in
   `.3d.zst`). [HyperHDR for webOS](https://github.com/webosbrew/hyperhdr-webos-loader)
   22.0.1 has them. On another computer, put them in HyperHDR's settings folder.

If HDR still looks dark or pale, the tables do not suit your TV: make your own with
HyperHDR's LUT calibration.
