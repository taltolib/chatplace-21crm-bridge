#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

if [ ! -f ".env" ]; then
  echo "ERROR: .env fayli topilmadi."
  echo "Avval: cp .env.example .env"
  echo "Keyin .env faylini tahrirlang."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[1/3] Virtual environment yaratilmoqda..."
  python3 -m venv .venv
fi

echo "[2/3] Paketlar o'rnatilmoqda..."
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

set -a
. ./.env
set +a

echo "[3/3] Server ishga tushmoqda..."
exec .venv/bin/uvicorn app:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8080}"
