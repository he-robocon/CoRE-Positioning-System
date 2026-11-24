# WHOLE_ARCHIVE: main の弱いシンボル（anchor_ui_start / anchor_ui_update）をこちらで上書きするため
file(GLOB ui_fonts "${CMAKE_CURRENT_LIST_DIR}/fonts/*.c")
idf_component_register(SRCS "anchor_ui.c" "anchor_ui_view.c" ${ui_fonts}
                       INCLUDE_DIRS "."
                       PRIV_INCLUDE_DIRS "../../main"
                       REQUIRES uwbdrv
                       WHOLE_ARCHIVE)
