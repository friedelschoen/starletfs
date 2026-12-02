add_executable(elfloader
    start.S
    stub.c
    string.c
    utils.c
)

set_target_properties(elfloader PROPERTIES
    SUFFIX ".elf"
    LINK_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/stub.ld"
)

target_compile_options(elfloader PRIVATE
    -fpic
)

target_link_options(elfloader PRIVATE
    "-T${CMAKE_CURRENT_SOURCE_DIR}/stub.ld"
    "-Wl,-Map,${CMAKE_CURRENT_BINARY_DIR}/elfloader.map"
)

target_link_libraries(elfloader PRIVATE gcc)

add_custom_command(
    OUTPUT elfloader.bin
    COMMAND ${CMAKE_OBJCOPY}
        -O binary
        $<TARGET_FILE:elfloader>
        elfloader.bin
    DEPENDS elfloader
    VERBATIM
)

add_custom_target(elfloader_binary ALL
    DEPENDS elfloader.bin
)
