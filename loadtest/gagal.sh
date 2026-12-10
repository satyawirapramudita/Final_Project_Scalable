#!/usr/bin/env bash
# Uji failover klaster: matikan satu bagian saat ada lalu lintas, hitung request yang gagal,
# pulihkan, lalu pastikan tidak ada puisi yang hilang.
#
#   bash loadtest/gagal.sh          klaster di laptop (jalankan dulu: bash deploy/ha/lokal.sh naik)
#   bash loadtest/gagal.sh --aws    klaster di AWS (HA=1), k6 di server dalam AWS
#
# SKENARIO="mysql redis data app" (bawaan semua):
#   mysql  hentikan container MySQL primary
#   redis  hentikan container Redis master
#   data   matikan satu SERVER data utuh (yang memuat MySQL primary)
#   app    matikan satu SERVER aplikasi (app-1); hanya di AWS
# Tiap skenario ±3-4 menit. Hasil di loadtest/results/gagal-<waktu>/ringkasan.txt.
set -euo pipefail
export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
cd "$(dirname "$0")/.."

AWS=0
[[ "${1:-}" == "--aws" ]] && AWS=1
(( AWS )) && K6_JAUH="${K6_JAUH:-1}"
. loadtest/umum.sh
SKENARIO="${SKENARIO:-mysql redis data app}"
REGION="${AWS_REGION:-us-east-1}"

OUT="loadtest/results/gagal-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
if (( AWS )); then siapkan_tujuan aws; else siapkan_tujuan lokal; fi
(( HA )) || { echo "Uji ini untuk versi klaster (deploy/ha). Tidak ditemukan di $TUJUAN."; exit 1; }

id_server() { awk -v p="$1" '$1==p {print $2}' <<< "$INFO"; }

primary_mysql() {
  local n h
  for n in 1 2 3; do
    h="$(sql "$n" "SELECT MEMBER_HOST FROM performance_schema.replication_group_members WHERE MEMBER_ROLE='PRIMARY' AND MEMBER_STATE='ONLINE'" | grep -oE 'mysql-[123]' | head -1)" || true
    [[ -n "$h" ]] && { echo "${h#mysql-}"; return 0; }
  done
  return 1
}

master_redis() {
  di data-1 "docker exec puisi-sentinel-1 redis-cli -p 26379 --raw SENTINEL get-master-addr-by-name puisi" \
    | grep -oE 'redis-[123]' | head -1 | tr -dc '123'
}

# Semua node MySQL ONLINE, ketiga RabbitMQ sehat, dan aplikasi menjawab (maks 10 menit).
tunggu_klaster() {
  local t0=$SECONDS p online sehat n
  while (( SECONDS - t0 < 600 )); do
    if p="$(primary_mysql)"; then
      online="$(sql "$p" "SELECT COUNT(*) FROM performance_schema.replication_group_members WHERE MEMBER_STATE='ONLINE'" | tr -dc '0-9')" || online=0
      sehat=0
      for n in 1 2 3; do
        di "data-$n" "docker inspect -f '{{.State.Health.Status}}' puisi-rabbit-$n" 2>/dev/null | grep -qw healthy && sehat=$((sehat + 1))
      done
      if [[ "$online" == 3 && $sehat == 3 ]] && curl -fsS -m 5 "$BASE/health" >/dev/null 2>&1; then return 0; fi
    fi
    sleep 10
  done
  echo "klaster belum pulih penuh (MySQL online: ${online:-?}, RabbitMQ sehat: ${sehat:-?})"; return 1
}

# server <stop|start> <peran>: mematikan atau menyalakan satu server utuh.
server() {
  if (( AWS )); then
    aws --region "$REGION" ec2 "$1-instances" --instance-ids "$(id_server "$2")" >/dev/null
  else
    local n="${2#data-}"   # lokal: "server" data-N = empat container node N
    docker "$1" "puisi-mysql-$n" "puisi-redis-$n" "puisi-sentinel-$n" "puisi-rabbit-$n" >/dev/null
  fi
}

