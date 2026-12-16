# hushllama.exe: built by .github/workflows/runner.yml, with llama.cpp checked out at its pinned commit into
# runner/llama/llama.cpp. Its own project, as llama.cpp and whisper.cpp each bring their own copy of ggml.
cmake_minimum_required(VERSION 3.15)
project(hushllama C CXX)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
add_subdirectory(llama.cpp)
add_executable(hushllama hushllama.cpp)
target_link_libraries(hushllama PRIVATE llama)
target_compile_features(hushllama PRIVATE cxx_std_17)
