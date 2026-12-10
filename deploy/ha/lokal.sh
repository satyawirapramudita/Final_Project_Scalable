#!/usr/bin/env bash
# Menjalankan versi tanpa titik kegagalan tunggal (lapisan data) di laptop.
#
#   bash deploy/ha/lokal.sh naik     klaster MySQL, Redis Sentinel, RabbitMQ, lalu aplikasi
#   bash deploy/ha/lokal.sh turun    kembali ke stack biasa
#
# Data klaster disimpan di volume terpisah; data MySQL/Redis stack biasa tidak disentuh.
# Hemat RAM: satu replika per layanan aplikasi.
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."

dc() { docker compose -f docker-compose.yml -f deploy/ha/compose.ha.yml "$@"; }
APP="auth poem wordcloud search kbbi-linker nlp-worker"

case "${1:-}" in
  naik)
    docker compose stop mysql redis >/dev/null
    dc up -d --no-deps rabbit-1 rabbit-2 rabbit-3 mysql-1 mysql-2 mysql-3 \
      redis-1 redis-2 redis-3 sentinel-1 sentinel-2 sentinel-3 redis-proxy
    for n in 1 2 3; do bash deploy/ha/klaster.sh siapkan "$n"; done
    bash deploy/ha/klaster.sh bentuk
    bash deploy/ha/klaster.sh skema
    dc up -d --no-deps mysql-router
    export MYSQL_HOST=mysql-router MYSQL_PORT=6446 REDIS_HOST=redis-proxy
    export AUTH_REPLICAS=1 POEM_REPLICAS=1 WORDCLOUD_REPLICAS=1 SEARCH_REPLICAS=1 KBBI_REPLICAS=1 NLP_WORKER_REPLICAS=1
    # shellcheck disable=SC2086
    dc up -d --no-deps --wait --wait-timeout 300 $APP gateway
    bash deploy/ha/klaster.sh status
    ;;
  turun)
    dc rm -sf mysql-router mysql-1 mysql-2 mysql-3 redis-1 redis-2 redis-3 \
      sentinel-1 sentinel-2 sentinel-3 redis-proxy >/dev/null
    docker compose up -d --wait --wait-timeout 300
    ;;
  *) sed -n '2,8p' "$0"; exit 1 ;;
esac
