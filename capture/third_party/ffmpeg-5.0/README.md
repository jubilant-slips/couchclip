Public headers of FFmpeg n5.0 (libavcodec 59.18.100, libavutil 57.17.100),
matching the libraries shipped on LG webOS 10.3 TVs. couchclip does not link
FFmpeg: it dlopen()s the TV's libavcodec.so.59 / libavutil.so.57 at runtime
and uses these headers only for struct layouts and constants. LGPL-2.1.
