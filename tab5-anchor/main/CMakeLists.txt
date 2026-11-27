# 画面（anchor_ui）には依存しない。anchor_ui があれば、弱いシンボルの代わりにそちらがリンクされる
idf_component_register(SRCS "main.c" "anchor_core.c" "uwb_hal_esp.c" "settings.c" "console_cmds.c" "board_power.c" "logbuf.c" "anchor_cal.c"
                       INCLUDE_DIRS "."
                       REQUIRES uwbdrv driver esp_driver_spi esp_driver_gpio esp_driver_i2c esp_timer nvs_flash console esp_system esp_app_format heap)
