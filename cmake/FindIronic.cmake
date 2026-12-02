find_program(Ironic_EXECUTABLE
    NAMES ironic-tui
    NO_CMAKE_FIND_ROOT_PATH
)

find_package(Python3 QUIET COMPONENTS Interpreter)

set(Ironic_PYRONIC_FOUND FALSE)

if(Python3_Interpreter_FOUND)
    execute_process(
        COMMAND "${Python3_EXECUTABLE}" -c
            "from pyronic.socket import IronicSocket"
        RESULT_VARIABLE _pyronic_result
        OUTPUT_QUIET
        ERROR_QUIET
    )

    if(_pyronic_result EQUAL 0)
        set(Ironic_PYRONIC_FOUND TRUE)
    endif()
endif()

include(FindPackageHandleStandardArgs)

find_package_handle_standard_args(Ironic
    REQUIRED_VARS
        Ironic_EXECUTABLE
        Python3_EXECUTABLE
        Ironic_PYRONIC_FOUND
)

mark_as_advanced(Ironic_EXECUTABLE)
