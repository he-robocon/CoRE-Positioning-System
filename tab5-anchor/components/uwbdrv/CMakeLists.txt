# リポジトリ直下の uwbdrv（自作ドライバ）を ESP-IDF のコンポーネントとして取り込む
idf_component_register(SRCS "../../../uwbdrv/dw3k.c"
                       INCLUDE_DIRS "../../../uwbdrv")
target_compile_options(${COMPONENT_LIB} PRIVATE -Wno-unused-parameter)
