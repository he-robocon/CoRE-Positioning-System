# Tab5 Anchor ファームウェア（ESP-IDF v5.4 以降、ターゲット esp32p4）
#
#   idf.py set-target esp32p4
#   idf.py build flash monitor
#
# 画面なしでビルドする場合（部品レジストリにつながらない環境など）:
#   IDF_COMPONENT_MANAGER=0 idf.py -DANCHOR_NO_UI=1 build
cmake_minimum_required(VERSION 3.16)

set(EXTRA_COMPONENT_DIRS components)
if(ANCHOR_NO_UI)
    set(EXCLUDE_COMPONENTS anchor_ui)
    message(STATUS "画面なしでビルドします（anchor_ui を除外）")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(tab5_anchor)