# Mengisi KORBAN, serta mendefinisikan matikan() dan pulihkan_korban().
pilih_korban() {
  local n
  case "$1" in
    mysql) n="$(primary_mysql)"; KORBAN="container MySQL primary (mysql-$n)"
           matikan() { di "data-$KN" "docker stop puisi-mysql-$KN" >/dev/null; }
           pulihkan_korban() { di "data-$KN" "docker start puisi-mysql-$KN" >/dev/null; } ;;
    redis) n="$(master_redis)"; KORBAN="container Redis master (redis-$n)"
           matikan() { di "data-$KN" "docker stop puisi-redis-$KN" >/dev/null; }
           pulihkan_korban() { di "data-$KN" "docker start puisi-redis-$KN" >/dev/null; } ;;
    data)  n="$(primary_mysql)"; KORBAN="server data-$n utuh (memuat MySQL primary)"
           matikan() { server stop "data-$KN"; }
           pulihkan_korban() { server start "data-$KN"; } ;;
    app)   n=1; KORBAN="server app-1 utuh"
           matikan() { server stop app-1; }
           pulihkan_korban() { server start app-1; } ;;
    *) echo "skenario tidak dikenal: $1"; return 1 ;;
  esac
  [[ -n "$n" ]] || { echo "tidak bisa menentukan korban untuk $1"; return 1; }
  KN="$n"
}

AKTIF=""
beres() {
  if [[ -n "$AKTIF" ]]; then langkah "Menyalakan kembali yang dimatikan"; pulihkan_korban || true; fi
  langkah "Memulihkan rate limit"; gateway || echo "GAGAL memulihkan gateway"
}
siapkan_k6
trap beres EXIT
trap 'exit 130' INT TERM

langkah "Persiapan ($BASE, k6 di AWS: $K6_JAUH)"
gateway 100000r/s 100000
tunggu_sehat
buat_token
IDS=""
tunggu_klaster

angka() { "$PY" -c 'import json,sys; print(int(json.load(open(sys.argv[1]))["metrics"].get(sys.argv[2], {}).get("count", 0)))' "$OUT/$1.json" "$2" | tr -d '\r'; }

for s in $SKENARIO; do
  if [[ "$s" == app ]] && (( ! AWS )); then echo "skenario app dilewati: di laptop hanya ada satu server aplikasi" | tee -a "$OUT/ringkasan.txt"; continue; fi
  pilih_korban "$s"
  langkah "Skenario $s: $KORBAN"
  read -r SEBELUM _ <<< "$(hitung)"
  [[ -n "$SEBELUM" ]] || { echo "tidak bisa membaca database"; exit 1; }
  # Lewat AWS, k6 baru mulai ±30 detik sesudah dipanggil (dikirim dan dijalankan lewat SSM).
  LAMA_BEBAN=150s; TUNDA=30
  if (( K6_JAUH )); then LAMA_BEBAN=200s; TUNDA=55; fi
  k6run "$s" loadtest/failover.js -e DURATION=$LAMA_BEBAN &
  BEBAN=$!
  sleep $TUNDA
  echo "$(date +%T) matikan: $KORBAN"; AKTIF=1; matikan
  sleep 75
  echo "$(date +%T) nyalakan lagi"; pulihkan_korban; AKTIF=""
  wait "$BEBAN"
  tunggu_klaster
  tunggu_terkuras
  # Lama gangguan: dari request gagal pertama sampai terakhir (jam mesin k6).
  RENTANG="$({ grep -aoE 'GAGAL [0-9]+' "$OUT/$s.log" || true; } | awk '{print $2}' | sort -n \
    | awk 'NR==1 {a=$1} {b=$1} END {if (NR) printf "%.0f", (b-a)/1000; else print 0}')"
  TULIS_OK=$(( $(angka "$s" tulis_total) - $(angka "$s" tulis_gagal) ))
  {
    echo "[$s] $KORBAN"
    echo "  submit gagal : $(angka "$s" tulis_gagal) dari $(angka "$s" tulis_total)"
    echo "  baca gagal   : $(angka "$s" baca_gagal) dari $(angka "$s" baca_total)"
    echo "  rentang gagal: ${RENTANG} detik"
    echo "  data         : $TULIS_OK submit dijawab berhasil, $((TOTAL - SEBELUM)) puisi tersimpan, belum dianalisis $BELUM, DLQ $DLQ"
  } | tee -a "$OUT/ringkasan.txt"
done
echo; cat "$OUT/ringkasan.txt"; echo "disimpan di $OUT"
