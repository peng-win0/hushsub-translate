// The card choice (pick_gpu.h) on made-up lists of cards, so it needs no graphics card. Built and run by
// .github/workflows/runner.yml. Exits 1 when a choice is wrong.
#include "pick_gpu.h"

#include <vector>

struct ggml_backend_device { enum ggml_backend_dev_type type; const char * name; };
static std::vector<ggml_backend_device> cards;

size_t ggml_backend_dev_count(void) { return cards.size(); }
ggml_backend_dev_t ggml_backend_dev_get(size_t i) { return &cards[i]; }
enum ggml_backend_dev_type ggml_backend_dev_type(ggml_backend_dev_t d) { return d->type; }
const char * ggml_backend_dev_description(ggml_backend_dev_t d) { return d->name; }

int main() {
    const auto CPU = GGML_BACKEND_DEVICE_TYPE_CPU, GPU = GGML_BACKEND_DEVICE_TYPE_GPU, IGPU = GGML_BACKEND_DEVICE_TYPE_IGPU;
    struct { const char * what; std::vector<ggml_backend_device> list; int want, at; } cases[] = {
        { "built-in only", { { IGPU, "AMD Radeon(TM) 780M" } }, 0, 0 },
        { "built-in listed before a separate Radeon", { { IGPU, "AMD Radeon(TM) Graphics" }, { GPU, "Radeon RX 580 Series" } }, 1, 1 },
        { "separate Radeon listed first", { { GPU, "AMD Radeon RX 7800 XT" }, { IGPU, "AMD Radeon(TM) Graphics" } }, 0, 0 },
        { "built-in Radeon and a separate Arc", { { IGPU, "AMD Radeon(TM) Graphics" }, { GPU, "Intel(R) Arc(TM) B580 Graphics" } }, 1, 1 },
        { "built-in Radeon and an NVIDIA card", { { IGPU, "AMD Radeon(TM) 780M" }, { GPU, "NVIDIA GeForce RTX 4060 Laptop GPU" } }, 0, 0 },
        { "NVIDIA card listed before a built-in Intel", { { GPU, "NVIDIA GeForce GTX 960" }, { IGPU, "Intel(R) UHD Graphics 770" } }, 1, 1 },
        { "NVIDIA card listed before a separate FirePro", { { GPU, "NVIDIA GeForce GTX 960" }, { GPU, "AMD FirePro W7100" } }, 1, 1 },
        { "the processor isn't counted", { { CPU, "AMD Ryzen 7" }, { IGPU, "AMD Radeon(TM) 780M" }, { GPU, "AMD Radeon RX 7600M XT" } }, 1, 2 },
        { "two separate cards: the first", { { GPU, "AMD Radeon RX 7800 XT" }, { GPU, "AMD Radeon RX 580" } }, 0, 0 },
        { "no AMD or Intel card", { { GPU, "NVIDIA GeForce GTX 960" } }, 0, 0 },
        { "no graphics card", { { CPU, "Intel(R) Core(TM) i5" } }, -1, -1 },
    };
    int bad = 0;
    for (auto & c : cases) {
        cards = c.list;
        ggml_backend_dev_t dev = nullptr;
        const int got = pick_gpu(&dev);
        const bool ok = got == c.want && dev == (c.at < 0 ? nullptr : &cards[c.at]) && pick_gpu() == got;
        printf("%s %s: %d\n", ok ? "ok" : "WRONG", c.what, got);
        bad += !ok;
    }
    return bad ? 1 : 0;
}
