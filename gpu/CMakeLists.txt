# bbport GPU library: shadPS4 video core + shader recompiler + Gnm/VideoOut
# drivers, adapted to the native_probe runtime through shims in shim/.
cmake_minimum_required(VERSION 3.24)
# The Windows port's version: VERSION at the repository root (launcher.py and the tests read it too).
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/../VERSION" BBPORT_VERSION)
# Reconfigure when VERSION changes (otherwise a version bump keeps the old string in the exe).
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/../VERSION")
string(STRIP "${BBPORT_VERSION}" BBPORT_VERSION)
project(bbgpu VERSION ${BBPORT_VERSION} LANGUAGES C CXX)
add_compile_definitions(BBPORT_VERSION="${BBPORT_VERSION}")
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
if (NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()
# Frame pointers keep the loader's thread dumps (watchdog, SIGUSR2 sampling) walkable.
add_compile_options(-fno-omit-frame-pointer)

# bbport: link-time optimization (BB_LTO, default on) and profile-guided optimization
# (BB_PGO: off, generate = instrumented build writing into BB_PGO_DIR, use = build with that
# profile). Covers bbgpu and the static libraries linked into it. No -march: the same build
# runs on the Steam Deck.
option(BB_LTO "Link-time optimization of bbgpu" ON)
# BB_MARCH: optional -march for a build that only runs on this CPU family (e.g. skylake, native).
# Empty (default) keeps the portable x86-64 build.
set(BB_MARCH "" CACHE STRING "Target CPU for -march (empty: portable build)")
if (BB_MARCH)
    # The x86-64-vN levels are -march only: tune those for current CPUs in general.
    if (BB_MARCH MATCHES "^x86-64")
        add_compile_options(-march=${BB_MARCH} -mtune=generic)
    else()
        add_compile_options(-march=${BB_MARCH} -mtune=${BB_MARCH})
    endif()
endif()
set(BB_PGO "off" CACHE STRING "Profile-guided optimization: off, generate, use")
set(BB_PGO_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../pgo" CACHE PATH "Profile directory")
# Where bbport.exe and bb-gpu-capabilities.exe go (a PGO training build uses its own folder).
set(BB_OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../out" CACHE PATH "Executable output directory")
if (BB_LTO)
    include(CheckIPOSupported)
    check_ipo_supported(RESULT bb_ipo_ok OUTPUT bb_ipo_error)
    if (bb_ipo_ok)
        set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
    else()
        message(WARNING "LTO unavailable: ${bb_ipo_error}")
    endif()
endif()
if (BB_PGO STREQUAL "generate")
    # Atomic counters: the GPU, recording, preparation and copy threads run the same code.
    add_compile_options(-fprofile-generate=${BB_PGO_DIR} -fprofile-update=atomic)
    add_link_options(-fprofile-generate=${BB_PGO_DIR})
    add_compile_definitions(BB_PGO_GENERATE)
elseif (BB_PGO STREQUAL "use")
    # Partial training keeps unprofiled code optimized normally; counters from concurrent
    # threads can be slightly inconsistent (correction). Functions changed since the profile
    # (or built differently for it, bbgpu_init) are compiled without it.
    add_compile_options(-fprofile-use=${BB_PGO_DIR} -fprofile-partial-training
                        -fprofile-correction -Wno-missing-profile -Wno-coverage-mismatch)
endif()

if (WIN32)
    if (DEFINED ENV{MINGW_PREFIX})
        list(APPEND CMAKE_PREFIX_PATH "$ENV{MINGW_PREFIX}")
    elseif (EXISTS "C:/msys64/mingw64")
        list(APPEND CMAKE_PREFIX_PATH "C:/msys64/mingw64")
    endif()
    if (DEFINED ENV{SDL3_DIR})
        list(APPEND CMAKE_PREFIX_PATH "$ENV{SDL3_DIR}")
    endif()
    if (DEFINED ENV{VULKAN_SDK})
        list(APPEND CMAKE_PREFIX_PATH "$ENV{VULKAN_SDK}")
    endif()
    add_compile_definitions(WIN32_LEAN_AND_MEAN NOMINMAX)
    if (EXISTS "C:/msys64/mingw64/lib")
        link_directories("C:/msys64/mingw64/lib")
    endif()
endif()

find_package(Vulkan REQUIRED)
find_package(fmt REQUIRED)
find_package(Boost REQUIRED)
if (WIN32)
    if (NOT TARGET magic_enum::magic_enum)
        add_library(magic_enum::magic_enum INTERFACE IMPORTED)
        find_path(MAGIC_ENUM_INC NAMES magic_enum/magic_enum.hpp PATHS "$ENV{MINGW_PREFIX}/include" "C:/msys64/mingw64/include")
        if (MAGIC_ENUM_INC)
            target_include_directories(magic_enum::magic_enum INTERFACE "${MAGIC_ENUM_INC}")
        endif()
    endif()
else()
    find_package(magic_enum REQUIRED)
endif()
find_package(tsl-robin-map REQUIRED)
if (NOT TARGET GPUOpen::VulkanMemoryAllocator)
    add_library(GPUOpen::VulkanMemoryAllocator INTERFACE IMPORTED)
    find_path(VMA_INC NAMES vk_mem_alloc.h PATHS "$ENV{MINGW_PREFIX}/include" "C:/msys64/mingw64/include")
    if (VMA_INC)
        target_include_directories(GPUOpen::VulkanMemoryAllocator INTERFACE "${VMA_INC}")
    endif()
endif()
find_package(PkgConfig REQUIRED)
pkg_check_modules(XXHASH REQUIRED IMPORTED_TARGET libxxhash)
if (WIN32)
    find_package(SDL3 QUIET CONFIG)
    if (TARGET SDL3::SDL3)
        add_library(PkgConfig::SDL3 INTERFACE IMPORTED)
        target_link_libraries(PkgConfig::SDL3 INTERFACE SDL3::SDL3)
    else()
        find_path(SDL3_INC NAMES SDL3/SDL.h PATHS "$ENV{SDL3_DIR}/include" "C:/msys64/mingw64/include")
        find_library(SDL3_LIB NAMES SDL3 libSDL3.dll.a PATHS "$ENV{SDL3_DIR}/lib" "C:/msys64/mingw64/lib")
        if (SDL3_INC AND SDL3_LIB)
            add_library(PkgConfig::SDL3 INTERFACE IMPORTED)
            target_include_directories(PkgConfig::SDL3 INTERFACE "${SDL3_INC}")
            target_link_libraries(PkgConfig::SDL3 INTERFACE "${SDL3_LIB}")
        else()
            pkg_check_modules(SDL3 REQUIRED IMPORTED_TARGET sdl3)
        endif()
    endif()
else()
    pkg_check_modules(SDL3 REQUIRED IMPORTED_TARGET sdl3)
    pkg_check_modules(X11 REQUIRED IMPORTED_TARGET x11)
endif()
# zlib-ng 2.2.x, built from the pinned submodule gpu/third_party/zlib-ng (zlib licence, licenses/zlib-ng.txt) as a
# static library behind the engine's inflate (shim/bbport_fast_inflate.h, BB_FAST_INFLATE). Required.
# Runtime CPU dispatch (WITH_RUNTIME_CPU_DETECTION): its SIMD files carry their own per-file flags, so it stays safe
# on older CPUs; zlib-ng turns LTO off for itself unless WITH_NATIVE_INSTRUCTIONS is on (kept off).
if (NOT EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/third_party/zlib-ng/CMakeLists.txt")
    message(FATAL_ERROR "zlib-ng submodule missing: run `git submodule update --init gpu/third_party/zlib-ng`")
endif()
set(ZLIB_COMPAT OFF CACHE BOOL "" FORCE)
set(ZLIB_ENABLE_TESTS OFF CACHE BOOL "" FORCE)
set(WITH_GTEST OFF CACHE BOOL "" FORCE)
set(WITH_FUZZERS OFF CACHE BOOL "" FORCE)
set(WITH_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(WITH_BENCHMARK_APPS OFF CACHE BOOL "" FORCE)
set(WITH_NATIVE_INSTRUCTIONS OFF CACHE BOOL "" FORCE)
set(WITH_RUNTIME_CPU_DETECTION ON CACHE BOOL "" FORCE)
set(bb_saved_shared_libs "${BUILD_SHARED_LIBS}")
set(BUILD_SHARED_LIBS OFF)
add_subdirectory(third_party/zlib-ng EXCLUDE_FROM_ALL)
set(BUILD_SHARED_LIBS "${bb_saved_shared_libs}")
add_library(zlibng::zlibng INTERFACE IMPORTED)
target_link_libraries(zlibng::zlibng INTERFACE zlib)
target_compile_definitions(zlibng::zlibng INTERFACE BB_HAVE_ZLIB_NG)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/third_party/zlib-ng/zlib-ng.h.in" bb_zng_ver_line REGEX "define ZLIBNG_VERSION ")
message(STATUS "zlib-ng: built from gpu/third_party/zlib-ng (${bb_zng_ver_line})")
# zstd: vendored (git submodule third_party/zstd, a facebook/zstd release tag; BSD licence, licenses/zstd.txt), built
# static from source (build/cmake, no programs / tests / shared / legacy decoders; compiled with the port's own flags,
# no -march). Used by the faster-loading format (zstd081, bbport_zstd_inflate.h) and bb-zstdpack.
set(ZSTD_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/zstd")
if (NOT EXISTS "${ZSTD_ROOT}/build/cmake/CMakeLists.txt")
    message(FATAL_ERROR "zstd submodule missing: run `git submodule update --init third_party/zstd`")
endif()
set(ZSTD_BUILD_PROGRAMS OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_CONTRIB OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_STATIC ON CACHE BOOL "" FORCE)
set(ZSTD_LEGACY_SUPPORT OFF CACHE BOOL "" FORCE)
add_subdirectory("${ZSTD_ROOT}/build/cmake" "${CMAKE_BINARY_DIR}/zstd" EXCLUDE_FROM_ALL)
add_library(zstd::zstd INTERFACE IMPORTED)
target_link_libraries(zstd::zstd INTERFACE libzstd_static)
target_include_directories(zstd::zstd INTERFACE "${ZSTD_ROOT}/lib")
target_compile_definitions(zstd::zstd INTERFACE BB_HAVE_ZSTD)
if (WIN32)
    if (NOT TARGET miniz::miniz)
        add_library(miniz::miniz INTERFACE IMPORTED)
        find_path(MINIZ_INC NAMES miniz.h PATHS "$ENV{MINGW_PREFIX}/include" "C:/msys64/mingw64/include")
        if (MINIZ_INC)
            target_include_directories(miniz::miniz INTERFACE "${MINIZ_INC}")
        endif()
        find_library(MINIZ_LIB NAMES miniz libminiz.a PATHS "$ENV{MINGW_PREFIX}/lib" "C:/msys64/mingw64/lib")
        if (MINIZ_LIB)
            target_link_libraries(miniz::miniz INTERFACE "${MINIZ_LIB}")
        endif()
    endif()
else()
    find_package(miniz REQUIRED)
endif()
find_package(Zydis REQUIRED)
find_program(GLSLANG_COMPILER NAMES glslang glslangValidator PATHS "C:/msys64/mingw64/bin" REQUIRED)

set(SIRIT_USE_SYSTEM_SPIRV_HEADERS OFF CACHE BOOL "" FORCE)
add_subdirectory(third_party/sirit EXCLUDE_FROM_ALL)

# bbport: FSR 3.1 temporal upscaling / frame generation, native Vulkan (MIT, FireBurn/FSR-Vulkan).
set(FFX_VK_PORTABLE_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(FFX_VK_PORTABLE_BUILD_PROBE OFF CACHE BOOL "" FORCE)
# FSR 3.1.6 frame generation (from Supermedo/bloodborne_pc PR #69 by FIocker).
set(FFX_VK_PORTABLE_BUILD_FSR3_3_1_5_SCAFFOLD ON CACHE BOOL "" FORCE)
add_subdirectory(third_party/fsr-vulkan EXCLUDE_FROM_ALL)

# Host shaders -> headers (same scheme as shadPS4's host_shaders/CMakeLists.txt).
set(SHADER_SRC ${CMAKE_CURRENT_SOURCE_DIR}/shadps4/video_core/host_shaders)
set(SHADER_INCLUDE ${CMAKE_CURRENT_BINARY_DIR}/include)
set(SHADER_DIR ${SHADER_INCLUDE}/video_core/host_shaders)
set(SHADER_HEADERS "")
function(add_host_shader FILENAME SHADER_NAME)
    set(OUT ${SHADER_DIR}/${SHADER_NAME}.h)
    string(TOUPPER ${SHADER_NAME} SYMBOL)
    set(DEFINES ${ARGN})
    list(TRANSFORM DEFINES PREPEND "-D")
    add_custom_command(OUTPUT ${OUT}
        COMMAND ${CMAKE_COMMAND} -E make_directory ${SHADER_DIR}
        COMMAND ${GLSLANG_COMPILER} --target-env vulkan1.3 -o ${OUT} --vn ${SYMBOL} ${DEFINES} ${SHADER_SRC}/${FILENAME}
        COMMAND ${CMAKE_COMMAND} "-DHEADER_FILE=${OUT}" -P ${SHADER_SRC}/AddShaderHeaderInclude.cmake
        DEPENDS ${SHADER_SRC}/${FILENAME} VERBATIM)
    set(SHADER_HEADERS ${SHADER_HEADERS} ${OUT} PARENT_SCOPE)
endfunction()
add_host_shader(color_to_ms_depth.frag color_to_ms_depth_frag)
add_host_shader(ms_image_blit.frag ms_image_blit_frag)
add_host_shader(ms_image_blit.frag ms_image_blit_msaa_frag SRC_MSAA=1)
add_host_shader(fault_buffer_process.comp fault_buffer_process_comp)
add_host_shader(fs_tri.vert fs_tri_vert)
add_host_shader(fsr.comp fsr_easu_comp SAMPLE_EASU=1)
add_host_shader(fsr.comp fsr_rcas_comp SAMPLE_RCAS=1)
add_host_shader(post_process.frag post_process_frag)
add_host_shader(hdr_compose.frag hdr_compose_frag)
add_host_shader(camera_motion.comp camera_motion_comp)
add_host_shader(upscale_merge.comp upscale_merge_comp)
add_host_shader(upscale_reactive.comp upscale_reactive_comp)
add_host_shader(fg_depth.comp fg_depth_comp)
add_host_shader(fg_hud.comp fg_hud_comp)
add_host_shader(taa.comp taa_comp)
add_host_shader(taa_sharpen.comp taa_sharpen_comp)
add_host_shader(taa_sharpen.comp taa_sharpen_ldr_comp LDR_OUTPUT=1)
add_host_shader(fsr4_color.comp fsr4_decode_comp)
add_host_shader(fsr4_color.comp fsr4_encode_comp ENCODE=1)
add_host_shader(fsr4_reactive.comp fsr4_reactive_comp)
add_host_shader(buffer_multi_copy.comp buffer_multi_copy_comp)
add_host_shader(occlusion_resolve.comp occlusion_resolve_comp)
add_host_shader(gpu_timestamp.comp gpu_timestamp_comp)
add_host_shader(indirect_guard.comp indirect_guard_comp)
add_host_shader(indirect_draw_guard.comp indirect_draw_guard_comp)
add_host_shader(depth_resample.frag depth_resample_frag)
add_host_shader(depth_resample.frag depth_stencil_resample_frag HAS_STENCIL=1)
add_host_shader(depth_resample.frag depth_stencil_bits_frag STENCIL_BITS=1)
add_host_shader(camera_motion.comp camera_motion_debug_comp DEBUG_OVERLAY=1)
foreach(BPP IN ITEMS 8 16 32 64 96 128)
    add_host_shader(tiling.comp tiling_micro_${BPP}_comp BITS_PER_PIXEL=${BPP} IS_MACRO_TILED=0)
    add_host_shader(tiling.comp tiling_macro_${BPP}_comp BITS_PER_PIXEL=${BPP} IS_MACRO_TILED=1)
endforeach()
add_custom_target(host_shaders DEPENDS ${SHADER_HEADERS})

file(GLOB_RECURSE VIDEO_CORE CONFIGURE_DEPENDS shadps4/video_core/*.cpp)
file(GLOB_RECURSE RECOMPILER CONFIGURE_DEPENDS shadps4/shader_recompiler/*.cpp)
list(FILTER VIDEO_CORE EXCLUDE REGEX "renderdoc\\.cpp$")
set(COMMON
    shadps4/common/decoder.cpp shadps4/common/error.cpp
    shadps4/common/io_file.cpp shadps4/common/native_clock.cpp shadps4/common/number_utils.cpp
    shadps4/common/path_util.cpp shadps4/common/rdtsc.cpp shadps4/common/spin_lock.cpp shadps4/common/recursive_lock.cpp
    shadps4/common/string_util.cpp shadps4/common/thread.cpp shadps4/common/signal_context.cpp
    shim/common/logging/log.cpp)
file(GLOB AVPLAYER CONFIGURE_DEPENDS shadps4/core/libraries/avplayer/*.cpp)
pkg_check_modules(FFMPEG REQUIRED IMPORTED_TARGET libavformat libavcodec libavutil libswscale libswresample)
file(GLOB SHIM_SOURCES CONFIGURE_DEPENDS shim/*.cpp shim/*/*.cpp)
# The layer's own modules (independent of the shadPS4 code): layer/.
file(GLOB LAYER_SOURCES CONFIGURE_DEPENDS layer/*.cpp)
# Game profiles (what the translator knows about one game, out of its core): games/.
file(GLOB GAME_SOURCES CONFIGURE_DEPENDS games/*.cpp)
# The translator's own command processor (docs/TRANSLATOR_ARCHITECTURE.ru.md, step 2): cp/.
file(GLOB CP_SOURCES CONFIGURE_DEPENDS cp/*.cpp)
if (WIN32)
    add_library(bbgpu STATIC ${VIDEO_CORE} ${RECOMPILER} ${COMMON} ${SHIM_SOURCES} ${LAYER_SOURCES} ${GAME_SOURCES} ${CP_SOURCES}
        shadps4/core/libraries/gnmdriver/gnmdriver.cpp
        shadps4/core/libraries/videoout/driver.cpp shadps4/core/libraries/videoout/video_out.cpp
        shadps4/core/libraries/kernel/equeue.cpp ${AVPLAYER}
        shadps4/core/libraries/videodec/video_utils.cpp)
else()
    add_library(bbgpu SHARED ${VIDEO_CORE} ${RECOMPILER} ${COMMON} ${SHIM_SOURCES} ${LAYER_SOURCES} ${GAME_SOURCES} ${CP_SOURCES}
        shadps4/core/libraries/gnmdriver/gnmdriver.cpp
        shadps4/core/libraries/videoout/driver.cpp shadps4/core/libraries/videoout/video_out.cpp
        shadps4/core/libraries/kernel/equeue.cpp ${AVPLAYER}
        shadps4/core/libraries/videodec/video_utils.cpp)
endif()
add_dependencies(bbgpu host_shaders)
# The build's identity for the party version check (A9): "<VERSION> (<git describe>)", regenerated
# on every build, rewritten only when it changes (one small file recompiles after a commit).
set(BBPORT_BUILD_ID_C "${CMAKE_CURRENT_BINARY_DIR}/generated/bbport_build_id.c")
add_custom_target(bbport_build_id
    COMMAND ${CMAKE_COMMAND} -DSRC=${CMAKE_CURRENT_SOURCE_DIR}/.. -DOUT=${BBPORT_BUILD_ID_C}
            -DVERSION=${BBPORT_VERSION} -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/bbport_build_id.cmake
    BYPRODUCTS ${BBPORT_BUILD_ID_C}
    COMMENT "bbport build id" VERBATIM)
target_sources(bbgpu PRIVATE ${BBPORT_BUILD_ID_C})
add_dependencies(bbgpu bbport_build_id)
# The shader translator's identity for the shader cache (vk_cache_header.h): a hash of
# shadps4/shader_recompiler, regenerated on every build, rewritten only when it changes.
set(BBPORT_TRANSLATOR_ID_C "${CMAKE_CURRENT_BINARY_DIR}/generated/shader_translator_id.c")
add_custom_target(shader_translator_id
    COMMAND ${CMAKE_COMMAND} -DSRC=${CMAKE_CURRENT_SOURCE_DIR}/shadps4/shader_recompiler
            -DOUT=${BBPORT_TRANSLATOR_ID_C} -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/shader_translator_id.cmake
    BYPRODUCTS ${BBPORT_TRANSLATOR_ID_C}
    COMMENT "shader translator id" VERBATIM)
target_sources(bbgpu PRIVATE ${BBPORT_TRANSLATOR_ID_C})
add_dependencies(bbgpu shader_translator_id)
# In-game settings menu: Dear ImGui (third_party/imgui, MIT) with its Vulkan backend, and an
# embedded Cyrillic font (third_party/fonts).
target_sources(bbgpu PRIVATE third_party/imgui/imgui.cpp third_party/imgui/imgui_draw.cpp
    third_party/imgui/imgui_tables.cpp third_party/imgui/imgui_widgets.cpp
    third_party/imgui/backends/imgui_impl_vulkan.cpp)
target_include_directories(bbgpu PRIVATE third_party/imgui third_party/imgui/backends)
# Dear ImGui stays private to libbbgpu.so. The library is linked into bb-probe, so its exports are
# in the global symbol scope; a Vulkan layer carrying its own Dear ImGui without -Bsymbolic
# (vkShade 0.1) had its ImGui_ImplVulkan_Init bound to this copy, which called the Vulkan loader
# with the layer's down-chain physical device handle ("Invalid physicalDevice", abort).
set_source_files_properties(third_party/imgui/imgui.cpp third_party/imgui/imgui_draw.cpp
    third_party/imgui/imgui_tables.cpp third_party/imgui/imgui_widgets.cpp
    third_party/imgui/backends/imgui_impl_vulkan.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_compile_definitions(bbgpu PRIVATE IMGUI_IMPL_VULKAN_NO_PROTOTYPES
    BB_FONT_PATH="${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSans.ttf"
    BB_SERIF_FONT_PATH="${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSerif.ttf"
    BB_GAME_FONT_PATH="${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/LibreBaskerville.ttf")
set_source_files_properties(shim/bbport_overlay.cpp PROPERTIES
    OBJECT_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSans.ttf;${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/DejaVuSerif.ttf;${CMAKE_CURRENT_SOURCE_DIR}/third_party/fonts/LibreBaskerville.ttf")
# Code guest threads run in place of the game's (System V functions): no red zone (Windows
# exception frames from the write watch would land on it), and the ribbon writers compute the
# game's bits exactly (no fused multiply-adds).
set_source_files_properties(shim/bbport_stability.cpp PROPERTIES COMPILE_OPTIONS "-mno-red-zone")
# party_fourp.cpp: a top-level asm stub (H4) refers to C symbols, which LTO would discard.
set_source_files_properties(shim/party/party_fourp.cpp PROPERTIES COMPILE_OPTIONS "-fno-lto")
set_source_files_properties(shim/bbport_ribbons.cpp PROPERTIES COMPILE_OPTIONS
    "-mno-red-zone;-ffp-contract=off;-fno-fast-math")
target_include_directories(bbgpu PRIVATE shim layer games cp shadps4 ${SHADER_INCLUDE} third_party/gcn/include third_party/half/include)
target_compile_definitions(bbgpu PRIVATE BOOST_ASIO_STANDALONE NDEBUG)
if (WIN32)
    target_compile_definitions(bbgpu PRIVATE VK_USE_PLATFORM_WIN32_KHR)
endif()
target_compile_options(bbgpu PRIVATE -Wno-deprecated-declarations -Wno-missing-field-initializers)
if (NOT WIN32)
    # Loaded with bb-probe at startup (DT_NEEDED, never dlopen): thread_local access without a
    # TLS descriptor call (_dl_tlsdesc_return was ~2% of the draw recording thread).
    # (Windows: bbgpu is a static library linked into bbport.exe; ELF TLS models don't apply.)
    target_compile_options(bbgpu PRIVATE -ftls-model=initial-exec)
    # Runtime symbols (runtime_memory_*, runtime_process_*) resolve against bb-probe.
    target_link_options(bbgpu PRIVATE -Wl,--allow-shlib-undefined)
endif()
target_link_libraries(bbgpu PRIVATE ffx-vulkan::portable ffx-vulkan::fsr4-v07-vulkan
                                    ffx-vulkan::fsr3-vk-framegeneration-3.1.6)
if (WIN32)
    target_link_libraries(bbgpu PUBLIC Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum
        tsl::robin_map GPUOpen::VulkanMemoryAllocator PkgConfig::XXHASH PkgConfig::SDL3 PkgConfig::FFMPEG miniz::miniz zlibng::zlibng zstd::zstd Zydis::Zydis sirit ws2_32 iphlpapi synchronization)
else()
    target_link_libraries(bbgpu PUBLIC Vulkan::Headers fmt::fmt Boost::headers magic_enum::magic_enum
        tsl::robin_map GPUOpen::VulkanMemoryAllocator PkgConfig::XXHASH PkgConfig::SDL3 PkgConfig::X11 PkgConfig::FFMPEG miniz::miniz zlibng::zlibng zstd::zstd Zydis::Zydis sirit)
endif()

# Explicit test targets; neither launches the game nor needs a Vulkan device.
add_executable(shader-user-data-test EXCLUDE_FROM_ALL ../tests/test_shader_user_data.cpp)
target_compile_options(shader-user-data-test PRIVATE -UNDEBUG)
target_include_directories(shader-user-data-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(shader-user-data-test PRIVATE fmt::fmt Boost::headers)

add_executable(sirit-null-id-test EXCLUDE_FROM_ALL ../tests/test_sirit_null_id.cpp)
target_link_libraries(sirit-null-id-test PRIVATE sirit)

add_executable(motion-history-test EXCLUDE_FROM_ALL ../tests/test_motion_history.cpp)
target_compile_options(motion-history-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(motion-history-test PRIVATE ..)
add_executable(motion-shader-test EXCLUDE_FROM_ALL ../tests/test_motion_shaders.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(motion-shader-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(motion-shader-test PRIVATE bbgpu)
# Out of VRAM for a new image: the reclaim rounds (from Supermedo/bloodborne_pc 5f56ed6a).
add_executable(vram-reclaim-test EXCLUDE_FROM_ALL ../tests/test_vram_reclaim.cpp)
target_compile_options(vram-reclaim-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(vram-reclaim-test PRIVATE ..)
# The texture collector's marks, levels and per-frame quota (texture_cache/gc_policy.h).
# The WAIT_REG_MEM can-never-pass rule (video_core/amdgpu/wait_reg_mem_logic.h).
add_executable(wait-reg-mem-test EXCLUDE_FROM_ALL ../tests/test_wait_reg_mem.cpp)
target_compile_options(wait-reg-mem-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(wait-reg-mem-test PRIVATE ..)
# A texture view's range clamped to its image (texture_cache/view_clamp.h; Nightwatch 0be48e30).
add_executable(view-clamp-test EXCLUDE_FROM_ALL ../tests/test_view_clamp.cpp)
target_compile_options(view-clamp-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(view-clamp-test PRIVATE ..)
add_executable(gc-policy-test EXCLUDE_FROM_ALL ../tests/test_gc_policy.cpp)
target_compile_options(gc-policy-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(gc-policy-test PRIVATE ..)
# Scene-proxy release queue (renderer_vulkan/scene_proxy_release.h) and the watched store range
# (texture_cache/store_range.h), ported from Nightwatch a624786 / 403ba62.
add_executable(scene-proxy-release-test EXCLUDE_FROM_ALL ../tests/test_scene_proxy_release.cpp)
target_compile_options(scene-proxy-release-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(scene-proxy-release-test PRIVATE shadps4)
add_executable(ui-composition-test EXCLUDE_FROM_ALL ../tests/test_ui_composition.cpp)
target_compile_options(ui-composition-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(ui-composition-test PRIVATE ..)
add_executable(subresource-extent-test EXCLUDE_FROM_ALL ../tests/test_subresource_extent.cpp)
target_compile_options(subresource-extent-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(subresource-extent-test PRIVATE shim shadps4)
add_executable(cp-decoder-test EXCLUDE_FROM_ALL ../tests/test_cp_decoder.cpp cp/cp_decoder.cpp)
target_compile_options(cp-decoder-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(cp-decoder-test PRIVATE cp)
# Frame generation (Supermedo/bloodborne_pc PR #69 by FIocker): presentation cadence and settings.
add_executable(fg-timing-test EXCLUDE_FROM_ALL ../tests/test_fg_timing.cpp)
target_include_directories(fg-timing-test PRIVATE .. shadps4)
target_compile_options(fg-timing-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(mouse-buttons-test EXCLUDE_FROM_ALL ../tests/test_mouse_buttons.cpp)
target_include_directories(mouse-buttons-test PRIVATE ..)
target_compile_options(mouse-buttons-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
add_executable(fg-settings-test EXCLUDE_FROM_ALL ../tests/test_fg_settings.cpp shim/bbport_settings.cpp)
target_include_directories(fg-settings-test PRIVATE .. shim)
target_compile_options(fg-settings-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
# NVIDIA Reflex's CPU side (Supermedo/bloodborne_pc PR #69 by FIocker): simulation cycles, locks.
add_executable(reflex-cpu-test EXCLUDE_FROM_ALL ../tests/test_reflex_cpu.cpp
    shadps4/video_core/renderer_vulkan/vk_reflex.cpp shim/bbport_settings.cpp)
target_include_directories(reflex-cpu-test PRIVATE ${CMAKE_CURRENT_SOURCE_DIR} shim shadps4 third_party/gcn/include)
target_compile_options(reflex-cpu-test PRIVATE -UNDEBUG)
target_link_libraries(reflex-cpu-test PRIVATE Vulkan::Headers fmt::fmt)
if (WIN32)
    target_compile_definitions(reflex-cpu-test PRIVATE VK_USE_PLATFORM_WIN32_KHR)
endif()
# Swapchain acquire / recreation rules (vk_swapchain_rules.h): suboptimal acquires, frame index.
add_executable(surface-format-rules-test EXCLUDE_FROM_ALL ../tests/test_surface_format_rules.cpp)
target_compile_options(surface-format-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(surface-format-rules-test PRIVATE ..)
add_executable(swapchain-rules-test EXCLUDE_FROM_ALL ../tests/test_swapchain_rules.cpp)
target_compile_options(swapchain-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(swapchain-rules-test PRIVATE ..)
# Native HDR output (shim/bbport_hdr.h, I4): PQ, Rec.2020, the inverse tone curve, settings.
add_executable(hdr-test EXCLUDE_FROM_ALL ../tests/test_hdr.cpp shim/bbport_settings.cpp)
target_compile_options(hdr-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(hdr-test PRIVATE .. shim)
add_executable(settings-test EXCLUDE_FROM_ALL ../tests/test_settings.cpp shim/bbport_settings.cpp)
target_compile_options(settings-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(settings-test PRIVATE .. shim)
# The port's pages in the game's System menu (shim/bbport_game_menu_pages.cpp): limits, settings, party buttons.
add_executable(game-menu-pages-test EXCLUDE_FROM_ALL ../tests/test_game_menu_pages.cpp shim/bbport_game_menu_pages.cpp shim/party/party_npctalk.cpp
    shim/bbport_settings.cpp shim/party/party_status.cpp shim/party/party_balance_rules.cpp shim/net/json.cpp)
target_compile_definitions(game-menu-pages-test PRIVATE BB_PARTY_NPCTALK_NO_GAME)
target_compile_options(game-menu-pages-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(game-menu-pages-test PRIVATE .. shim)
set_target_properties(game-menu-pages-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The same pages with the party flow's rows: no page shows more rows than its slots in any party state.
add_executable(game-menu-rows-test EXCLUDE_FROM_ALL ../tests/test_game_menu_rows.cpp shim/bbport_game_menu_pages.cpp shim/party/party_npctalk.cpp
    shim/party/party_flow_rows.cpp shim/bbport_settings.cpp shim/party/party_status.cpp shim/party/party_balance_rules.cpp
    shim/net/json.cpp)
target_compile_definitions(game-menu-rows-test PRIVATE BB_PARTY_NPCTALK_NO_GAME)
target_compile_options(game-menu-rows-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(game-menu-rows-test PRIVATE .. shim)
set_target_properties(game-menu-rows-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

add_executable(scene-resolution-test EXCLUDE_FROM_ALL ../tests/test_scene_resolution.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(scene-resolution-test PRIVATE shim shadps4 third_party/gcn/include)
# The test's Vulkan-Hpp inline methods have a different set of platform extensions
# from vk_platform.cpp. Keep them local and use an explicit dispatcher in the test.
target_compile_options(scene-resolution-test PRIVATE -fPIC)
set_source_files_properties(../tests/test_scene_resolution.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(scene-resolution-test PRIVATE bbgpu)
add_executable(taa-shader-test EXCLUDE_FROM_ALL ../tests/test_taa_shader.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(taa-shader-test PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include)
target_compile_options(taa-shader-test PRIVATE -fPIC)
set_source_files_properties(../tests/test_taa_shader.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(taa-shader-test PRIVATE bbgpu)
add_dependencies(taa-shader-test host_shaders)

# eboot_image.h: a SELF eboot.bin and a raw-ELF eboot.elf give the same co-op identity image.
add_executable(eboot-image-test EXCLUDE_FROM_ALL ../tests/test_eboot_image.cpp)
add_executable(camera-motion-test EXCLUDE_FROM_ALL ../tests/test_camera_motion.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(camera-motion-test PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include)
target_compile_options(camera-motion-test PRIVATE -fPIC)
target_link_libraries(camera-motion-test PRIVATE bbgpu)
add_dependencies(camera-motion-test host_shaders)

# SharedMemoryBarrierPass: size-1 workgroup dimensions are not divergent (shadPS4 08225c2b3). No GPU.
add_executable(lds-barrier-test EXCLUDE_FROM_ALL ../tests/test_lds_barrier.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(lds-barrier-test PRIVATE shim shadps4 third_party/gcn/include)
target_link_libraries(lds-barrier-test PRIVATE bbgpu)
add_executable(translation-memory-test EXCLUDE_FROM_ALL ../tests/test_translation_memory.cpp
    ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(translation-memory-test PRIVATE shim shadps4 third_party/gcn/include)
target_compile_options(translation-memory-test PRIVATE -fPIC)
set_source_files_properties(../tests/test_translation_memory.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(translation-memory-test PRIVATE bbgpu)
# The Vulkan tests share bbgpu's headers, so they see them with bbgpu's configuration: NDEBUG
# (Vulkan-Hpp's DispatchLoaderBase has an extra member without it) and, on Windows,
# VK_USE_PLATFORM_WIN32_KHR. PE/COFF merges the tests' inline Vulkan-Hpp methods (COMDAT) with
# bbgpu's whatever their visibility; with another DispatchLoaderDynamic layout bbgpu's dispatcher
# was filled at the wrong offsets ("Vulkan 1.3 is required, but only 1.0 is supported by
# instance"). The tests turn assert() back on after those headers (#undef NDEBUG).
foreach(vulkan_test scene-resolution-test taa-shader-test camera-motion-test translation-memory-test)
    target_compile_definitions(${vulkan_test} PRIVATE NDEBUG)
    if (WIN32)
        target_compile_definitions(${vulkan_test} PRIVATE VK_USE_PLATFORM_WIN32_KHR)
    endif()
endforeach()
if (WIN32)
    target_compile_definitions(motion-shader-test PRIVATE VK_USE_PLATFORM_WIN32_KHR)
    target_compile_definitions(lds-barrier-test PRIVATE VK_USE_PLATFORM_WIN32_KHR)
    # bbgpu's Windows dependencies (as bbport links them): NtSetInformationFile (io_file.cpp) etc.
    foreach(vulkan_test motion-shader-test lds-barrier-test scene-resolution-test taa-shader-test camera-motion-test
            translation-memory-test)
        target_link_libraries(${vulkan_test} PRIVATE ws2_32 iphlpapi synchronization dbghelp ntdll winmm)
    endforeach()
endif()

# bbport: the generated SRT walker with tables that change between draws (null and bad pointers):
# ninja -C out/gpu srt-walker-test, then run it. No GPU.
add_executable(srt-walker-test EXCLUDE_FROM_ALL ../tests/test_srt_walker.cpp ../tests/test_gpu_runtime_stubs.cpp)
target_include_directories(srt-walker-test PRIVATE shim shadps4 ${SHADER_INCLUDE} third_party/gcn/include)
target_compile_options(srt-walker-test PRIVATE -UNDEBUG -fPIC)
set_source_files_properties(../tests/test_srt_walker.cpp PROPERTIES
    COMPILE_OPTIONS "-fvisibility=hidden;-fvisibility-inlines-hidden")
target_link_libraries(srt-walker-test PRIVATE bbgpu)
if (WIN32)
    target_link_libraries(srt-walker-test PRIVATE onecore dbghelp ntdll winmm)
endif()

# Party network library (shim/net): STUN, vport framing, the network simulator and a loopback
# UDP exchange through the guest-facing socket functions. ninja -C out/gpu party-net-test
file(GLOB PARTY_NET_SOURCES CONFIGURE_DEPENDS shim/net/*.cpp)
add_executable(party-net-test EXCLUDE_FROM_ALL ../tests/test_party_net.cpp ${PARTY_NET_SOURCES})
target_compile_options(party-net-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-net-test PRIVATE shim/net ..)
set_target_properties(party-net-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-net-test PRIVATE ws2_32 iphlpapi synchronization)
endif()

# Party host service (shim/net, A3): rooms, events, heartbeats, signaling resolve, FromApi through
# sceHttp, Matching2/Signaling over LocalHost. ninja -C out/gpu party-host-test
add_executable(party-host-test EXCLUDE_FROM_ALL ../tests/test_party_host.cpp ${PARTY_NET_SOURCES})
target_compile_options(party-host-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-host-test PRIVATE shim/net shim ..)
set_target_properties(party-host-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-host-test PRIVATE ws2_32 iphlpapi synchronization)
endif()

# bbport: FSR 4 benchmark outside the game (tools/fsr4_bench.cpp): ninja -C out/gpu fsr4-bench.
add_executable(upscaler-support-test EXCLUDE_FROM_ALL ../tests/test_upscaler_support.cpp
    shim/bbport_settings.cpp)
target_include_directories(upscaler-support-test PRIVATE shim)
target_compile_options(upscaler-support-test PRIVATE -UNDEBUG)

add_executable(fsr4-bench EXCLUDE_FROM_ALL tools/fsr4_bench.cpp
    shadps4/video_core/renderer_vulkan/fsr411/fsr411.cpp)
target_include_directories(fsr4-bench PRIVATE shadps4/video_core/renderer_vulkan/fsr411)
target_link_libraries(fsr4-bench PRIVATE ffx-vulkan::fsr4-v07-vulkan ffx-vulkan::fsr4-v07-assets Vulkan::Vulkan)

file(GLOB RUNTIME_SOURCES "${CMAKE_CURRENT_SOURCE_DIR}/../src/runtime*.c")
if (WIN32)
    list(APPEND RUNTIME_SOURCES
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/win32_compat.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/../src/win32_memory.c"
    )
endif()
add_executable(bbport
    ../src/probe.c
    ${RUNTIME_SOURCES}
    ../src/vulkan_smoke.c
)
if (WIN32)
    # The exe's version resource (Properties -> Details): file and product version.
    enable_language(RC)
    # Exactly four numbers (0.5 -> 0,5,0,0; 0.5.1 -> 0,5,1,0) for FILEVERSION / PRODUCTVERSION.
    string(REPLACE "." ";" _bb_ver_parts "${BBPORT_VERSION}")
    list(APPEND _bb_ver_parts 0 0 0)
    list(SUBLIST _bb_ver_parts 0 4 _bb_ver_parts)
    string(REPLACE ";" "," BBPORT_VERSION_COMMAS "${_bb_ver_parts}")
    configure_file(../src/bbport.rc.in "${CMAKE_CURRENT_BINARY_DIR}/bbport.rc" @ONLY)
    target_sources(bbport PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/bbport.rc")
    # The manifest (UTF-8 code page) is a resource: rebuild the .rc when it changes.
    set_source_files_properties("${CMAKE_CURRENT_BINARY_DIR}/bbport.rc" PROPERTIES
        OBJECT_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/../src/bbport.manifest")
endif()
target_include_directories(bbport PRIVATE .. ../src)
target_link_libraries(bbport PRIVATE bbgpu "${CMAKE_CURRENT_SOURCE_DIR}/../out/libatrac9.a" Vulkan::Vulkan)
if (WIN32)
    target_link_libraries(bbport PRIVATE ws2_32 iphlpapi synchronization dbghelp ntdll winmm)
    target_link_options(bbport PRIVATE "-Wl,--disable-dynamicbase" "-Wl,--disable-high-entropy-va")
endif()
set_target_properties(bbport PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")
# bbport: strip the shipped exe (Mrsuss60/bloodborne_pc_windows_port a5de3761: ~100 MB -> ~12 MB).
# The debug info moves to bbport.exe.debug next to it with a debuglink, so addr2line/gdb on a crash
# log's "bbport.exe+0x..." offsets still work with the matching build; keep that file with the
# release build, do not ship it. Runtime needs no symbols (crash logs print module offsets; PGO
# profiles are keyed by object path). Default: with LTO, i.e. release builds; agent builds
# (BB_LTO=OFF) keep their symbols in the exe.
option(BB_STRIP "Strip bbport.exe after linking (debug info kept in bbport.exe.debug)" ${BB_LTO})
if (BB_STRIP AND CMAKE_OBJCOPY AND CMAKE_STRIP)
    add_custom_command(TARGET bbport POST_BUILD
        COMMAND "${CMAKE_OBJCOPY}" --only-keep-debug "$<TARGET_FILE:bbport>" "$<TARGET_FILE:bbport>.debug"
        COMMAND "${CMAKE_STRIP}" -s "$<TARGET_FILE:bbport>"
        COMMAND "${CMAKE_OBJCOPY}" "--add-gnu-debuglink=$<TARGET_FILE:bbport>.debug" "$<TARGET_FILE:bbport>"
        COMMENT "Stripping bbport (debug info: bbport.exe.debug)" VERBATIM)
endif()

# Runtime unit tests (tests/test_sema.c, tests/test_content.c) for tests/test_sema.py and
# tests/test_content.py, which run out/sema-test and out/content-test (build.sh --test builds them
# on Linux). cmake --build out/gpu --target sema-test content-test
add_executable(sema-test EXCLUDE_FROM_ALL ../tests/test_sema.c ${RUNTIME_SOURCES})
target_include_directories(sema-test PRIVATE .. ../src)
target_compile_options(sema-test PRIVATE -UNDEBUG)
target_link_libraries(sema-test PRIVATE bbgpu "${CMAKE_CURRENT_SOURCE_DIR}/../out/libatrac9.a")
add_executable(thread-release-test EXCLUDE_FROM_ALL ../tests/test_thread_release.c ${RUNTIME_SOURCES})
target_include_directories(thread-release-test PRIVATE .. ../src)
target_compile_options(thread-release-test PRIVATE -UNDEBUG)
target_link_libraries(thread-release-test PRIVATE bbgpu "${CMAKE_CURRENT_SOURCE_DIR}/../out/libatrac9.a")
add_executable(content-test EXCLUDE_FROM_ALL ../tests/test_content.c ../src/runtime_content.c)
target_include_directories(content-test PRIVATE .. ../src)
target_compile_options(content-test PRIVATE -UNDEBUG -Wall -Wextra)
# -Werror for the test only: win32_compat.c redefines WIN32_LEAN_AND_MEAN (also set globally).
set_source_files_properties(../tests/test_content.c PROPERTIES COMPILE_OPTIONS -Werror)
target_compile_definitions(content-test PRIVATE _GNU_SOURCE)
if (WIN32)
    target_link_libraries(sema-test PRIVATE ws2_32 iphlpapi synchronization dbghelp ntdll winmm)
    target_link_libraries(thread-release-test PRIVATE ws2_32 iphlpapi synchronization dbghelp ntdll winmm)
    target_sources(content-test PRIVATE ../src/win32_compat.c)
    target_link_libraries(content-test PRIVATE ws2_32)
endif()
set_target_properties(sema-test thread-release-test content-test PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")

# src/crash_regmem.h (crash dump register memory, site decodes): cmake --build out/gpu --target crash-regmem-test
add_executable(crash-regmem-test EXCLUDE_FROM_ALL ../tests/test_crash_regmem.c)
target_include_directories(crash-regmem-test PRIVATE .. ../src)
target_compile_options(crash-regmem-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(crash-regmem-test PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")

# src/havok_event_guard.h (a Havok behaviour event of a freed animation skipped, CL-078659):
# cmake --build out/gpu --target havok-event-guard-test
add_executable(havok-event-guard-test EXCLUDE_FROM_ALL ../tests/test_havok_event_guard.c)
target_include_directories(havok-event-guard-test PRIVATE .. ../src)
target_compile_options(havok-event-guard-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(havok-event-guard-test PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")

# src/runtime_pad.c with the button prompts' sets and labels (src/pad_prompts.h); build.bat also
# builds it as out/pad-test.exe. cmake --build out/gpu --target pad-test
add_executable(pad-test EXCLUDE_FROM_ALL ../tests/test_pad.c)
target_include_directories(pad-test PRIVATE .. ../src)
target_compile_options(pad-test PRIVATE -UNDEBUG -Wall -Wextra)
target_link_libraries(pad-test PRIVATE PkgConfig::SDL3)

add_executable(bb-gpu-capabilities ../tools/gpu_capabilities.c)
target_include_directories(bb-gpu-capabilities PRIVATE .. ../src)
target_link_libraries(bb-gpu-capabilities PRIVATE Vulkan::Vulkan PkgConfig::SDL3)
set_target_properties(bb-gpu-capabilities PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")

# bb-zstdpack (tools/zstdpack): the one-time game file converter for faster loading (zstd081). Static zstd + zlib-ng.
# Both libraries are vendored and required now (zngsub081 / zstd081), so the converter is always built.
add_executable(bb-zstdpack ../tools/zstdpack/zstdpack.cpp)
target_link_libraries(bb-zstdpack PRIVATE zlibng::zlibng zstd::zstd)
target_link_options(bb-zstdpack PRIVATE -static)
set_target_properties(bb-zstdpack PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${BB_OUT_DIR}")

# The open party's join rule (party_open_rules.h). ninja -C out/gpu party-open-test
add_executable(party-open-test EXCLUDE_FROM_ALL ../tests/test_party_open.cpp)
target_compile_options(party-open-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-open-test PRIVATE shim)
set_target_properties(party-open-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# Party link (shim/party: PartyLink control channel, party codes, UPnP, public address) with
# monocypher 4.0.2 (third_party/monocypher, BSD-2-Clause OR CC0-1.0). ninja -C out/gpu party-link-test
target_sources(bbgpu PRIVATE third_party/monocypher/monocypher.c)
if (WIN32)
    target_link_libraries(bbgpu PUBLIC ole32 oleaut32)
endif()
# The link layer only: the other shim/party files (runtime wiring, game-side co-op) need the game.
set(PARTY_LINK_SOURCES shim/party/party_link.cpp shim/party/party_options.cpp shim/party/party_rudp.cpp shim/party/party_code.cpp shim/party/party_addr.cpp
    shim/party/party_crypto.cpp shim/party/party_lan.cpp shim/party/upnp_win.cpp)
add_executable(party-link-test EXCLUDE_FROM_ALL ../tests/test_party_link.cpp ${PARTY_LINK_SOURCES}
    shim/net/net_stun.cpp shim/net/netsim.cpp third_party/monocypher/monocypher.c)
target_compile_options(party-link-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-link-test PRIVATE shim)
set_target_properties(party-link-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-link-test PRIVATE ws2_32 iphlpapi ole32 oleaut32)
endif()
# Cheat watch (report only): ninja -C out/gpu party-cheat-watch-test
add_executable(party-cheat-watch-test EXCLUDE_FROM_ALL ../tests/test_party_cheat_watch.cpp)
target_compile_options(party-cheat-watch-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-cheat-watch-test PRIVATE shim)
set_target_properties(party-cheat-watch-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# NAT traversal (F2): the NAT model against simulated NATs, the netsim NAT kinds, the DHT
# rendezvous (fake DHT nodes on loopback only) and the route table (member relay, IPv6; 0.7.1).
# ninja -C out/gpu party-nat-test
add_executable(party-nat-test EXCLUDE_FROM_ALL ../tests/test_party_nat.cpp ${PARTY_LINK_SOURCES}
    shim/party/party_nat.cpp shim/party/party_rdv.cpp shim/party/party_netpath.cpp shim/net/party_route.cpp
    shim/net/party_udp.cpp shim/net/net_stun.cpp shim/net/netsim.cpp
    third_party/monocypher/monocypher.c)
target_compile_options(party-nat-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-nat-test PRIVATE shim)
set_target_properties(party-nat-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-nat-test PRIVATE ws2_32 iphlpapi ole32 oleaut32)
endif()
# B2's peer event ops and which role may receive them (shim/party/party_b2_ops.h). ninja -C out/gpu party-b2-ops-test
add_executable(party-b2-ops-test EXCLUDE_FROM_ALL ../tests/test_party_b2_ops.cpp)
target_include_directories(party-b2-ops-test PRIVATE shim)
target_compile_options(party-b2-ops-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(party-b2-ops-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The co-op hook site table (shim/party/coop_sites.h, patches/coop-sites.json) and, with BB_TEST_EBOOT, the game.
# ninja -C out/gpu coop-sites-test
add_executable(coop-sites-test EXCLUDE_FROM_ALL ../tests/test_coop_sites.cpp)
target_include_directories(coop-sites-test PRIVATE shim)
target_compile_definitions(coop-sites-test PRIVATE COOP_SITES_JSON="${CMAKE_CURRENT_SOURCE_DIR}/../patches/coop-sites.json")
target_compile_options(coop-sites-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(coop-sites-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The party port's game-datagram gate (shim/net/party_game_admit.h). ninja -C out/gpu game-admit-test
add_executable(game-admit-test EXCLUDE_FROM_ALL ../tests/test_game_admit.cpp)
target_include_directories(game-admit-test PRIVATE shim)
target_compile_options(game-admit-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(game-admit-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Stale collision records on remote players (ChrPreStepHook): NPCs and the local player untouched.
# ninja -C out/gpu party-collision-test
add_executable(party-collision-test EXCLUDE_FROM_ALL ../tests/test_party_collision.cpp)
target_include_directories(party-collision-test PRIVATE shim)
target_compile_options(party-collision-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(party-collision-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The in-game party flow's pure parts (shim/party/party_flow.cpp: party.json with the DPAPI-protected
# password, the action planner, the relaunch file). ninja -C out/gpu party-flow-test
add_executable(party-flow-test EXCLUDE_FROM_ALL ../tests/test_party_flow.cpp shim/party/party_flow.cpp shim/net/json.cpp)
target_compile_options(party-flow-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-flow-test PRIVATE shim)
set_target_properties(party-flow-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party campaign start (C1, shim/party/party_start.cpp; in bbgpu through SHIM_SOURCES): readiness,
# bell grant plan, lobby ring decisions. ninja -C out/gpu party-start-test
add_executable(party-start-test EXCLUDE_FROM_ALL ../tests/test_party_start.cpp shim/party/party_start.cpp)
target_compile_options(party-start-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-start-test PRIVATE shim)
set_target_properties(party-start-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Stability fixes' pure decisions (shim/bbport_stability_logic.h). ninja -C out/gpu stability-logic-test
add_executable(stability-logic-test EXCLUDE_FROM_ALL ../tests/test_stability_logic.cpp ../tests/test_stability_guards.cpp)
target_compile_options(stability-logic-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(stability-logic-test PRIVATE shim)
set_target_properties(stability-logic-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Direct summon delivery (shim/party/party_dsummon.cpp): wire format, type-1 payload, decisions.
add_executable(party-dsummon-test EXCLUDE_FROM_ALL ../tests/test_party_dsummon.cpp shim/party/party_dsummon.cpp)
target_compile_options(party-dsummon-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-dsummon-test PRIVATE shim)
set_target_properties(party-dsummon-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Test aids (shim/party/test_newgame.cpp, BB_TEST_NEWGAME / BB_TEST_PROLOGUE_SKIP): the scripted
# new game driver against a model of the title menus. ninja -C out/gpu party-newgame-test
add_executable(party-newgame-test EXCLUDE_FROM_ALL ../tests/test_party_newgame.cpp shim/party/test_newgame.cpp)
target_compile_definitions(party-newgame-test PRIVATE BB_TEST_NEWGAME_NO_GAME)
target_compile_options(party-newgame-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-newgame-test PRIVATE shim)
set_target_properties(party-newgame-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Host session watchdog (shim/party/party_watchdog.cpp): when a stuck host session is stopped.
# ninja -C out/gpu party-watchdog-test
add_executable(party-watchdog-test EXCLUDE_FROM_ALL ../tests/test_party_watchdog.cpp shim/party/party_watchdog.cpp)
target_compile_options(party-watchdog-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-watchdog-test PRIVATE shim)
set_target_properties(party-watchdog-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party logging levels, areas, tags, rate limits, marks (shim/party/party_log.cpp; in bbgpu through
# SHIM_SOURCES). ninja -C out/gpu party-log-test
add_executable(party-log-test EXCLUDE_FROM_ALL ../tests/test_party_log.cpp shim/party/party_log.cpp
    shim/party/party_async_io.cpp)
target_compile_options(party-log-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-log-test PRIVATE shim)
set_target_properties(party-log-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The shared BB_PARTY on/off rule (party_env.h). ninja -C out/gpu party-env-test
add_executable(party-env-test EXCLUDE_FROM_ALL ../tests/test_party_env.cpp)
target_compile_options(party-env-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
set_target_properties(party-env-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# guest_stick test-step arguments (party_stick_args.h). ninja -C out/gpu party-stick-test
add_executable(party-stick-test EXCLUDE_FROM_ALL ../tests/test_party_stick.cpp)
target_compile_options(party-stick-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-stick-test PRIVATE shim)
set_target_properties(party-stick-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Navmesh test walker (shim/party/nav_walk.h). ninja -C out/gpu nav-walk-test
add_executable(nav-walk-test EXCLUDE_FROM_ALL ../tests/test_nav_walk.cpp)
target_compile_options(nav-walk-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(nav-walk-test PRIVATE shim)
set_target_properties(nav-walk-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# C5 spectate target (party_spectate.h). ninja -C out/gpu party-spectate-test
add_executable(party-spectate-test EXCLUDE_FROM_ALL ../tests/test_party_spectate.cpp)
target_compile_options(party-spectate-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-spectate-test PRIVATE shim)
set_target_properties(party-spectate-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Spectator hide rule (party_spectator_hide.h). ninja -C out/gpu party-spectator-hide-test
add_executable(party-spectator-hide-test EXCLUDE_FROM_ALL ../tests/test_party_spectator_hide.cpp)
target_compile_options(party-spectator-hide-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-spectator-hide-test PRIVATE shim)
set_target_properties(party-spectator-hide-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# I5 gather the party (party_gather_rules.h). ninja -C out/gpu party-gather-test
add_executable(party-gather-test EXCLUDE_FROM_ALL ../tests/test_party_gather.cpp)
target_compile_options(party-gather-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-gather-test PRIVATE shim)
set_target_properties(party-gather-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# 0.7.8 give items to a party member (party_give_rules.h). ninja -C out/gpu party-give-test
add_executable(party-give-test EXCLUDE_FROM_ALL ../tests/test_party_give.cpp)
target_compile_options(party-give-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-give-test PRIVATE shim)
set_target_properties(party-give-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# 0.7.3 lamp travel voting (party_vote_rules.h). ninja -C out/gpu party-vote-test
add_executable(party-vote-test EXCLUDE_FROM_ALL ../tests/test_party_vote.cpp)
target_compile_options(party-vote-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-vote-test PRIVATE shim)
set_target_properties(party-vote-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Remote player chrs shown by the port only after their member's data (party_remote_show_rules.h).
# ninja -C out/gpu party-remote-show-test
add_executable(party-remote-show-test EXCLUDE_FROM_ALL ../tests/test_party_remote_show.cpp)
target_compile_options(party-remote-show-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-remote-show-test PRIVATE shim)
set_target_properties(party-remote-show-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Deaths, rests and same-map lamps (party_death_rules.h). ninja -C out/gpu party-death-rules-test
add_executable(party-death-rules-test EXCLUDE_FROM_ALL ../tests/test_party_death_rules.cpp)
target_compile_options(party-death-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-death-rules-test PRIVATE shim)
set_target_properties(party-death-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Who runs an enemy's AI on a guest's game, the limbo boss target (party_enemyai_rules.h). ninja -C out/gpu party-enemyai-rules-test
add_executable(party-enemyai-rules-test EXCLUDE_FROM_ALL ../tests/test_party_enemyai_rules.cpp)
target_compile_options(party-enemyai-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-enemyai-rules-test PRIVATE shim)
set_target_properties(party-enemyai-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Chalice Dungeon progress brought home (party_chalice_merge.h). ninja -C out/gpu party-chalice-merge-test
add_executable(party-chalice-merge-test EXCLUDE_FROM_ALL ../tests/test_party_chalice_merge.cpp)
target_compile_options(party-chalice-merge-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-chalice-merge-test PRIVATE shim)
set_target_properties(party-chalice-merge-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The Chalice glyph pick list (party_chalice_glyphs.h). ninja -C out/gpu party-chalice-glyphs-test
add_executable(party-chalice-glyphs-test EXCLUDE_FROM_ALL ../tests/test_party_chalice_glyphs.cpp shim/net/json.cpp)
target_compile_options(party-chalice-glyphs-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-chalice-glyphs-test PRIVATE shim)
set_target_properties(party-chalice-glyphs-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Community Chalice glyph list: cache parser, record to FormData (party_chalice_glyphdb.h). ninja -C out/gpu party-chalice-glyphdb-test
add_executable(party-chalice-glyphdb-test EXCLUDE_FROM_ALL ../tests/test_party_chalice_glyphdb.cpp shim/net/json.cpp)
target_compile_options(party-chalice-glyphdb-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-chalice-glyphdb-test PRIVATE shim)
set_target_properties(party-chalice-glyphdb-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Split travel notice text + rate limit (party_split_notice.h). ninja -C out/gpu party-split-notice-test
add_executable(party-split-notice-test EXCLUDE_FROM_ALL ../tests/test_party_split_notice.cpp)
target_compile_options(party-split-notice-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-split-notice-test PRIVATE shim)
set_target_properties(party-split-notice-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Offensive-name filter (party/name_filter.cpp), shared vectors with scripts/namefilter.py.
# ninja -C out/gpu name-filter-test && out/gpu/name-filter-test tests/name_filter_vectors.txt
add_executable(name-filter-test EXCLUDE_FROM_ALL ../tests/test_name_filter.cpp shim/party/name_filter.cpp)
target_compile_options(name-filter-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(name-filter-test PRIVATE shim)
set_target_properties(name-filter-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Lifts in a party: the table and the decisions (party_lift_rules.h). ninja -C out/gpu party-lift-rules-test
add_executable(party-lift-rules-test EXCLUDE_FROM_ALL ../tests/test_party_lift_rules.cpp)
target_compile_options(party-lift-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-lift-rules-test PRIVATE shim)
set_target_properties(party-lift-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# A player's own world is built with chr type 0 (party_ownworld_rules.h). ninja -C out/gpu party-ownworld-rules-test
add_executable(party-ownworld-rules-test EXCLUDE_FROM_ALL ../tests/test_party_ownworld_rules.cpp)
target_compile_options(party-ownworld-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-ownworld-rules-test PRIVATE shim)
set_target_properties(party-ownworld-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# A guest the party keeps where it stands (party_stay_rules.h). ninja -C out/gpu party-stay-rules-test
add_executable(party-stay-rules-test EXCLUDE_FROM_ALL ../tests/test_party_stay_rules.cpp)
target_compile_options(party-stay-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-stay-rules-test PRIVATE shim)
set_target_properties(party-stay-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# A party member's own values (party_guestvals_rules.h). ninja -C out/gpu party-guestvals-test
add_executable(party-guestvals-test EXCLUDE_FROM_ALL ../tests/test_party_guestvals.cpp)
target_compile_options(party-guestvals-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-guestvals-test PRIVATE shim)
set_target_properties(party-guestvals-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Companions without the phantom glow (party_glow_rules.h). ninja -C out/gpu party-glow-test
add_executable(party-glow-test EXCLUDE_FROM_ALL ../tests/test_party_glow.cpp)
target_compile_options(party-glow-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-glow-test PRIVATE shim)
set_target_properties(party-glow-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Splitscreen mode: messages filter, compass-only HUD (party_splitscreen_rules.h). ninja -C out/gpu party-splitscreen-test
add_executable(party-splitscreen-test EXCLUDE_FROM_ALL ../tests/test_party_splitscreen.cpp)
target_compile_options(party-splitscreen-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-splitscreen-test PRIVATE shim)
set_target_properties(party-splitscreen-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Invasions into open public games (party_invade_rules.h). ninja -C out/gpu party-invade-test
add_executable(party-invade-test EXCLUDE_FROM_ALL ../tests/test_party_invade.cpp)
target_compile_options(party-invade-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-invade-test PRIVATE shim)
set_target_properties(party-invade-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# "Stay in my world" (party_stayhome_rules.h). ninja -C out/gpu party-stayhome-test
add_executable(party-stayhome-test EXCLUDE_FROM_ALL ../tests/test_party_stayhome.cpp)
target_compile_options(party-stayhome-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-stayhome-test PRIVATE shim)
set_target_properties(party-stayhome-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# Boss fight effects the whole party carries (party_fightfx_rules.h). ninja -C out/gpu party-fightfx-test
add_executable(party-fightfx-test EXCLUDE_FROM_ALL ../tests/test_party_fightfx.cpp)
target_compile_options(party-fightfx-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-fightfx-test PRIVATE shim)
set_target_properties(party-fightfx-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Level sync and phantom health (party_levelsync_rules.h). ninja -C out/gpu party-levelsync-test
add_executable(party-levelsync-test EXCLUDE_FROM_ALL ../tests/test_party_levelsync.cpp)
target_compile_options(party-levelsync-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-levelsync-test PRIVATE shim)
set_target_properties(party-levelsync-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Direct lamp travel (lamp_travel_rules.h). ninja -C out/gpu lamp-travel-test
add_executable(lamp-travel-test EXCLUDE_FROM_ALL ../tests/test_lamp_travel.cpp)
target_compile_options(lamp-travel-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(lamp-travel-test PRIVATE shim)
set_target_properties(lamp-travel-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# In-game map core (shim/map/map_core.h; Hunter's Atlas). ninja -C out/gpu map-core-test
add_executable(map-core-test EXCLUDE_FROM_ALL ../tests/test_map_core.cpp)
target_compile_options(map-core-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(map-core-test PRIVATE shim)
set_target_properties(map-core-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The world warper's rules (world_warper_rules.h). ninja -C out/gpu world-warper-test
add_executable(world-warper-test EXCLUDE_FROM_ALL ../tests/test_world_warper.cpp)
target_compile_options(world-warper-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(world-warper-test PRIVATE shim)
set_target_properties(world-warper-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# H4 enemy census (party_enemy_census.h). ninja -C out/gpu party-enemy-census-test
add_executable(party-enemy-census-test EXCLUDE_FROM_ALL ../tests/test_party_enemy_census.cpp)
target_compile_options(party-enemy-census-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-enemy-census-test PRIVATE shim)
set_target_properties(party-enemy-census-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Stall probe (shim/bbport_stall_probe_rules.h). ninja -C out/gpu stall-probe-test
add_executable(stall-probe-test EXCLUDE_FROM_ALL ../tests/test_stall_probe.cpp)
target_compile_options(stall-probe-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(stall-probe-test PRIVATE shim)
set_target_properties(stall-probe-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Fast inflate (shim/bbport_fast_inflate.h): the engine's z_stream contract on zlib-ng against zlib. ninja -C out/gpu fast-inflate-test
add_executable(fast-inflate-test EXCLUDE_FROM_ALL ../tests/test_fast_inflate.cpp)
target_compile_options(fast-inflate-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(fast-inflate-test PRIVATE shim)
target_link_libraries(fast-inflate-test PRIVATE zlibng::zlibng z)
set_target_properties(fast-inflate-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Zstd behind the engine's inflate (shim/bbport_zstd_inflate.h): zstd frames through the engine's z_stream contract. ninja -C out/gpu zstd-inflate-test
add_executable(zstd-inflate-test EXCLUDE_FROM_ALL ../tests/test_zstd_inflate.cpp)
target_compile_options(zstd-inflate-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(zstd-inflate-test PRIVATE shim)
target_link_libraries(zstd-inflate-test PRIVATE zlibng::zlibng zstd::zstd z)
set_target_properties(zstd-inflate-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Fast loading (shim/bbport_fast_loading.h): the pure rules. ninja -C out/gpu fast-loading-test
add_executable(fast-loading-test EXCLUDE_FROM_ALL ../tests/test_fast_loading.cpp)
target_compile_options(fast-loading-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(fast-loading-test PRIVATE shim)
set_target_properties(fast-loading-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Shader cache header (vk_cache_header.h): versions, translator id, GPU profile. ninja -C out/gpu shader-cache-header-test
add_executable(shader-cache-header-test EXCLUDE_FROM_ALL ../tests/test_shader_cache_header.cpp)
target_compile_options(shader-cache-header-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(shader-cache-header-test PRIVATE shadps4)
set_target_properties(shader-cache-header-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Boot watchdog (shim/bbport_boot_watch.h, BB_BOOT_WATCHDOG): the rules. ninja -C out/gpu boot-watch-test
add_executable(boot-watch-test EXCLUDE_FROM_ALL ../tests/test_boot_watch.cpp)
target_compile_options(boot-watch-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(boot-watch-test PRIVATE shim)
set_target_properties(boot-watch-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Frame rate by hooks (shim/bbport_frame_rate_logic.h): the pure rules. ninja -C out/gpu frame-rate-test
add_executable(frame-rate-test EXCLUDE_FROM_ALL ../tests/test_frame_rate.cpp)
target_compile_options(frame-rate-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(frame-rate-test PRIVATE shim)
set_target_properties(frame-rate-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Play time above 30 FPS (shim/bbport_play_time_rules.h): the carried parts of a millisecond. ninja -C out/gpu play-time-test
add_executable(play-time-test EXCLUDE_FROM_ALL ../tests/test_play_time.cpp)
target_compile_options(play-time-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(play-time-test PRIVATE shim)
set_target_properties(play-time-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Failed GPU queue submits (shim/bbport_submit_result.h). ninja -C out/gpu submit-result-test
add_executable(submit-result-test EXCLUDE_FROM_ALL ../tests/test_submit_result.cpp)
target_compile_options(submit-result-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(submit-result-test PRIVATE shim)
set_target_properties(submit-result-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# NpSignaling alive check (shim/net/np_sig_alive.h): dead connections are not announced up. ninja -C out/gpu np-sig-alive-test
add_executable(np-sig-alive-test EXCLUDE_FROM_ALL ../tests/test_np_sig_alive.cpp)
target_compile_options(np-sig-alive-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(np-sig-alive-test PRIVATE shim)
set_target_properties(np-sig-alive-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# C6 crash rejoin: the crashed member's connections (party_nr_drop.h). ninja -C out/gpu party-nr-drop-test
add_executable(party-nr-drop-test EXCLUDE_FROM_ALL ../tests/test_party_nr_drop.cpp)
target_compile_options(party-nr-drop-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-nr-drop-test PRIVATE shim)
set_target_properties(party-nr-drop-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)


# Party progress sync (shim/party/party_progress, C2): keys, categories, policy, diff, JSON, BBPF
# against a fake flag store (the game glue is compiled out). ninja -C out/gpu party-progress-test
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../tests/test_party_progress.cpp")  # not committed yet
add_executable(party-progress-test EXCLUDE_FROM_ALL ../tests/test_party_progress.cpp
    shim/party/party_progress.cpp shim/net/json.cpp)
target_compile_definitions(party-progress-test PRIVATE BB_PARTY_PROGRESS_NO_GAME
    BB_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/..")
target_compile_options(party-progress-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-progress-test PRIVATE shim)
set_target_properties(party-progress-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
endif()
# Party desync detector (shim/party/party_desync.cpp, F5): digests, the guest's flag model, the
# checker, resync round trips. cmake --build out/gpu --target party-desync-test
add_executable(party-desync-test EXCLUDE_FROM_ALL ../tests/test_party_desync.cpp shim/party/party_desync.cpp
    shim/party/party_progress.cpp shim/net/json.cpp)
target_compile_definitions(party-desync-test PRIVATE BB_PARTY_PROGRESS_NO_GAME)
target_compile_options(party-desync-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-desync-test PRIVATE shim)
set_target_properties(party-desync-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party host harness (tests/party_host_harness.cpp): PartyLink host + PartyHostService + FromApi +
# the party UDP port in one process with no game, for tools/party/simguest.py.
# ninja -C out/gpu party-host-harness
add_executable(party-host-harness EXCLUDE_FROM_ALL ../tests/party_host_harness.cpp ${PARTY_NET_SOURCES}
    ${PARTY_LINK_SOURCES} third_party/monocypher/monocypher.c)
target_compile_options(party-host-harness PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-host-harness PRIVATE shim shim/net ..)
set_target_properties(party-host-harness PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-host-harness PRIVATE ws2_32 iphlpapi synchronization ole32 oleaut32)
endif()
# Connection warnings (shim/party/party_connwarn.cpp): firewall rule classification, thresholds, seam.
add_executable(party-connwarn-test EXCLUDE_FROM_ALL ../tests/test_party_connwarn.cpp shim/party/party_connwarn.cpp
    shim/party/party_status.cpp)
target_compile_options(party-connwarn-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-connwarn-test PRIVATE shim)
set_target_properties(party-connwarn-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party status board (shim/party/party_status.cpp; in bbgpu through SHIM_SOURCES): the overlay's
# Party tab <-> director snapshot and command queue. ninja -C out/gpu party-status-test
add_executable(party-status-test EXCLUDE_FROM_ALL ../tests/test_party_status.cpp shim/party/party_status.cpp)
target_compile_options(party-status-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-status-test PRIVATE shim)
set_target_properties(party-status-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party transport soak (tests/party_soak.cpp): a host and three guests in one process over
# loopback under the network simulator's profiles and burst outages; a verdict per scenario.
# cmake --build out/gpu --target party-soak && out/gpu/party-soak.exe [scenario...]
add_executable(party-soak EXCLUDE_FROM_ALL ../tests/party_soak.cpp ${PARTY_NET_SOURCES} ${PARTY_LINK_SOURCES}
    third_party/monocypher/monocypher.c)
target_compile_options(party-soak PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-soak PRIVATE shim/net shim ..)
set_target_properties(party-soak PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-soak PRIVATE ws2_32 iphlpapi synchronization ole32 oleaut32 winmm)
endif()
# Party security fuzzing (tests/party_fuzz.cpp): every parser of peer bytes (JSON, PartyLink
# frames over loopback both ways, STUN / relay / vport framing, party codes, the host service and
# FromApi, the guest's event decoders and sanitizers) under random and structure-aware inputs,
# plus the security regressions. party-fuzz: 60 s by default ([--seconds S] [target...]);
# party-security-test: the regressions and a 20 s run; party-fuzz-ubsan: party-fuzz with UBSan in
# trap mode and libstdc++ assertions (MinGW GCC has no ASan).
set(PARTY_FUZZ_SOURCES ../tests/party_fuzz.cpp ${PARTY_NET_SOURCES} ${PARTY_LINK_SOURCES}
    third_party/monocypher/monocypher.c shim/party/party_travel.cpp shim/party/party_story.cpp
    shim/party/party_items.cpp shim/party/party_phantom.cpp shim/party/party_progress.cpp
    shim/party/party_guestsvc.cpp shim/party/party_worldact.cpp shim/party/party_balance_rules.cpp
    shim/party/party_chalice.cpp shim/party/party_droproll.cpp shim/party/party_dsummon.cpp
    shim/party/party_desync.cpp shim/party/party_npctalk.cpp shim/party/party_ping.cpp
    shim/party/party_gestures.cpp shim/party/party_rdv.cpp)
# The repo root, for "src/..." includes. clang's libc++ includes <version>, which on a
# case-insensitive file system -I.. resolves to the repo's VERSION file: quote includes only.
function(bb_fuzz_repo_root target)
    if (CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        target_compile_options(${target} PRIVATE "SHELL:-iquote ${CMAKE_CURRENT_SOURCE_DIR}/..")
    else()
        target_include_directories(${target} PRIVATE ..)
    endif()
endfunction()
foreach(fuzz_target party-fuzz party-security-test party-fuzz-ubsan)
    add_executable(${fuzz_target} EXCLUDE_FROM_ALL ${PARTY_FUZZ_SOURCES})
    target_compile_definitions(${fuzz_target} PRIVATE BB_PARTY_TRAVEL_NO_GAME BB_PARTY_STORY_NO_GAME
        BB_PARTY_ITEMS_NO_GAME BB_PARTY_PHANTOM_NO_GAME BB_PARTY_PROGRESS_NO_GAME BB_PARTY_GUESTSVC_NO_GAME
        BB_PARTY_WORLDACT_NO_GAME BB_PARTY_CHALICE_NO_GAME BB_PARTY_DROPROLL_NO_GAME BB_PARTY_NPCTALK_NO_GAME
        BB_PARTY_GESTURES_NO_GAME)
    target_compile_options(${fuzz_target} PRIVATE -UNDEBUG -Wall -Wextra)
    target_include_directories(${fuzz_target} PRIVATE shim shim/net)
    bb_fuzz_repo_root(${fuzz_target})
    target_compile_definitions(${fuzz_target} PRIVATE
        PARTY_FUZZ_REGRESSIONS="${CMAKE_CURRENT_SOURCE_DIR}/../tests/fuzz/regressions")
    set_target_properties(${fuzz_target} PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
    if (MINGW AND CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        # The harness replaces operator new / delete to cap allocations. With libc++ as a DLL the
        # DLL keeps its own, and memory crosses between the two: heap corruption at start.
        target_link_options(${fuzz_target} PRIVATE -static)
    endif()
    if (WIN32)
        target_link_libraries(${fuzz_target} PRIVATE ws2_32 iphlpapi synchronization ole32 oleaut32)
    endif()
endforeach()
target_compile_definitions(party-security-test PRIVATE PARTY_FUZZ_QUICK)
# The fuzzer counts allocations with its own operator new / delete. A Windows DLL does not pick that up, so with the
# shared libstdc++ a block made on one side and freed on the other corrupts the heap: link it into these executables.
if(MINGW AND CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    foreach(fuzz_target party-fuzz party-security-test party-fuzz-ubsan)
        target_link_options(${fuzz_target} PRIVATE -static-libstdc++ -static-libgcc)
    endforeach()
endif()
target_compile_options(party-fuzz-ubsan PRIVATE -fsanitize=undefined -fsanitize-undefined-trap-on-error
    -fno-sanitize-recover=all -D_GLIBCXX_ASSERTIONS -O1)
target_link_options(party-fuzz-ubsan PRIVATE -fsanitize=undefined -fsanitize-undefined-trap-on-error)
# libc++ (CLANG64) ignores _GLIBCXX_ASSERTIONS; this is its bounds checking.
target_compile_definitions(party-fuzz-ubsan PRIVATE _LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_DEBUG)

# Coverage-guided fuzzing with AddressSanitizer + UBSan, one binary per target (clang only):
#   cmake -DBB_PARTY_LIBFUZZER=ON ... && ninja party-lf
option(BB_PARTY_LIBFUZZER "libFuzzer + ASan + UBSan party fuzzers (clang)" OFF)
if (BB_PARTY_LIBFUZZER)
    if (NOT CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        message(FATAL_ERROR "BB_PARTY_LIBFUZZER needs clang")
    endif()
    set(lf_flags -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer -g -O1)
    if (MINGW)
        # clang refuses -fsanitize=fuzzer for windows-gnu, but its runtime library ships: ask for
        # the coverage instrumentation by hand and link the library.
        set(lf_cover -fsanitize-coverage=inline-8bit-counters,pc-table,trace-cmp,indirect-calls)
        execute_process(COMMAND ${CMAKE_CXX_COMPILER} -print-resource-dir
            OUTPUT_VARIABLE lf_resource OUTPUT_STRIP_TRAILING_WHITESPACE)
        file(TO_CMAKE_PATH "${lf_resource}" lf_resource)
        set(lf_runtime "${lf_resource}/lib/windows/libclang_rt.fuzzer-x86_64.a")
        if (NOT EXISTS "${lf_runtime}")
            message(FATAL_ERROR "libFuzzer runtime not found: ${lf_runtime}")
        endif()
    else()
        set(lf_cover -fsanitize=fuzzer-no-link)
        set(lf_runtime -fsanitize=fuzzer)
    endif()
    add_library(party-lf-core OBJECT EXCLUDE_FROM_ALL ${PARTY_FUZZ_SOURCES})
    target_compile_definitions(party-lf-core PRIVATE BB_PARTY_LIBFUZZER
        $<TARGET_PROPERTY:party-fuzz,COMPILE_DEFINITIONS>
        _GLIBCXX_ASSERTIONS _LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_DEBUG)
    target_compile_options(party-lf-core PRIVATE -UNDEBUG -Wall -Wextra ${lf_flags} ${lf_cover})
    target_include_directories(party-lf-core PRIVATE shim shim/net)
    bb_fuzz_repo_root(party-lf-core)
    set_target_properties(party-lf-core PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
    add_custom_target(party-lf)
    # linkhost and linkguest (real sockets and threads) stay in party-fuzz.
    foreach(t json code lan addr rules rdv stun udp travel story items phantom lamp peerev balance progress hostsvc b2ops)
        file(CONFIGURE OUTPUT party-lf/${t}.cpp CONTENT "extern \"C\" const char* const party_lf_target = \"${t}\";\n")
        add_executable(party-lf-${t} EXCLUDE_FROM_ALL ${CMAKE_CURRENT_BINARY_DIR}/party-lf/${t}.cpp
            $<TARGET_OBJECTS:party-lf-core>)
        target_link_options(party-lf-${t} PRIVATE -fsanitize=address,undefined)
        target_link_libraries(party-lf-${t} PRIVATE ${lf_runtime})
        if (WIN32)
            target_link_libraries(party-lf-${t} PRIVATE ws2_32 iphlpapi synchronization ole32 oleaut32)
        endif()
        set_target_properties(party-lf-${t} PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
        add_dependencies(party-lf party-lf-${t})
    endforeach()
endif()
# Party balance rules (shim/party/party_balance_rules.cpp; in bbgpu through SHIM_SOURCES): scaling
# rows, rot, the "balance" event JSON. cmake --build out/gpu --target party-balance-test
add_executable(party-balance-test EXCLUDE_FROM_ALL ../tests/test_party_balance.cpp shim/party/party_balance_rules.cpp
    shim/net/json.cpp)
target_compile_options(party-balance-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-balance-test PRIVATE shim)
set_target_properties(party-balance-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# C4 rot cleanses (0.7.2, shim/party/party_rot_rules.h, header only) with the rules / party_rot.txt
# fields of party_balance_rules. cmake --build out/gpu --target party-rot-test
add_executable(party-rot-test EXCLUDE_FROM_ALL ../tests/test_party_rot.cpp shim/party/party_balance_rules.cpp
    shim/net/json.cpp)
target_compile_options(party-rot-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-rot-test PRIVATE shim)
set_target_properties(party-rot-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Friendly fire / PvP (I1, shim/party/party_pvp_rules.h; the game side party_pvp.cpp is in bbgpu
# through SHIM_SOURCES): session gate, the guest's rule, team pairs, test steps.
# cmake --build out/gpu --target party-pvp-test
add_executable(party-pvp-test EXCLUDE_FROM_ALL ../tests/test_party_pvp.cpp shim/party/party_balance_rules.cpp
    shim/net/json.cpp)
target_compile_options(party-pvp-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-pvp-test PRIVATE shim)
set_target_properties(party-pvp-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party HUD board (shim/party/party_hud.cpp; in bbgpu through SHIM_SOURCES): same-world rules,
# composition from roster / VITALS / local reads, geometry. cmake --build out/gpu --target party-hud-test
add_executable(party-hud-test EXCLUDE_FROM_ALL ../tests/test_party_hud.cpp shim/party/party_hud.cpp
    ${PARTY_LINK_SOURCES} shim/net/net_stun.cpp shim/net/netsim.cpp third_party/monocypher/monocypher.c)
target_compile_options(party-hud-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-hud-test PRIVATE shim)
set_target_properties(party-hud-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-hud-test PRIVATE ws2_32 iphlpapi ole32 oleaut32)
endif()
# Opt-in Nightwatch direct path rules (shim/net/party_nw_direct_rules.h, header only): margin, loss, sticky fallback.
# cmake --build out/gpu --target nw-direct-test
add_executable(nw-direct-test EXCLUDE_FROM_ALL ../tests/test_nw_direct.cpp)
target_compile_options(nw-direct-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(nw-direct-test PRIVATE shim)
set_target_properties(nw-direct-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# Rules of the deadinside28 0fc2921c ports (shim/bbport_gpu_logic.h, header only).
# cmake --build out/gpu --target gpu-logic-test
add_executable(gpu-logic-test EXCLUDE_FROM_ALL ../tests/test_gpu_logic.cpp)
target_compile_options(gpu-logic-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(gpu-logic-test PRIVATE shim)
set_target_properties(gpu-logic-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# Auto-hide HUD rules (shim/party/auto_hud_rules.h, header only): triggers, holds, fades.
# cmake --build out/gpu --target auto-hud-test
add_executable(auto-hud-test EXCLUDE_FROM_ALL ../tests/test_auto_hud.cpp)
target_compile_options(auto-hud-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(auto-hud-test PRIVATE shim)
set_target_properties(auto-hud-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)

# Absolution rules (shim/party/absolution_rules.h, header only): the record, the forgiving, the Dream trigger.
# cmake --build out/gpu --target absolution-test
add_executable(absolution-test EXCLUDE_FROM_ALL ../tests/test_absolution.cpp)
target_compile_options(absolution-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(absolution-test PRIVATE shim)
set_target_properties(absolution-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# 0.8.1 seamless join rules (shim/party/seam_rules.h, header only): the settled drop, the parallel follow's refusals.
# ninja -C out/gpu seam-rules-test
add_executable(seam-rules-test EXCLUDE_FROM_ALL ../tests/test_seam_rules.cpp)
target_compile_options(seam-rules-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(seam-rules-test PRIVATE shim)
set_target_properties(seam-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# H5 look sync rules (shim/party/look_sync_rules.h, header only): the appearance block and its change detector.
# cmake --build out/gpu --target look-sync-test
add_executable(look-sync-test EXCLUDE_FROM_ALL ../tests/test_look_sync.cpp)
target_compile_options(look-sync-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(look-sync-test PRIVATE shim)
set_target_properties(look-sync-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# The party tables derived from the game files in C++ (shim/gamedata/, in bbgpu through SHIM_SOURCES): the CLI
# compares with scripts/partydata/oracle.py; the test builds synthetic DCX / BND4 / PARAM / EMEVD / MSB data.
# cmake --build out/gpu --target party-tables-cli gamedata-test
file(GLOB GAMEDATA_SOURCES CONFIGURE_DEPENDS shim/gamedata/*.cpp)
add_executable(party-tables-cli EXCLUDE_FROM_ALL ../tests/party_tables_cli.cpp ${GAMEDATA_SOURCES})
target_compile_options(party-tables-cli PRIVATE -Wall -Wextra -Werror)
target_include_directories(party-tables-cli PRIVATE shim shim/party)
target_link_libraries(party-tables-cli PRIVATE miniz::miniz)
add_executable(gamedata-test EXCLUDE_FROM_ALL ../tests/test_gamedata.cpp ${GAMEDATA_SOURCES})
target_compile_options(gamedata-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(gamedata-test PRIVATE shim shim/party)
target_link_libraries(gamedata-test PRIVATE miniz::miniz)
# The party tables' cache parser (shim/party/party_gamedata.h, header only). ninja -C out/gpu party-gamedata-test
add_executable(party-gamedata-test EXCLUDE_FROM_ALL ../tests/test_party_gamedata.cpp)
target_compile_options(party-gamedata-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-gamedata-test PRIVATE shim)

# NPC presence mirror (shim/party/party_npc_mirror.h, header only): the guest's plan, the event
# body. cmake --build out/gpu --target party-npc-mirror-test
add_executable(party-npc-mirror-test EXCLUDE_FROM_ALL ../tests/test_party_npc_mirror.cpp)
target_compile_options(party-npc-mirror-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-npc-mirror-test PRIVATE shim)
# NPC hunter fights with the whole party (shim/party/party_npcfight_rules.h, header only, D11):
# the guest copies of the host-only transitions, assassins, slots. --target party-npcfight-test
add_executable(party-npcfight-test EXCLUDE_FROM_ALL ../tests/test_party_npcfight.cpp)
target_compile_options(party-npcfight-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-npcfight-test PRIVATE shim)
# 0.7.3 "Anyone can be abducted" (shim/party/party_kidnap_rules.h, header only): a guest's Snatcher
# grab takes the party to the Gaol. --target party-kidnap-test
add_executable(party-kidnap-test EXCLUDE_FROM_ALL ../tests/test_party_kidnap.cpp)
target_compile_options(party-kidnap-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-kidnap-test PRIVATE shim)
# 0.7.5 guests' blows in the host's damage records (shim/party/party_npchit_rules.h, header only).
# --target party-npchit-test
add_executable(party-npchit-test EXCLUDE_FROM_ALL ../tests/test_party_npchit.cpp)
target_compile_options(party-npchit-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-npchit-test PRIVATE shim)
# Party status bridge (shim/party/party_status_bridge.cpp; in bbgpu through SHIM_SOURCES): link /
# game facts -> the Party tab's state, roster, events, commands. ninja -C out/gpu party-status-bridge-test
add_executable(party-status-bridge-test EXCLUDE_FROM_ALL ../tests/test_party_status_bridge.cpp
    shim/party/party_status_bridge.cpp shim/party/party_status.cpp shim/party/party_async_io.cpp
    ${PARTY_LINK_SOURCES} shim/net/net_stun.cpp shim/net/netsim.cpp third_party/monocypher/monocypher.c)
target_compile_definitions(party-status-bridge-test PRIVATE BB_PARTY_BRIDGE_NO_GAME)
target_compile_options(party-status-bridge-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-status-bridge-test PRIVATE shim)
set_target_properties(party-status-bridge-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if (WIN32)
    target_link_libraries(party-status-bridge-test PRIVATE ws2_32 iphlpapi ole32 oleaut32)
endif()
# Party travel (B1, shim/party/party_travel.cpp; in bbgpu through SHIM_SOURCES): its pure logic
# only (BB_PARTY_TRAVEL_NO_GAME). ninja -C out/gpu party-travel-test
add_executable(party-travel-test EXCLUDE_FROM_ALL ../tests/test_party_travel.cpp shim/party/party_travel.cpp
    shim/party/party_chalice.cpp shim/net/json.cpp)
target_compile_definitions(party-travel-test PRIVATE BB_PARTY_TRAVEL_NO_GAME BB_PARTY_CHALICE_NO_GAME)
target_compile_options(party-travel-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-travel-test PRIVATE shim)
set_target_properties(party-travel-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party story (C4, shim/party/party_story.cpp): its pure logic only (BB_PARTY_STORY_NO_GAME).
# ninja -C out/gpu party-story-test
add_executable(party-story-test EXCLUDE_FROM_ALL ../tests/test_party_story.cpp shim/party/party_story.cpp
    shim/net/json.cpp)
target_compile_definitions(party-story-test PRIVATE BB_PARTY_STORY_NO_GAME)
target_compile_options(party-story-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-story-test PRIVATE shim)
set_target_properties(party-story-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party gestures (shim/party/party_gestures.cpp; in bbgpu through SHIM_SOURCES): ids, JSON, the
# owed store and the decision (BB_PARTY_GESTURES_NO_GAME). ninja -C out/gpu party-gestures-test
add_executable(party-gestures-test EXCLUDE_FROM_ALL ../tests/test_party_gestures.cpp shim/party/party_gestures.cpp
    shim/net/json.cpp)
target_compile_definitions(party-gestures-test PRIVATE BB_PARTY_GESTURES_NO_GAME)
target_compile_options(party-gestures-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-gestures-test PRIVATE shim)
set_target_properties(party-gestures-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party items (C3, shim/party/party_items.cpp; in bbgpu through SHIM_SOURCES): tables, JSON,
# queues and the apply gate (BB_PARTY_ITEMS_NO_GAME). ninja -C out/gpu party-items-test
add_executable(party-items-test EXCLUDE_FROM_ALL ../tests/test_party_items.cpp shim/party/party_items.cpp
    shim/net/json.cpp)
target_compile_definitions(party-items-test PRIVATE BB_PARTY_ITEMS_NO_GAME)
target_compile_options(party-items-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-items-test PRIVATE shim)
set_target_properties(party-items-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party phantoms (shim/party/party_phantom.cpp; in bbgpu through SHIM_SOURCES): its pure logic
# and party_travel's guest redirect choice. ninja -C out/gpu party-phantom-test
add_executable(party-phantom-test EXCLUDE_FROM_ALL ../tests/test_party_phantom.cpp shim/party/party_phantom.cpp
    shim/party/party_travel.cpp shim/net/json.cpp)
target_compile_definitions(party-phantom-test PRIVATE BB_PARTY_PHANTOM_NO_GAME BB_PARTY_TRAVEL_NO_GAME)
target_compile_options(party-phantom-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-phantom-test PRIVATE shim)
set_target_properties(party-phantom-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party guest services (shim/party/party_guestsvc.cpp; in bbgpu through SHIM_SOURCES): the gate and
# record logic (BB_PARTY_GUESTSVC_NO_GAME). ninja -C out/gpu party-guestsvc-test
add_executable(party-guestsvc-test EXCLUDE_FROM_ALL ../tests/test_party_guestsvc.cpp shim/party/party_guestsvc.cpp
    shim/party/party_phantom.cpp shim/party/party_travel.cpp shim/net/json.cpp)
target_compile_definitions(party-guestsvc-test PRIVATE BB_PARTY_GUESTSVC_NO_GAME BB_PARTY_PHANTOM_NO_GAME
    BB_PARTY_TRAVEL_NO_GAME)
target_compile_options(party-guestsvc-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-guestsvc-test PRIVATE shim)
set_target_properties(party-guestsvc-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Guest world actions (shim/party/party_worldact.cpp; in bbgpu through SHIM_SOURCES): whitelist,
# request JSON, rate limit, NPC talk allowance (BB_PARTY_WORLDACT_NO_GAME).
# cmake --build out/gpu --target party-worldact-test
add_executable(party-worldact-test EXCLUDE_FROM_ALL ../tests/test_party_worldact.cpp shim/party/party_worldact.cpp
    shim/party/party_progress.cpp shim/net/json.cpp)
target_compile_definitions(party-worldact-test PRIVATE BB_PARTY_WORLDACT_NO_GAME BB_PARTY_PROGRESS_NO_GAME
    BB_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/..")
target_compile_options(party-worldact-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-worldact-test PRIVATE shim)
set_target_properties(party-worldact-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Boss fights after a party load (party_bossfog_rules.h), over every boss fog (party_worldact.cpp).
# cmake --build out/gpu --target party-bossfog-rules-test
add_executable(party-bossfog-rules-test EXCLUDE_FROM_ALL ../tests/test_party_bossfog_rules.cpp
    shim/party/party_worldact.cpp shim/party/party_progress.cpp shim/net/json.cpp)
target_compile_definitions(party-bossfog-rules-test PRIVATE BB_PARTY_WORLDACT_NO_GAME BB_PARTY_PROGRESS_NO_GAME
    BB_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/..")
target_compile_options(party-bossfog-rules-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-bossfog-rules-test PRIVATE shim)
set_target_properties(party-bossfog-rules-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Shared NPC dialogue (shim/party/party_npctalk.cpp; in bbgpu through SHIM_SOURCES): event JSON,
# speaker names, range decision, dedupe, talk menu choice tracking (BB_PARTY_NPCTALK_NO_GAME).
# cmake --build out/gpu --target party-npctalk-test
add_executable(party-npctalk-test EXCLUDE_FROM_ALL ../tests/test_party_npctalk.cpp shim/party/party_npctalk.cpp
    shim/net/json.cpp)
target_compile_definitions(party-npctalk-test PRIVATE BB_PARTY_NPCTALK_NO_GAME)
target_compile_options(party-npctalk-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-npctalk-test PRIVATE shim)
set_target_properties(party-npctalk-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Pings (I2, shim/party/party_ping.cpp; in bbgpu through SHIM_SOURCES): EVENT map_ping JSON, the
# relay rate, the marker board, the aim pick and the screen-edge clamp. cmake --build out/gpu --target party-ping-test
add_executable(party-ping-test EXCLUDE_FROM_ALL ../tests/test_party_ping.cpp shim/party/party_ping.cpp
    shim/net/json.cpp)
target_compile_options(party-ping-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-ping-test PRIVATE shim)
set_target_properties(party-ping-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Party text chat (0.7.8, shim/party/party_chat.cpp; in bbgpu through SHIM_SOURCES): sanitising, EVENT party_chat JSON, the
# rate limits, the word masking with the name filter, the line log. cmake --build out/gpu --target party-chat-test
add_executable(party-chat-test EXCLUDE_FROM_ALL ../tests/test_party_chat.cpp shim/party/party_chat.cpp
    shim/party/name_filter.cpp shim/net/json.cpp)
target_compile_options(party-chat-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-chat-test PRIVATE shim)
set_target_properties(party-chat-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Shared enemy drop roll (shim/party/party_droproll.cpp; in bbgpu through SHIM_SOURCES): seed,
# MT19937 seeding, EVENT drop_seed (BB_PARTY_DROPROLL_NO_GAME). cmake --build out/gpu --target party-droproll-test
add_executable(party-droproll-test EXCLUDE_FROM_ALL ../tests/test_party_droproll.cpp shim/party/party_droproll.cpp
    shim/net/json.cpp)
target_compile_definitions(party-droproll-test PRIVATE BB_PARTY_DROPROLL_NO_GAME)
target_compile_options(party-droproll-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-droproll-test PRIVATE shim)
set_target_properties(party-droproll-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Four-player rules (shim/party/party_fourp.cpp; in bbgpu through SHIM_SOURCES): the pure parts
# (BB_PARTY_FOURP_NO_GAME). ninja -C out/gpu party-fourp-test
add_executable(party-fourp-test EXCLUDE_FROM_ALL ../tests/test_party_fourp.cpp shim/party/party_fourp.cpp)
target_compile_definitions(party-fourp-test PRIVATE BB_PARTY_FOURP_NO_GAME)
target_compile_options(party-fourp-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(party-fourp-test PRIVATE shim)
set_target_properties(party-fourp-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Save commit (src/runtime_savecommit.c; in bbport through RUNTIME_SOURCES): background commit of a
# closed save file, ordering and kills. ninja -C out/gpu savecommit-test
set(SAVECOMMIT_TEST_SOURCES ../tests/test_savecommit.c ../src/runtime_savecommit.c)
if(WIN32)
    list(APPEND SAVECOMMIT_TEST_SOURCES ../src/win32_compat.c)
endif()
add_executable(savecommit-test EXCLUDE_FROM_ALL ${SAVECOMMIT_TEST_SOURCES})
target_compile_options(savecommit-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(savecommit-test PRIVATE ../src)
if(WIN32)
    target_link_libraries(savecommit-test PRIVATE ws2_32 bcrypt)
endif()
set_target_properties(savecommit-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Log drain (src/runtime_logdrain.c; in bbport through RUNTIME_SOURCES): the game's log output through a
# background thread. ninja -C out/gpu logdrain-test
add_executable(logdrain-test EXCLUDE_FROM_ALL ../tests/test_logdrain.c ../src/runtime_logdrain.c ../src/runtime_ipmask.c)
target_compile_options(logdrain-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(logdrain-test PRIVATE ../src)
set_target_properties(logdrain-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Exit deadline (src/runtime_exitguard.c; in bbport through RUNTIME_SOURCES): ninja -C out/gpu exitguard-test
add_executable(exitguard-test EXCLUDE_FROM_ALL ../tests/test_exitguard.c ../src/runtime_exitguard.c ../src/runtime_logdrain.c ../src/runtime_ipmask.c)
target_compile_options(exitguard-test PRIVATE -UNDEBUG -Wall -Wextra)
target_include_directories(exitguard-test PRIVATE ../src)
set_target_properties(exitguard-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Log address mask (src/runtime_ipmask.c; in bbport through RUNTIME_SOURCES): ninja -C out/gpu ipmask-test
add_executable(ipmask-test EXCLUDE_FROM_ALL ../tests/test_ipmask.c ../src/runtime_ipmask.c)
target_compile_options(ipmask-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(ipmask-test PRIVATE ../src)
set_target_properties(ipmask-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Save policy (C5, src/runtime_savepolicy.c; in bbport through RUNTIME_SOURCES): party save folder,
# rotating backups, save check, on temporary folders. ninja -C out/gpu save-policy-test
add_executable(save-policy-test EXCLUDE_FROM_ALL ../tests/test_save_policy.c ../src/runtime_savepolicy.c)
target_compile_options(save-policy-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(save-policy-test PRIVATE ../src)
set_target_properties(save-policy-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
# Six-seat patch set (shim/party/party_sixp.h, header-only pure parts): ninja -C out/gpu party-sixp-test
add_executable(party-sixp-test EXCLUDE_FROM_ALL ../tests/test_party_sixp.cpp)
target_compile_options(party-sixp-test PRIVATE -UNDEBUG -Wall -Wextra -Werror)
target_include_directories(party-sixp-test PRIVATE shim)
set_target_properties(party-sixp-test PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
