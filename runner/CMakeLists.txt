# hushwhisper.exe: built by .github/workflows/runner.yml, with whisper.cpp checked out at its pinned commit into
# runner/whisper.cpp.
cmake_minimum_required(VERSION 3.15)
project(hushwhisper C CXX)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
add_subdirectory(whisper.cpp)
add_executable(hushwhisper hushwhisper.cpp)
target_link_libraries(hushwhisper PRIVATE whisper)
target_compile_features(hushwhisper PRIVATE cxx_std_17)
