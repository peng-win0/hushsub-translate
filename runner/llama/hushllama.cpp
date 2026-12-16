// hushllama: a translation model (LFM2-350M-ENJP-MT, Japanese<->English) on llama.cpp v1.1.1 with Vulkan, for AMD and
// Intel graphics on Windows. The plugin starts it when its translator setting is lfm2_vulkan (off by default) and talks
// to it over stdin and stdout: no port, no file written.
// Loads the model once, prints READY, then answers one request line at a time:
//   request: "<max new tokens> <repetition penalty, 1 = off> <prompt as hex UTF-8>". The prompt already holds the
//            chat template's special tokens, which are read as such (as the app's tokenizer does them).
//   reply:   "OK <ms> <output text as hex>" (an empty text is "-"), or "ERR <reason>", after which the next line is
//            read as usual.
// Greedy, stopping at the model's end-of-generation tokens, as the app's own LFM2 loop. The penalty also works as
// there: each distinct token of the prompt and of the output so far has its score divided by it when positive and
// multiplied by it when not. Exit 3 when Vulkan finds no GPU. stdout belongs to the replies: whatever the libraries
// print goes to stderr.
#include "ggml-backend.h"
#include "llama.h"

#include <fcntl.h>
#include <io.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <unordered_set>
#include <vector>

static const int N_CTX = 1024;        // prompt plus output tokens; caption lines need under 300
static const int MAX_NEW = 256;
static const size_t MAX_LINE = 1 << 16;

