#include "jarvis.h"
#include <stdatomic.h>
#include <time.h>
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif_sntp.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"

static atomic_bool online;
static atomic_bool reconnect = true;

bool wifi_online(void)
{
    return atomic_load(&online);
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        atomic_store(&online, true);
        ESP_LOGI("wifi", "Wi-Fi online");
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        atomic_store(&online, false);
        atomic_store(&reconnect, true);
    }
}

static void wifi_connect(nvs_handle_t cfg, bool second)
{
    wifi_config_t wifi = {0};
    size_t len = sizeof(wifi.sta.ssid);
    ESP_ERROR_CHECK(nvs_get_blob(cfg, second ? "ssid2" : "ssid", wifi.sta.ssid, &len));
    len = sizeof(wifi.sta.password);
    ESP_ERROR_CHECK(nvs_get_blob(cfg, second ? "password2" : "password", wifi.sta.password, &len));
    wifi.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    ESP_LOGI("wifi", "Trying network %d", second ? 2 : 1);
    if (esp_wifi_set_config(WIFI_IF_STA, &wifi) != ESP_OK || esp_wifi_connect() != ESP_OK)
        atomic_store(&reconnect, true);
}

static void wifi_start(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());
}

void app_main(void)
{
    // Do not erase Bluetooth bonds or device credentials on an NVS error.
    ESP_ERROR_CHECK(nvs_flash_init());
    nvs_handle_t cfg;
    if (nvs_flash_init_partition("pairing") != ESP_OK ||
        nvs_open_from_partition("pairing", "jarvis", NVS_READONLY, &cfg) != ESP_OK) {
        ESP_LOGW("setup", "No pairing. Put the headset in pairing mode to see its address.");
        headset_init(NULL);
        return;
    }
    uint8_t peer[6];
    size_t len = sizeof(peer);
    ESP_ERROR_CHECK(nvs_get_blob(cfg, "peer", peer, &len));
    if (len != sizeof(peer)) return;
    headset_init(peer);
    wifi_start();
    bool has_second = nvs_get_blob(cfg, "ssid2", NULL, &len) == ESP_OK;
    bool second = false, attempted = false;
    bool started = false;
    int waiting = 0;
    for (;;) {
        if (!wifi_online()) {
            if (atomic_exchange(&reconnect, false)) {
                if (attempted && has_second) second = !second;
                wifi_connect(cfg, second);
                attempted = true;
                waiting = 0;
            } else if (++waiting >= 6) {
                // Connected without an address. The disconnect event selects the other network.
                waiting = 0;
                esp_wifi_disconnect();
            }
            vTaskDelay(pdMS_TO_TICKS(4000));
            continue;
        }
        if (!started) {
            esp_sntp_config_t ntp = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
            ESP_ERROR_CHECK(esp_netif_sntp_init(&ntp));
            started = true;
        }
        if (time(NULL) < 1735689600) {
            ESP_LOGI("setup", "Waiting for network time before TLS");
        } else {
            headset_poll();
            if (headset_rate()) {
                link_run(cfg, second);
                audio_flush();
                ESP_LOGW("link", "Disconnected. Retrying.");
            }
        }
        vTaskDelay(pdMS_TO_TICKS(3000));
    }
}
