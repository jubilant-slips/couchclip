#pragma once

#include <pbnjson.h>
#include <stdbool.h>

// CouchClip runs as a service of its own. Built with -DPICCAP=ON, the engine takes
// the place of the one inside PicCap instead, under PicCap's name.
#ifdef COUCHCLIP_PICCAP
#define SERVICE_NAME "org.webosbrew.piccap.service"
#define SETTINGS_PERSISTENCE_PATH "/media/developer/apps/usr/palm/services/org.webosbrew.piccap.service/config.json"
#else
#define SERVICE_NAME "io.github.jubilantslips.couchclip.service"
// Outside the service's folder, which is replaced on every update.
#define SETTINGS_PERSISTENCE_PATH "/media/developer/couchclip/config.json"
#endif

// Settings stored in config.json file

typedef struct _settings_t {
    char* video_backend;
    char* ui_backend;

    char* address;
    int port;
    int priority;
    bool unix_socket;

    int fps;
    bool send_nv12;
    int width;
    int height;
    bool vsync;
    int quirks;

    bool no_video;
    bool no_gui;

    bool autostart;

    bool dump_frames;

    bool no_hdr;
    bool no_powerstate;

    // couchclip: rolling "save the last N seconds" buffer
    bool replay_enabled;
    int replay_width;
    int replay_height;
    int replay_fps;
    int replay_bitrate;
    int replay_seconds;
    int replay_segment_seconds;
    int replay_ui_interval;
    char* replay_dir;
    char* replay_encoder_opts;
    char* replay_pipeline;
    bool replay_hdr;
    bool replay_audio;
    char* replay_audio_device;
    char* replay_audio_codec;
    int replay_audio_delay_ms;
} settings_t;

void settings_init(settings_t*);

int settings_load_json(settings_t* settings, jvalue_ref source);
int settings_save_json(settings_t* settings, jvalue_ref target);

int settings_load_file(settings_t* settings, char* source);
int settings_save_file(settings_t* settings, char* target);
