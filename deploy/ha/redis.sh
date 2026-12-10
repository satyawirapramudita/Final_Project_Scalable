#!/bin/sh
# Menyalakan node Redis atau Sentinel.  redis.sh node|sentinel <nama-sendiri>
#
# Node yang dinyalakan ulang tidak boleh mengaku master lagi bila Sentinel sudah
# memilih master lain, jadi master saat ini ditanyakan dulu.
set -eu
PERAN="$1"
SAYA="$2"

master_menurut_sentinel() {
  for s in sentinel-1 sentinel-2 sentinel-3; do
    [ "$s" = "$SAYA" ] && continue
    m=$(timeout 2 redis-cli -h "$s" -p 26379 --raw SENTINEL get-master-addr-by-name puisi 2>/dev/null | head -n 1 || true)
    case "$m" in redis-*) echo "$m"; return ;; esac
  done
}

MASTER=$(master_menurut_sentinel)
MASTER="${MASTER:-redis-1}"   # klaster baru: redis-1 menjadi master

if [ "$PERAN" = node ]; then
  set -- redis-server --save "" --appendonly no --maxmemory 128mb --maxmemory-policy allkeys-lru \
    --replica-announce-ip "$SAYA" --replica-announce-port 6379
  [ "$MASTER" = "$SAYA" ] && exec "$@"
  exec "$@" --replicaof "$MASTER" 6379
fi

# Sentinel menulis ulang berkas konfigurasinya sendiri, jadi dibuat di /tmp.
cat > /tmp/sentinel.conf <<EOF
port 26379
sentinel resolve-hostnames yes
sentinel announce-hostnames yes
sentinel announce-ip $SAYA
sentinel announce-port 26379
sentinel monitor puisi $MASTER 6379 2
sentinel down-after-milliseconds puisi 3000
sentinel failover-timeout puisi 10000
sentinel parallel-syncs puisi 1
EOF
# Nama master harus bisa di-resolve sebelum Sentinel membaca konfigurasinya.
until getent hosts "$MASTER" >/dev/null 2>&1; do sleep 1; done
exec redis-server /tmp/sentinel.conf --sentinel
