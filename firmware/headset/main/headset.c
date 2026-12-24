#include "jarvis.h"
#include <stdatomic.h>
#include <string.h>
#include "esp_bt.h"
#include "esp_bt_main.h"
#include "esp_gap_bt_api.h"
#include "esp_hf_ag_api.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"

static esp_bd_addr_t peer;
static atomic_bool initialized;
static atomic_int connection;
static atomic_int sample_rate;
static atomic_bool audio_connecting;
static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
static bool listening, playing, draining;

typedef struct {
    uint8_t *bytes;
    size_t capacity, start, used;
} fifo_t;

// The microphone side covers about 0.5 s at 16 kHz while mobile data retransmits.
static uint8_t in_data[16384], out_data[10240];
static fifo_t mic = {.bytes = in_data, .capacity = sizeof(in_data)};
static fifo_t speaker = {.bytes = out_data, .capacity = sizeof(out_data)};

// The Bluetooth callbacks never wait for Wi-Fi or allocate memory.
static bool push(fifo_t *q, const uint8_t *src, size_t n)
{
    if (q->capacity - q->used < n) return false;
    size_t pos = (q->start + q->used) % q->capacity;
    size_t first = q->capacity - pos;
    if (first > n) first = n;
    memcpy(q->bytes + pos, src, first);
    memcpy(q->bytes, src + first, n - first);
    q->used += n;
    return true;
}

static void pop(fifo_t *q, uint8_t *dst, size_t n)
{
    size_t first = q->capacity - q->start;
    if (first > n) first = n;
    memcpy(dst, q->bytes + q->start, first);
    memcpy(dst + first, q->bytes, n - first);
    q->start = (q->start + n) % q->capacity;
    q->used -= n;
}

void audio_flush(void)
{
    portENTER_CRITICAL(&lock);
    listening = playing = draining = false;
    mic.used = speaker.used = 0;
    portEXIT_CRITICAL(&lock);
}

int headset_rate(void)
{
    return atomic_load(&sample_rate);
}

void microphone_enable(bool enabled)
{
    portENTER_CRITICAL(&lock);
    mic.used = 0;
    listening = enabled;
    portEXIT_CRITICAL(&lock);
}

static void incoming(const uint8_t *buf, uint32_t len)
{
    portENTER_CRITICAL(&lock);
    if (listening && len <= mic.capacity) {
        // On a longer stall keep the newest audio. Socket timeouts end a dead link.
        size_t room = mic.capacity - mic.used;
        if (room < len) {
            size_t drop = len - room;
            mic.start = (mic.start + drop) % mic.capacity;
            mic.used -= drop;
        }
        push(&mic, buf, len);
    }
    portEXIT_CRITICAL(&lock);
}

int microphone_read(uint8_t *data, int size)
{
    portENTER_CRITICAL(&lock);
    int n = !listening ? -1 : (mic.used >= size ? size : 0);
    if (n > 0) pop(&mic, data, n);
    portEXIT_CRITICAL(&lock);
    return n;
}

bool speaker_queue(const uint8_t *data, int size)
{
    portENTER_CRITICAL(&lock);
    bool ok = push(&speaker, data, size);
    if (speaker.used >= headset_rate() * 2 * 96 / 1000) playing = true;
    portEXIT_CRITICAL(&lock);
    return ok;
}

int speaker_pending(void)
{
    portENTER_CRITICAL(&lock);
    size_t n = speaker.used;
    portEXIT_CRITICAL(&lock);
    return n;
}

void speaker_finish(void)
{
    portENTER_CRITICAL(&lock);
    playing = draining = speaker.used > 0;
    portEXIT_CRITICAL(&lock);
}

static uint32_t outgoing(uint8_t *buf, uint32_t len)
{
    // Bluedroid drains the queue in bursts. Only the end of a reply may be padded with silence.
    portENTER_CRITICAL(&lock);
    size_t n = playing && (speaker.used >= len || draining) ? speaker.used : 0;
    if (n > len) n = len;
    if (n) pop(&speaker, buf, n);
    if (draining && !speaker.used) playing = draining = false;
    portEXIT_CRITICAL(&lock);
    if (!n) return 0;
    if (n < len) memset(buf + n, 0, len - n);
    return len;
}

