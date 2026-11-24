# WHOLE_ARCHIVE: main の弱いシンボル（anchor_ui_start / anchor_ui_update）をこちらで上書きするため
idf_component_register(SRCS "anchor_ui.c" "anchor_ui_view.c"
                       INCLUDE_DIRS "."
                       PRIV_INCLUDE_DIRS "../../main"
                       REQUIRES uwbdrv
                       WHOLE_ARCHIVE)
