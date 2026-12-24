#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "nvs.h"

void headset_init(const uint8_t address[6]);
void headset_poll(void);
int headset_rate(void);
void microphone_enable(bool enabled);
int microphone_read(uint8_t *data, int size);
bool speaker_queue(const uint8_t *data, int size);
int speaker_pending(void);
void speaker_finish(void);
void audio_flush(void);
void link_run(nvs_handle_t pairing, bool second);
bool wifi_online(void);
