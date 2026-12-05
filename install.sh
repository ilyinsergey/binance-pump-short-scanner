#!/usr/bin/env bash
set -Eeuo pipefail
DIR=/opt/binance-futures-monitor
BRANCH=main
if [[ $EUID -ne 0 ]]; then echo "Run: sudo bash install.sh"; exit 1; fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates git docker.io docker-compose-v2
systemctl enable --now docker
if [[ -d "$DIR/.git" ]]; then git -C "$DIR" fetch origin; git -C "$DIR" checkout "$BRANCH"; git -C "$DIR" pull --ff-only origin "$BRANCH"
else git clone --branch "$BRANCH" https://github.com/ilyinsergey/binance-pump-short-scanner.git "$DIR"; fi
cd "$DIR"
[[ -f .env ]] || cp .env.example .env
docker compose up -d --build
echo "Готово. Откройте http://IP_СЕРВЕРА:8080"
echo "Логи: cd $DIR && docker compose logs -f"
