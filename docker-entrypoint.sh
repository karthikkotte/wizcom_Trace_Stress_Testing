#!/bin/sh
# Choose which suite to run. Does NOT start realTime_Trading by default.
set -e
cd /app

usage() {
  cat <<'EOF'
Usage:
  docker run --rm trace-stresstesting:latest gem
  docker run --rm trace-stresstesting:latest nemo
  docker run --rm trace-stresstesting:latest rates

  # Optional — only if you want the real-time orchestrator:
  docker run --rm trace-stresstesting:latest realtime

Put JSON testcases under input/ (already baked into the image, or mount your own):
  docker run --rm -v /path/to/your/jsons:/app/input trace-stresstesting:latest gem
EOF
}

case "${1:-}" in
  gem|GEM|ca|CA)
    exec python process_json_testcases_Gem.py
    ;;
  nemo|Nemo|NEMO)
    exec python process_json_testcases_Nemo.py
    ;;
  rates|Rates|RATES|ts|TS)
    exec python process_json_testcases_Rates.py
    ;;
  realtime|realTime|REALTIME)
    exec python realTime_Trading.py
    ;;
  -h|--help|help|"")
    usage
    exit 0
    ;;
  *)
    # Allow: docker run ... python process_json_testcases_Gem.py
    exec "$@"
    ;;
esac
