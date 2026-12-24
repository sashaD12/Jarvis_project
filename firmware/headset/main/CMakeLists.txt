idf_component_register(SRCS "main.c" "headset.c" "link.c"
    PRIV_REQUIRES bt esp_wifi esp_event esp_netif esp-tls nvs_flash esp_timer)