static int hexval(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static bool unhex(const std::string & h, std::string & s) {
    if (h.empty() || h.size() % 2) return false;
    s.clear();
    for (size_t i = 0; i < h.size(); i += 2) {
        const int a = hexval(h[i]), b = hexval(h[i + 1]);
        if (a < 0 || b < 0) return false;
        s += (char) (a * 16 + b);
    }
    return true;
}

static void put_hex(FILE * f, const std::string & s) {
    if (s.empty()) { fputc('-', f); return; }
    for (unsigned char c : s) fprintf(f, "%02x", c);
}

static bool decode(llama_context * ctx, llama_batch_ext * b, const std::vector<llama_token> & toks, llama_pos start) {
    llama_batch_ext_clear(b);
    for (size_t i = 0; i < toks.size(); i++) {
        const int32_t idx = llama_batch_ext_add_token(b, 0, toks[i]);
        if (idx < 0) return false;
        const llama_pos p = start + (llama_pos) i;
        llama_batch_ext_set_pos(b, idx, &p);
    }
    llama_batch_ext_set_output_logits(b, (int32_t) toks.size() - 1, true);
    return llama_process(ctx, LLAMA_PROCESS_TYPE_DECODE, b) == 0;
}

// The reply's error text, or "" with the output text in res.
static const char * generate(llama_context * ctx, llama_batch_ext * batch, const llama_vocab * vocab,
                             const std::string & prompt, int max_new, float pen, std::string & res) {
    const int32_t n = -llama_tokenize(vocab, prompt.data(), (int32_t) prompt.size(), nullptr, 0, false, true);
    if (n <= 0) return "tokenize";
    if (n + max_new > N_CTX) return "too long";
    std::vector<llama_token> ids(n);
    if (llama_tokenize(vocab, prompt.data(), (int32_t) prompt.size(), ids.data(), n, false, true) != n) return "tokenize";
    llama_memory_clear(llama_get_memory(ctx), true);
    if (!decode(ctx, batch, ids, 0)) return "decode";
    const int32_t n_vocab = llama_vocab_n_tokens(vocab);
    std::unordered_set<llama_token> seen(ids.begin(), ids.end());
    std::vector<llama_token> out;
    for (int k = 0; k < max_new; k++) {
        float * lg = llama_get_logits_ith(ctx, -1);
        if (!lg) return "logits";
        if (pen != 1.0f) for (llama_token t : seen) lg[t] = lg[t] > 0 ? lg[t] / pen : lg[t] * pen;
        llama_token best = 0;
        for (llama_token t = 1; t < n_vocab; t++) if (lg[t] > lg[best]) best = t;
        if (llama_vocab_is_eog(vocab, best)) break;
        out.push_back(best);
        seen.insert(best);
        if (!decode(ctx, batch, {best}, (llama_pos) (ids.size() + out.size() - 1))) return "decode";
    }
    res.assign(256 + 16 * out.size(), '\0');
    int32_t m = llama_detokenize(vocab, out.data(), (int32_t) out.size(), res.data(), (int32_t) res.size(), false, false);
    if (m < 0) {
        res.assign(-m, '\0');
        m = llama_detokenize(vocab, out.data(), (int32_t) out.size(), res.data(), (int32_t) res.size(), false, false);
    }
    if (m < 0) return "detokenize";
    res.resize(m);
    return "";
}

int main(int argc, char ** argv) {
    if (argc < 2) { fprintf(stderr, "usage: hushllama model.gguf\n"); return 2; }
    _setmode(_fileno(stdin), _O_BINARY);
    FILE * out = _fdopen(_dup(_fileno(stdout)), "wb");
    _dup2(_fileno(stderr), _fileno(stdout));
    if (!out) { fprintf(stderr, "no stdout\n"); return 1; }
    _setmode(_fileno(out), _O_BINARY);  // the dup keeps text mode, which ends each reply in CR LF

    llama_backend_init();
    // Without a Vulkan GPU llama.cpp quietly runs on the CPU: refuse, so the app uses its CPU translator instead.
    bool gpu = false;
    for (size_t i = 0; i < ggml_backend_dev_count(); i++) {
        const auto t = ggml_backend_dev_type(ggml_backend_dev_get(i));
        gpu = gpu || t == GGML_BACKEND_DEVICE_TYPE_GPU || t == GGML_BACKEND_DEVICE_TYPE_IGPU;
    }
    if (!gpu) { fprintf(stderr, "no GPU\n"); return 3; }

    llama_model_params mp = llama_model_default_params();
    mp.n_gpu_layers = -1;                      // every layer on the GPU
    mp.split_mode = LLAMA_SPLIT_MODE_NONE;     // all on the first GPU, as hushwhisper (main_gpu 0)
    llama_model * model = llama_model_load_from_file(argv[1], mp);
    if (!model) { fprintf(stderr, "cannot load %s\n", argv[1]); return 1; }
    const llama_vocab * vocab = llama_model_get_vocab(model);
    llama_context_params cp = llama_context_default_params();
    cp.n_ctx = N_CTX;
    cp.n_batch = N_CTX;  // a whole prompt in one pass
    cp.n_ubatch = N_CTX;
    cp.n_seq_max = 1;
    llama_context * ctx = llama_init_from_model(model, cp);
    if (!ctx) { fprintf(stderr, "cannot make a context\n"); return 1; }
    llama_batch_ext * batch = llama_batch_ext_init(ctx);
    {   // warm-up: the first request after loading took 1.4 s on a Radeon 780M, against about 0.1 s once warm
        std::string res;
        generate(ctx, batch, vocab, "<|im_start|>user\nHello<|im_end|>\n<|im_start|>assistant\n", 4, 1.0f, res);
    }
    fprintf(out, "READY\n");
    fflush(out);

    std::string line, prompt, res;
    char buf[4096];
    bool skip = false;  // the rest of a line over MAX_LINE
    while (fgets(buf, sizeof buf, stdin)) {
        const size_t len = strlen(buf);
        const bool end = len > 0 && buf[len - 1] == '\n';
        if (!skip) line.append(buf, len);
        if (!skip && line.size() > MAX_LINE) { skip = true; line.clear(); }
        if (!end) continue;
        if (skip) { skip = false; fprintf(out, "ERR too long\n"); fflush(out); continue; }
        while (!line.empty() && (line.back() == '\n' || line.back() == '\r')) line.pop_back();
        int max_new = 0;
        float pen = 0;
        char * hx = nullptr;
        const char * err = "bad request";
        {
            char * p = line.data();
            char * e = nullptr;
            max_new = (int) strtol(p, &e, 10);
            if (e != p && *e == ' ') {
                p = e + 1;
                pen = strtof(p, &e);
                if (e != p && *e == ' ') hx = e + 1;
            }
        }
        auto t0 = std::chrono::steady_clock::now();
        if (hx && max_new >= 1 && max_new <= MAX_NEW && pen >= 1.0f && pen <= 2.0f && unhex(hx, prompt)) {
            err = generate(ctx, batch, vocab, prompt, max_new, pen, res);
        }
        line.clear();
        if (*err) { fprintf(out, "ERR %s\n", err); fflush(out); continue; }
        const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        fprintf(out, "OK %.1f ", ms);
        put_hex(out, res);
        fprintf(out, "\n");
        fflush(out);
    }
    llama_batch_ext_free(batch);
    llama_free(ctx);
    llama_model_free(model);
    return 0;
}
