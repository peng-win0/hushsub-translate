#!/bin/sh
# The app's Whisper against other speech recognizers, on the same audio (asr_eval.py says what it measures).
# usage: sh bench/asr/asr-run.sh NAME=model.gguf ...    -> bench/out/asr/ (OUT=folder), tables in results.txt
# Silent and hidden. Needs the engine, and transcribe.cpp unpacked in OUT/py (its two wheels; see README.md).
# Before each model it waits up to IDLE_WAIT seconds (default 3 h) for an idle graphics card and no running captions. If
# something else used the card meanwhile, that model runs again, three times at most. ROOT = the folder with the engine,
# PY = a Python 3.11+ with numpy and torch. WHISPER=no keeps the last Whisper run.
A="$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)"
ROOT="${ROOT:-$A/../..}"; OUT="${OUT:-$ROOT/bench/out/asr}"; PY="${PY:-python}"
cd "$ROOT" || exit 1
mkdir -p "$OUT"
gpu() { nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits | tr -d ' \r'; }
idle() {  # 10 s in a row with little memory in use and little to do; sets base
  n=0; waited=0
  while [ $n -lt 10 ]; do
    g=$(gpu); base=${g%,*}; load=${g#*,}
    case "$base$load" in ''|*[!0-9]*) echo "nvidia-smi failed: $g"; exit 1;; esac
    if [ "$base" -lt 2500 ] && [ "$load" -lt 15 ]; then n=$((n + 1)); else n=0; fi
    [ $n -eq 10 ] && tasklist //fi "imagename eq audioWhisper.exe" | grep -qi audioWhisper && n=0
    [ $waited -eq 5 ] && [ $n -eq 0 ] && echo "waiting for an idle graphics card ($base MiB, $load% now) $(date +%T)"
    waited=$((waited + 1)); [ $waited -gt "${IDLE_WAIT:-10800}" ] && { echo "the graphics card stayed busy; stopping"; exit 1; }
    sleep 1
  done
  nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 250 > "$OUT/$1.vram.csv" & VPID=$!
  echo "=== $1 $(date +%T), idle at $base MiB"
}
report() {  # peak over the idle level, the lower of before and after; fails if something else used the card meanwhile
  kill $VPID 2>/dev/null; wait $VPID 2>/dev/null
  sleep 5; g=$(gpu); after=${g%,*}
  peak=$(cut -d, -f1 "$OUT/$1.vram.csv" | tr -d ' \r' | sort -n | tail -1)
  low=$base; [ "$after" -lt "$low" ] && low=$after
  echo "$1: peak graphics memory $((peak - low)) MiB over idle ($base before, $after after)" | tee "$OUT/$1.vram.txt"
  [ $((after - base)) -le 300 ] && [ $((base - after)) -le 300 ] && grep -q '"steady": true' "$OUT/$1.rows.json" && return 0
  echo "$1: something else used the graphics card" | tee -a "$OUT/$1.vram.txt"; return 1
}
whisper() {
  sed -e "s/^websocket_ip: .*/websocket_ip: 127.0.0.1/" -e "s/^websocket_port: .*/websocket_port: 5002/" -e "s/^osc_server_port: .*/osc_server_port: 9011/" \
      -e "s/^settingsfilename: .*/settingsfilename: ASREVAL.yaml/" -e "s/^  SubtitleDisplayPlugin: true/  SubtitleDisplayPlugin: false/" \
      "$A/../../app/Profiles/balanced.yaml" > "$OUT/ASREVAL.yaml"
  log="$OUT/whisper.engine.log"
  cp "$A/zz_asr_eval.py" Plugins/zz_asr_eval.py
  printf '%s\n%s\n' "$A" "$OUT" > asr_eval.flag
  PATH="$PWD/toolchain/ffmpeg/bin:$PATH" audioWhisper/audioWhisper.exe --config "$OUT/ASREVAL.yaml" --remote_host > "$log" 2>&1 &
  EPID=$!
  if node "$A/../waitws.mjs" 5002 400; then
    for try in 1 2 3 4 5 6; do  # one live line: its Whisper arguments are used. Sent again if Whisper was not loaded yet
      sleep 20
      node "$A/../feed.mjs" "$OUT/fleurs/ja.raw" .cache/remote-audio/pairing-key 5001 "" 12
      sleep 15; grep -aq "ASR_EVAL: " "$log" && break
    done
    for tick in $(seq 1 1500); do  # 50 min at most
      grep -aq "ASR_EVAL: DONE" "$log" || ! kill -0 $EPID 2>/dev/null && break
      sleep 2
    done
  fi
  kill $EPID 2>/dev/null; wait $EPID 2>/dev/null
  rm -f Plugins/zz_asr_eval.py asr_eval.flag
  grep -a "ASR_EVAL" "$log" | grep -av "[0-9]/[0-9]"
  grep -a -A12 "Traceback" "$log" | head -40
}
arm() {  # name, model file
  for turn in 1 2 3; do
    idle "$1"
    rm -f "$OUT/$1.rows.json"
    if [ -z "$2" ]; then whisper
    else
      "$PY" -I "$A/asr_eval.py" run "$ROOT" "$OUT" "$1" "$2" 2> "$OUT/$1.log" | grep -v "[0-9]/[0-9]"
      grep -a -A12 "Traceback" "$OUT/$1.log" | head -30
    fi
    [ -f "$OUT/$1.rows.json" ] || { kill $VPID; echo "$1: no results; stopping"; exit 1; }
    report "$1" && return
  done
}
"$PY" -I "$A/asr_eval.py" check || exit 1
[ -f "$OUT/jobs.json" ] || "$PY" -I "$A/asr_eval.py" clips "$ROOT" "$OUT" || exit 1
[ "$WHISPER" = no ] || arm whisper
names=
for pair in "$@"; do
  arm "${pair%%=*}" "${pair#*=}"
  names="$names ${pair%%=*}"
done
"$PY" -I -X utf8 "$A/asr_eval.py" score "$OUT" whisper $names > "$OUT/results.txt" || exit 1
for name in whisper $names; do cat "$OUT/$name.vram.txt"; done >> "$OUT/results.txt"
echo "=== all done $(date +%T)"
