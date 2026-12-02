cmake_minimum_required(VERSION 3.20)

set(CMAKE_TOOLCHAIN_FILE
    "${CMAKE_CURRENT_LIST_DIR}/cmake/starlet.cmake"
    CACHE FILEPATH "Toolchain file"
)

project(starletfs LANGUAGES C ASM)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")

find_package(Python3 REQUIRED COMPONENTS Interpreter)

include(CTest)

option(CAN_HAZ_USBGECKO "Enable USB Gecko support" ON)
option(GECKO_LFCR "Enable LFCR linefeeds" OFF)
option(GECKO_SAFE "Enable safe USB Gecko functions" OFF)

set(BOOTMII "bootmii" CACHE STRING "BootMii upload utility")

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS ON)

add_compile_options(
    -Os
    -pipe
    -Wall
    -Wextra
    -ffreestanding
    -fomit-frame-pointer
    -ffunction-sections
)

add_link_options(
    -n
    -Wl,--gc-sections
)

add_subdirectory(elfloader)

# Firmware

add_executable(starletfs
    start.S
    main.c
    ipc.c
    vsprintf.c
    string.c
    gecko.c
    memory.c
    memory_asm.S
    utils_asm.S
    utils.c
    ff.c
    diskio.c
    sdhc.c
    powerpc_elf.c
    powerpc.c
    panic.c
    irq.c
    irq_asm.S
    exception.c
    exception_asm.S
    seeprom.c
    crypto.c
    nand.c
    boot2.c
    ldhack.c
    sdmmc.c
)

target_compile_definitions(starletfs PRIVATE
    CAN_HAZ_IRQ
    CAN_HAZ_IPC
    $<$<COMPILE_LANGUAGE:ASM>:_LANGUAGE_ASSEMBLY>
    $<$<BOOL:${CAN_HAZ_USBGECKO}>:CAN_HAZ_USBGECKO>
    $<$<BOOL:${GECKO_LFCR}>:GECKO_LFCR>
    $<$<BOOL:${GECKO_SAFE}>:GECKO_SAFE>
)

target_link_options(starletfs PRIVATE
    "-T${CMAKE_CURRENT_SOURCE_DIR}/mini.ld"
    "-Wl,-Map,${CMAKE_CURRENT_BINARY_DIR}/armboot-sym.elf.map"
)

set_target_properties(starletfs PROPERTIES
    OUTPUT_NAME armboot-sym
    SUFFIX .elf
    LINK_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/mini.ld"
)

target_link_libraries(starletfs PRIVATE gcc)

# Git version

execute_process(
    COMMAND sh "${CMAKE_CURRENT_SOURCE_DIR}/describesimple.sh"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    OUTPUT_VARIABLE GIT_VERSION
    OUTPUT_STRIP_TRAILING_WHITESPACE
)

file(CONFIGURE
    OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/git_version.h"
    CONTENT "const char git_version[] = \"@GIT_VERSION@\";\n"
    @ONLY
)

target_include_directories(starletfs PRIVATE
    "${CMAKE_CURRENT_BINARY_DIR}"
)

# Strip firmware

add_custom_command(
    OUTPUT armboot.elf
    COMMAND "${CMAKE_STRIP}"
        "$<TARGET_FILE:starletfs>"
        -o armboot.elf
    DEPENDS starletfs
    VERBATIM
)

# Construct BootMii-compatible binary

add_custom_command(
    OUTPUT armboot.bin
    COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/makebin.py
        ${CMAKE_CURRENT_BINARY_DIR}/elfloader/elfloader.bin
        armboot.elf
        armboot.bin
    DEPENDS
        elfloader_binary
        ${CMAKE_CURRENT_BINARY_DIR}/elfloader/elfloader.bin
        armboot.elf
        ${CMAKE_CURRENT_SOURCE_DIR}/makebin.py
    VERBATIM
)

add_custom_target(armboot ALL
    DEPENDS armboot.bin
)

# Upload via USB Gecko

add_custom_target(upload
    COMMAND "${BOOTMII}" -a armboot.bin
    DEPENDS armboot
    VERBATIM
)

# Install to BootMii directory

install(
    FILES "${CMAKE_CURRENT_BINARY_DIR}/armboot.bin"
    DESTINATION bootmii
)

if(BUILD_TESTING)
    add_subdirectory(tests)
endif()