static void speaker_tick(void *arg)
{
    if (headset_rate() && speaker_pending()) esp_hf_ag_outgoing_data_ready();
}

static bool selected(const uint8_t *addr)
{
    return memcmp(peer, addr, sizeof(peer)) == 0;
}

static void gap_event(esp_bt_gap_cb_event_t event, esp_bt_gap_cb_param_t *p)
{
    if (event == ESP_BT_GAP_CFM_REQ_EVT) {
        esp_bt_gap_ssp_confirm_reply(p->cfm_req.bda, selected(p->cfm_req.bda));
    } else if (event == ESP_BT_GAP_PIN_REQ_EVT) {
        esp_bt_pin_code_t pin = {'0', '0', '0', '0'};
        bool accept = selected(p->pin_req.bda) && !p->pin_req.min_16_digit;
        esp_bt_gap_pin_reply(p->pin_req.bda, accept, 4, pin);
    } else if (event == ESP_BT_GAP_DISC_RES_EVT) {
        for (int i = 0; i < p->disc_res.num_prop; ++i) {
            esp_bt_gap_dev_prop_t *prop = &p->disc_res.prop[i];
            uint8_t *name = NULL, len = 0;
            if (prop->type == ESP_BT_GAP_DEV_PROP_BDNAME) {
                name = prop->val;
                len = prop->len;
            } else if (prop->type == ESP_BT_GAP_DEV_PROP_EIR) {
                name = esp_bt_gap_resolve_eir_data(prop->val, ESP_BT_EIR_TYPE_CMPL_LOCAL_NAME, &len);
                if (!name) name = esp_bt_gap_resolve_eir_data(prop->val, ESP_BT_EIR_TYPE_SHORT_LOCAL_NAME, &len);
            }
            if (name && len) {
                uint8_t *a = p->disc_res.bda;
                ESP_LOGI("setup", "%02X:%02X:%02X:%02X:%02X:%02X  %.*s",
                         a[0], a[1], a[2], a[3], a[4], a[5], (int)len, (char *)name);
                break;
            }
        }
    }
}

