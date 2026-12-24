#include "jarvis.h"
#include <string.h>
#include <sys/select.h>
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_tls.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static bool receive(esp_tls_t *tls, uint8_t *p, size_t n)
{
    while (n) {
        ssize_t got = esp_tls_conn_read(tls, p, n);
        if (got <= 0) return false;
        p += got;
        n -= got;
    }
    return true;
}

static bool transmit(esp_tls_t *tls, const void *data, size_t n)
{
    const uint8_t *p = data;
    while (n) {
        ssize_t sent = esp_tls_conn_write(tls, p, n);
        if (sent <= 0) return false;
        p += sent;
        n -= sent;
    }
    return true;
}

static int readable(esp_tls_t *tls, int fd)
{
    if (esp_tls_get_bytes_avail(tls) > 0) return 1;
    fd_set read_set;
    FD_ZERO(&read_set);
    FD_SET(fd, &read_set);
    struct timeval wait = {.tv_usec = 5000};
    return select(fd + 1, &read_set, NULL, NULL, &wait);
}

// Replace an almost silent 32 ms frame with one byte. Preserve the timeline for VAD.
static bool quiet(const uint8_t *data, size_t size)
{
    for (size_t i = 0; i < size; i += 2) {
        int16_t sample = (int16_t)(data[i] | ((uint16_t)data[i + 1] << 8));
        if (sample > 32 || sample < -32) return false;
    }
    return true;
}

// One owner of the TLS socket. HFP callbacks only touch local audio buffers.
static void session(esp_tls_t *tls, int rate)
{
    int fd;
    if (esp_tls_get_conn_sockfd(tls, &fd) != ESP_OK) return;
    const uint8_t hello[] = {'J', 'R', 'V', '1', rate / 1000};
    if (!transmit(tls, hello, sizeof(hello))) return;
    const int size = rate * 2 * 32 / 1000;
    uint8_t packet[1025];
    bool listening = false;
    bool received_audio = false;
    int64_t last_frame = esp_timer_get_time();
    while (headset_rate() == rate && wifi_online()) {
        int ready = listening ? readable(tls, fd) : 1;
        if (ready < 0) return;
        if (!ready) {
            int got = microphone_read(packet + 1, size);
            if (got < 0) return;
            if (got == size) {
                bool silence = quiet(packet + 1, size);
                packet[0] = silence ? 'S' : 'M';
                if (!transmit(tls, packet, silence ? 1 : size + 1)) return;
                last_frame = esp_timer_get_time();
            } else if (esp_timer_get_time() - last_frame > 8000000) {
                return;
            }
            continue;
        }
        uint8_t command;
        if (!receive(tls, &command, 1)) return;
        if (command == 'L' && !listening) {
            microphone_enable(true);
            listening = true;
            last_frame = esp_timer_get_time();
            ESP_LOGI("link", "Listening");
        } else if (command == 'P' && listening) {
            microphone_enable(false);
            listening = false;
            if (!transmit(tls, "A", 1)) return;
        } else if (command == 'B' && !listening) {
            received_audio = true;
            if (!receive(tls, packet, 2)) return;
            int n = (packet[0] << 8) | packet[1];
            if (n < 2 || n > size || (n & 1) || !receive(tls, packet, n)) return;
            int64_t end = esp_timer_get_time() + 1000000;
            while (!speaker_queue(packet, n)) {
                if (headset_rate() != rate || esp_timer_get_time() > end) return;
                vTaskDelay(pdMS_TO_TICKS(5));
            }
        } else if (command == 'E' && !listening) {
            if (received_audio) {
                received_audio = false;
                speaker_finish();
                int64_t end = esp_timer_get_time() + 2000000;
                while (speaker_pending()) {
                    if (headset_rate() != rate || esp_timer_get_time() > end) return;
                    vTaskDelay(pdMS_TO_TICKS(10));
                }
                vTaskDelay(pdMS_TO_TICKS(350)); // allow headset audio to drain
            }
            if (!transmit(tls, "D", 1)) return;
        } else if (command == '.' && !listening) {
            if (!transmit(tls, ".", 1)) return;
        } else {
            return;
        }
    }
}

static uint8_t *credential(nvs_handle_t cfg, const char *key, unsigned int *n)
{
    size_t size = 0;
    ESP_ERROR_CHECK(nvs_get_blob(cfg, key, NULL, &size));
    if (!size || size > 2048) return NULL;
    uint8_t *buf = malloc(size);
    if (buf) {
        ESP_ERROR_CHECK(nvs_get_blob(cfg, key, buf, &size));
        *n = size;
    }
    return buf;
}

void link_run(nvs_handle_t pairing, bool second)
{
    int rate = headset_rate();
    if (!rate) return;
    char host[128] = {0};
    size_t len = sizeof(host);
    ESP_ERROR_CHECK(nvs_get_blob(pairing, second ? "host2" : "host", host, &len));
    if (!len || host[len - 1]) return;
    uint16_t port;
    len = sizeof(port);
    ESP_ERROR_CHECK(nvs_get_blob(pairing, "port", &port, &len));
    if (len != sizeof(port) || !port) return;
    tls_keep_alive_cfg_t keepalive = {
        .keep_alive_enable = true, .keep_alive_idle = 10,
        .keep_alive_interval = 5, .keep_alive_count = 3
    };
    esp_tls_cfg_t cfg = {
        .common_name = "jarvis.internal", .timeout_ms = 10000,
        .keep_alive_cfg = &keepalive
    };
    cfg.cacert_buf = credential(pairing, "ca", &cfg.cacert_bytes);
    cfg.clientcert_buf = credential(pairing, "cert", &cfg.clientcert_bytes);
    cfg.clientkey_buf = credential(pairing, "key", &cfg.clientkey_bytes);
    esp_tls_t *tls = esp_tls_init();
    if (tls && cfg.cacert_buf && cfg.clientcert_buf && cfg.clientkey_buf &&
        esp_tls_conn_new_sync(host, strlen(host), port, &cfg, tls) == 1) {
        ESP_LOGI("link", "TLS connected, %d Hz, lowest free heap %u", rate,
                 (unsigned)esp_get_minimum_free_heap_size());
        session(tls, rate);
    }
    if (tls) esp_tls_conn_destroy(tls);
    free((void *)cfg.cacert_buf);
    free((void *)cfg.clientcert_buf);
    free((void *)cfg.clientkey_buf);
}
