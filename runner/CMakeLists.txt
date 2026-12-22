# hushwhisper.exe: built by .github/workflows/runner.yml, with whisper.cpp checked out at its pinned commit into
# runner/whisper.cpp.
cmake_minimum_required(VERSION 3.15)
project(hushwhisper C CXX)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
add_subdirectory(whisper.cpp)
add_executable(hushwhisper hushwhisper.cpp)
target_link_libraries(hushwhisper PRIVATE whisper)
target_compile_features(hushwhisper PRIVATE cxx_std_17)
# The card choice (pick_gpu.h) on made-up cards. It needs only ggml's header; the workflow builds and runs it.
add_executable(test_pick_gpu EXCLUDE_FROM_ALL test_pick_gpu.cpp)
target_include_directories(test_pick_gpu PRIVATE whisper.cpp/ggml/include)
target_compile_features(test_pick_gpu PRIVATE cxx_std_17)
