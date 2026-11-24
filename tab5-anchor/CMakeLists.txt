# Tab5 Anchor ファームウェア（ESP-IDF v5.4.4、ターゲット esp32p4）
#
#   idf.py set-target esp32p4
#   idf.py build flash monitor
#
# 画面なしでビルドする場合（部品レジストリにつながらない環境など）。
# 画面ありと sdkconfig が混ざらないよう、別のフォルダでビルドする:
#   IDF_COMPONENT_MANAGER=0 idf.py -B build_noui -DSDKCONFIG=build_noui/sdkconfig -DANCHOR_NO_UI=1 build
cmake_minimum_required(VERSION 3.16)

set(EXTRA_COMPONENT_DIRS components)
if(ANCHOR_NO_UI)
    set(EXCLUDE_COMPONENTS anchor_ui)
    message(STATUS "画面なしでビルドします（anchor_ui を除外）")
else()
    # LVGL の設定は画面ありのときだけ読む（画面なしで読むと「知らない設定」の警告になる）
    set(SDKCONFIG_DEFAULTS "sdkconfig.defaults;sdkconfig.defaults.ui")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(tab5_anchor)
