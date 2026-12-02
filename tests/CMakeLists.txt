find_package(Ironic REQUIRED)

function(add_ironic_test NAME)
    cmake_parse_arguments(
        ARG
        ""
        "KERNEL;SCRIPT;TIMEOUT"
        "ARGS;LABELS;ENVIRONMENT"
        ${ARGN}
    )

    if(NOT ARG_KERNEL)
        set(ARG_KERNEL starletfs)
    endif()

    if(NOT ARG_TIMEOUT)
        set(ARG_TIMEOUT 60)
    endif()

    if(NOT ARG_SCRIPT)
        message(FATAL_ERROR
            "add_ironic_test(${NAME}): SCRIPT required")
    endif()

    add_test(
        NAME "${NAME}"
        COMMAND
            "${Python3_EXECUTABLE}"
            "${ARG_SCRIPT}"
            ${ARG_ARGS}
    )

    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT "${ARG_TIMEOUT}"
        LABELS "ironic;integration;${ARG_LABELS}"
        ENVIRONMENT
            "IRONIC_EXEC=${Ironic_EXECUTABLE};KERNEL_ELF=$<TARGET_FILE:${ARG_KERNEL}>;${ARG_ENVIRONMENT}"
        ENVIRONMENT_MODIFICATION
            "PYTHONPATH=path_list_prepend:${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../contrib"
    )
endfunction()

add_ironic_test(ipc.integration
    SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/mini_ipc_test.py"
    ARGS
        --count 10000
    LABELS ipc
)
