#!/usr/bin/env bash
# Download Spider 1.0 (dev + test + databases) and the official test-suite databases.
# Target: $SDA_SPIDER_DIR from .env (default data/spider). ~7 GB unpacked; keep it out of synced folders.
set -euo pipefail
cd "$(dirname "$0")/.."
DIR=$(.venv/bin/python -c "from sda.config import settings; print(settings.spider_dir)")
mkdir -p "$DIR"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if [ ! -f "$DIR/test.json" ]; then
  echo "Spider 1.0 (official release, Google Drive id from https://yale-lily.github.io/spider) ..."
  .venv/bin/gdown 1403EGqzIDoHMdQF4c9Bkyl7dZLZ5Wt6J -O "$TMP/spider_data.zip"
  unzip -q "$TMP/spider_data.zip" -d "$TMP"
  cp -R "$TMP/spider_data/." "$DIR/"
fi
if [ ! -d "$DIR/testsuite_database" ]; then
  echo "official test-suite databases (https://github.com/taoyds/test-suite-sql-eval) ..."
  .venv/bin/gdown 1mkCx2GOFIqNesD4y8TDAO1yX1QZORP5w -O "$TMP/testsuite.zip"
  unzip -q "$TMP/testsuite.zip" -d "$TMP/ts"
  mv "$TMP/ts/database" "$DIR/testsuite_database"
fi
ls "$DIR"
