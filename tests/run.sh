#!/bin/sh
# All unit tests, a few files at a time. Output only for files that fail.
cd "$(dirname "$0")" || exit 1
export PYTHONPATH="$(cd .. && pwd):$(pwd)" PY="${PYTHON:-python3}"
ls test_*.py | xargs -P "${JOBS:-4}" -I{} sh -c '
  out=$(timeout 120 "$PY" -W ignore -m unittest "$(basename {} .py)" 2>&1 </dev/null) && printf "ok    %s: %s\n" {} "$(echo "$out" | grep "^Ran")" ||
  { printf "FAIL  %s\n%s\n" {} "$out"; exit 1; }'
