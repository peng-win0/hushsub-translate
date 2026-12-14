// hushwhisper: Whisper on whisper.cpp v1.9.6 with Vulkan, for AMD and Intel graphics on Windows. The plugin starts it
// when its setting whisper_vulkan is on (off by default) and talks to it over stdin and stdout: no port, no file
// written.
// Loads the model once, prints READY, then answers one request at a time:
//   request: a line "<samples> <language or auto> <temperature step, 0 = no fallback> <log-prob threshold>
//            <no-speech threshold> <beam size> <max tokens per segment, 0 = no cap> [<encoder window>]", then
//            <samples> float32 (little-endian, mono, 16 kHz). The window is in 20 ms steps, 0 (or left out) = the
//            model's whole 30 s; a shorter one is faster, for lines that fit in it.
//   reply:   one line "OK <ms> <language> <segments>", then per segment " <t0> <t1> <no-speech prob> <text as hex>"
//            (times in 10 ms steps; <language> is "-" when none was found, an empty text is "-"), or
//            "ERR <reason>". After a bad request line it exits, as the audio after it can't be skipped safely.
// Exit 3 when Vulkan finds no GPU; without the graphics driver's vulkan-1.dll, Windows can't start it. Decoding as the most accurate of three setups measured on a Radeon 780M
// (whisper-cli -bo 1 -mc 0 -sns, timestamps and temperature fallback on). stdout belongs to the replies: whatever
// the libraries print goes to stderr.
#include "ggml-backend.h"
#include "whisper.h"

#include <fcntl.h>
#include <io.h>

#include <chrono>
#include <cstdio>
#include <cstring>
#include <vector>

static void put_hex(FILE * f, const char * s) {
    if (!*s) { fputc('-', f); return; }
    for (const unsigned char * p = (const unsigned char *) s; *p; p++) fprintf(f, "%02x", *p);
}

int main(int argc, char ** argv) {
    if (argc < 2) { fprintf(stderr, "usage: hushwhisper model.bin\n"); return 2; }
    _setmode(_fileno(stdin), _O_BINARY);
    FILE * out = _fdopen(_dup(_fileno(stdout)), "wb");
    _dup2(_fileno(stderr), _fileno(stdout));
    if (!out) { fprintf(stderr, "no stdout\n"); return 1; }
    _setmode(_fileno(out), _O_BINARY);  // the dup keeps text mode, which ends each reply in CR LF

    // Without a Vulkan GPU whisper.cpp quietly runs on the CPU, far slower than CPU mode's Whisper small: refuse, so
    // the app falls back to that. (ggml already leaves out software Vulkan devices.)
    bool gpu = false;
    for (size_t i = 0; i < ggml_backend_dev_count(); i++) {
        const auto t = ggml_backend_dev_type(ggml_backend_dev_get(i));
        gpu = gpu || t == GGML_BACKEND_DEVICE_TYPE_GPU || t == GGML_BACKEND_DEVICE_TYPE_IGPU;
    }
    if (!gpu) { fprintf(stderr, "no GPU\n"); return 3; }

    whisper_context_params cp = whisper_context_default_params();  // GPU, flash attention, the first GPU
    whisper_context * ctx = whisper_init_from_file_with_params(argv[1], cp);
    if (!ctx) { fprintf(stderr, "cannot load %s\n", argv[1]); return 1; }
    {   // warm-up on 1 s of silence: the GPU's first pass took 5.9 s on the 780M against ~1.1 s after (smoke run)
        std::vector<float> z(16000, 0.0f);
        whisper_full_params w = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
        w.print_progress = w.print_realtime = w.print_timestamps = false;
        w.language = "en";
        whisper_full(ctx, w, z.data(), (int) z.size());
    }
    fprintf(out, "READY\n");
    fflush(out);

    char line[256];
    std::vector<float> pcm;
    while (fgets(line, sizeof line, stdin)) {
        long n = -1;
        char lang[16] = "";
        float inc = 0, lp = 0, nsp = 0;
        int beam = 0, max_tok = 0, actx = 0;
        const int k = sscanf(line, "%ld %15s %f %f %f %d %d %d", &n, lang, &inc, &lp, &nsp, &beam, &max_tok, &actx);
        if ((k != 7 && k != 8) || n < 0 || n > 16000L * 120 || beam < 1 || beam > 8 || max_tok < 0 || inc < 0 ||
            inc > 1 || actx < 0 || actx > whisper_model_n_audio_ctx(ctx)) {
            fprintf(out, "ERR bad request\n");
            fflush(out);
            break;
        }
        pcm.resize(n);
        if (fread(pcm.data(), sizeof(float), n, stdin) != (size_t) n) {
            fprintf(out, "ERR short audio\n");
            fflush(out);
            break;
        }
        const bool aut = strcmp(lang, "auto") == 0;
        if (!aut && whisper_lang_id(lang) < 0) { fprintf(out, "ERR language\n"); fflush(out); continue; }
        if (n < 1600) { fprintf(out, "OK 0 %s 0\n", aut ? "-" : lang); fflush(out); continue; }  // < 100 ms: no text

        auto t0 = std::chrono::steady_clock::now();
        whisper_full_params p = whisper_full_default_params(beam > 1 ? WHISPER_SAMPLING_BEAM_SEARCH : WHISPER_SAMPLING_GREEDY);
        p.print_progress = false;
        p.print_realtime = false;
        p.print_timestamps = false;
        p.no_context = true;
        p.n_max_text_ctx = 0;  // faster-whisper without condition_on_previous_text
        p.suppress_nst = true;
        p.temperature = 0.0f;
        p.temperature_inc = inc;
        p.logprob_thold = lp;
        p.no_speech_thold = nsp;
        p.greedy.best_of = 1;
        p.beam_search.beam_size = beam;
        p.max_tokens = max_tok;
        p.audio_ctx = actx;
        p.language = lang;
        if (whisper_full(ctx, p, pcm.data(), (int) n) != 0) { fprintf(out, "ERR whisper_full\n"); fflush(out); continue; }
        const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        const int id = whisper_full_lang_id(ctx);
        const char * ls = id >= 0 ? whisper_lang_str(id) : nullptr;
        const int ns = whisper_full_n_segments(ctx);
        fprintf(out, "OK %.1f %s %d", ms, ls ? ls : "-", ns);
        for (int i = 0; i < ns; i++) {
            fprintf(out, " %lld %lld %.4f ", (long long) whisper_full_get_segment_t0(ctx, i),
                    (long long) whisper_full_get_segment_t1(ctx, i), whisper_full_get_segment_no_speech_prob(ctx, i));
            put_hex(out, whisper_full_get_segment_text(ctx, i));
        }
        fprintf(out, "\n");
        fflush(out);
    }
    whisper_free(ctx);
    return 0;
}
