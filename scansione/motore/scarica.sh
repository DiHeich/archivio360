#!/usr/bin/env bash
# Scarica il motore e il modello da versioni fisse, e controlla ogni file con la sua impronta. Un file già completo non si riscarica.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dl modelli
B=https://github.com/ggml-org/llama.cpp/releases/download/b13588
H=https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/3260a77d6f04ad2a5b227b1915b6a1d148140fad

impronte() {
  cat <<FINE
5a77ab7dca1ce8b10476914039d4d21de6c84efacdb89823a03e7fb7d5a7c160  dl/llama.zip
c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba  dl/cudart.zip
9ac1d6d207656af457571f7acd06896f0af1a71c40cd14ea1c99d2c1d2bd1832  modelli/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf
419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4  modelli/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf
3805de49141d2695d7d399ec67766b9f9d9b5f7b00050c1f3e78b3793be77ac6  modelli/mmproj-F16.gguf
FINE
}

scarica() {  # scarica FILE INDIRIZZO: riprende da dove era rimasto
  if [ -f "$1" ]; then return; fi
  curl -fL --silent --show-error --retry 10 --retry-all-errors -C - -o "$1.parziale" "$2"
  mv "$1.parziale" "$1"
}

processi=()
scarica dl/llama.zip "$B/llama-b13588-bin-win-cuda-13.5-x64.zip" & processi+=($!)
scarica dl/cudart.zip "$B/cudart-llama-bin-win-cuda-13.5-x64.zip" & processi+=($!)
for f in UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf mmproj-F16.gguf; do
  scarica "modelli/$(basename "$f")" "$H/$f" & processi+=($!)
done
riusciti=si
for p in "${processi[@]}"; do wait "$p" || riusciti=no; done
if [ "$riusciti" = no ]; then echo "Uno o più file non sono stati scaricati: rilancia lo script, riprende da dove era rimasto." >&2; exit 1; fi

if ! impronte | sha256sum -c -; then
  echo "Un file non corrisponde all'originale: cancellalo e rilancia lo script. Non usarlo." >&2
  exit 1
fi
echo "Tutto scaricato e controllato."