static void hfp_event(esp_hf_cb_event_t event, esp_hf_cb_param_t *p)
{
    switch (event) {
    case ESP_HF_PROF_STATE_EVT:
        initialized = p->prof_stat.state == ESP_HF_INIT_SUCCESS;
        break;
    case ESP_HF_CONNECTION_STATE_EVT:
        if (!selected(p->conn_stat.remote_bda)) {
            if (p->conn_stat.state == ESP_HF_CONNECTION_STATE_SLC_CONNECTED)
                esp_hf_ag_slc_disconnect(p->conn_stat.remote_bda);
            break;
        }
        connection = p->conn_stat.state;
        if (connection == ESP_HF_CONNECTION_STATE_DISCONNECTED) {
            sample_rate = 0;
            audio_connecting = false;
            audio_flush();
        }
        break;
    case ESP_HF_AUDIO_STATE_EVT:
        if (!selected(p->audio_stat.remote_addr)) break;
        if (p->audio_stat.state == ESP_HF_AUDIO_STATE_CONNECTING) {
            // The voice assistant button also reports this while audio is already up.
            if (!headset_rate()) audio_connecting = true;
            break;
        }
        audio_connecting = false;
        if (p->audio_stat.state == ESP_HF_AUDIO_STATE_CONNECTED ||
            p->audio_stat.state == ESP_HF_AUDIO_STATE_CONNECTED_MSBC) {
            if (esp_hf_ag_register_data_callback(incoming, outgoing) != ESP_OK) break;
            sample_rate = p->audio_stat.state == ESP_HF_AUDIO_STATE_CONNECTED_MSBC ? 16000 : 8000;
            ESP_LOGI("hfp", "Headset audio %d Hz", headset_rate());
        } else {
            sample_rate = 0;
            audio_flush();
        }
        break;
    case ESP_HF_CIND_RESPONSE_EVT:
        esp_hf_ag_cind_response(p->cind_rep.remote_addr, ESP_HF_CALL_STATUS_NO_CALLS,
            ESP_HF_CALL_SETUP_STATUS_IDLE, ESP_HF_NETWORK_STATE_AVAILABLE, 4,
            ESP_HF_ROAMING_STATUS_INACTIVE, 5, ESP_HF_CALL_HELD_STATUS_NONE);
        break;
    case ESP_HF_COPS_RESPONSE_EVT:
        esp_hf_ag_cops_response(p->cops_rep.remote_addr, "Jarvis");
        break;
    case ESP_HF_CLCC_RESPONSE_EVT:
        esp_hf_ag_clcc_response(p->clcc_rep.remote_addr, 0, 0, 0, 0, 0, "", 0);
        break;
    case ESP_HF_UNAT_RESPONSE_EVT:
        esp_hf_ag_unknown_at_send(p->unat_rep.remote_addr, NULL);
        break;
    case ESP_HF_DIAL_EVT: // redial button
        esp_hf_ag_cmee_send(p->out_call.remote_addr, ESP_HF_AT_RESPONSE_CODE_CME, ESP_HF_CME_OPERATION_NOT_SUPPORTED);
        break;
    case ESP_HF_CNUM_RESPONSE_EVT:
        esp_hf_ag_cmee_send(p->cnum_rep.remote_addr, ESP_HF_AT_RESPONSE_CODE_CME, ESP_HF_CME_OPERATION_NOT_SUPPORTED);
        break;
    default:
        break;
    }
}

void headset_poll(void)
{
    if (!initialized) return;
    if (connection == ESP_HF_CONNECTION_STATE_DISCONNECTED) {
        ESP_LOGI("hfp", "Connecting to paired headset");
        esp_hf_ag_slc_connect(peer);
    } else if (connection == ESP_HF_CONNECTION_STATE_SLC_CONNECTED &&
               !headset_rate() && !audio_connecting) {
        esp_hf_ag_audio_connect(peer);
    }
}

void headset_init(const uint8_t address[6])
{
    if (address) memcpy(peer, address, sizeof(peer));
    ESP_ERROR_CHECK(esp_bt_controller_mem_release(ESP_BT_MODE_BLE));
    esp_bt_controller_config_t controller = BT_CONTROLLER_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_bt_controller_init(&controller));
    ESP_ERROR_CHECK(esp_bt_controller_enable(ESP_BT_MODE_CLASSIC_BT));
    esp_bluedroid_config_t host = BT_BLUEDROID_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_bluedroid_init_with_cfg(&host));
    ESP_ERROR_CHECK(esp_bluedroid_enable());
    ESP_ERROR_CHECK(esp_bt_gap_set_device_name("Jarvis"));
    ESP_ERROR_CHECK(esp_bt_gap_register_callback(gap_event));
    if (!address) {
        ESP_ERROR_CHECK(esp_bt_gap_start_discovery(ESP_BT_INQ_MODE_GENERAL_INQUIRY, 12, 0));
        return;
    }
    esp_bt_io_cap_t io = ESP_BT_IO_CAP_NONE;
    ESP_ERROR_CHECK(esp_bt_gap_set_security_param(ESP_BT_SP_IOCAP_MODE, &io, sizeof(io)));
    ESP_ERROR_CHECK(esp_hf_ag_register_callback(hfp_event));
    ESP_ERROR_CHECK(esp_hf_ag_init());
    const esp_timer_create_args_t tick = {.callback = speaker_tick, .name = "hfp_out"};
    esp_timer_handle_t timer;
    ESP_ERROR_CHECK(esp_timer_create(&tick, &timer));
    ESP_ERROR_CHECK(esp_timer_start_periodic(timer, 7500));
}
