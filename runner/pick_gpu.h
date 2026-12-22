// The graphics card both programs use: the first separate AMD or Intel card, else the first one built into the
// processor, else Vulkan's first. Vulkan lists cards in the driver's order, which can put the slower built-in one
// first, and whisper.cpp takes the first it is given.
#pragma once
#include "ggml-backend.h"

#include <cstdio>
#include <cstring>

// Its place among ggml's GPUs (whisper.cpp's gpu_device), or -1 without one; the device itself in *dev.
static int pick_gpu(ggml_backend_dev_t * dev = nullptr) {
    int pick = -1, best = 0, n = 0;
    const char * chosen = "none";
    for (size_t i = 0; i < ggml_backend_dev_count(); i++) {
        ggml_backend_dev_t d = ggml_backend_dev_get(i);
        const auto type = ggml_backend_dev_type(d);
        if (type != GGML_BACKEND_DEVICE_TYPE_GPU && type != GGML_BACKEND_DEVICE_TYPE_IGPU) continue;
        const char * name = ggml_backend_dev_description(d);
        const bool ours = strstr(name, "AMD") || strstr(name, "Radeon") || strstr(name, "Intel");
        const int rank = !ours ? 1 : type == GGML_BACKEND_DEVICE_TYPE_IGPU ? 2 : 3;
        if (rank > best) {
            best = rank;
            pick = n;
            chosen = name;
            if (dev) *dev = d;
        }
        n++;
    }
    fprintf(stderr, "GPU: %s\n", chosen);
    return pick;
}
