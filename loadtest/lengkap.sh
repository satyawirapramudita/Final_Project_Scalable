#!/usr/bin/env bash
# Stress test lengkap: smoke, beban campuran, tulis berat, lonjakan, mencari titik jenuh,
# submit-sampai-selesai, puisi besar, daftar puisi besar, gangguan saat beban, dan soak.
#
#   bash loadtest/lengkap.sh              stack Docker lokal (biasa atau klaster)
#   bash loadtest/lengkap.sh --aws        deploy AWS Academy Sandbox, k6 di server dalam AWS
#   K6_JAUH=0 bash loadtest/lengkap.sh --aws    sama, tetapi k6 di laptop ini
#
# Variabel: SOAK=30m (lama soak), TAHAP="smoke gangguan" (hanya sebagian).
# Hasil disimpan di loadtest/results/lengkap-<waktu>/.
set -euo pipefail
export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
cd "$(dirname "$0")/.."

SOAK="${SOAK:-30m}"
TAHAP="${TAHAP:-smoke campuran tulis lonjakan ramp selesai besar daftar gangguan soak}"
AWS=0
[[ "${1:-}" == "--aws" ]] && AWS=1
(( AWS )) && K6_JAUH="${K6_JAUH:-1}"
. loadtest/umum.sh

OUT="loadtest/results/lengkap-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
if (( AWS )); then siapkan_tujuan aws; else siapkan_tujuan lokal; fi
siapkan_k6

trap 'langkah "Memulihkan rate limit"; gateway || echo "GAGAL memulihkan gateway"' EXIT
trap 'exit 130' INT TERM

langkah "Persiapan ($BASE, klaster: $HA, k6 di AWS: $K6_JAUH)"
gateway 100000r/s 100000
tunggu_sehat
buat_token
buat_contoh
read -r AWAL_TOTAL _ <<< "$(hitung)"
[[ -n "$AWAL_TOTAL" ]] || { echo "tidak bisa membaca database"; exit 1; }

tampil() { # tampil <nama> <skrip> <argumen -e ...>
  langkah "$1"
  k6run "$@"
  grep -E "http_reqs|http_req_duration\.|http_req_duration\.\.|http_req_failed|errors|submit_sampai|tidak_selesai|daftar_[0-9]+" "$OUT/$1.txt" || tail -5 "$OUT/$1.txt"
}

# Master Redis saat ini (klaster): ditanyakan ke Sentinel di salah satu server data.
master_redis() {
  di data-1 "docker exec puisi-sentinel-1 redis-cli -p 26379 --raw SENTINEL get-master-addr-by-name puisi" | grep -oE 'redis-[123]' | head -1
}

gangguan() {
  (
    ct=puisi-redis; node_redis=1
    if (( HA )); then node_redis="$(master_redis | tr -dc '123')"; ct="puisi-redis-$node_redis"; fi
    sleep 30; echo "$(date +%T) matikan rabbit-2"; di "$(server_data 2)" "docker stop puisi-rabbit-2" >/dev/null
    sleep 30; echo "$(date +%T) bunuh satu replika poem"; POEM="$(di app-1 "$C ps -q poem | head -1" | grep -oE '^[0-9a-f]{12,}' | head -1)"
    di app-1 "docker kill $POEM" >/dev/null
    sleep 30; echo "$(date +%T) matikan redis ($ct)"; di "$(server_data $node_redis)" "docker stop $ct" >/dev/null
    sleep 30; echo "$(date +%T) pulihkan semua"
    di "$(server_data 2)" "docker start puisi-rabbit-2" >/dev/null
    di "$(server_data $node_redis)" "docker start $ct" >/dev/null
    # docker start langsung: "compose start" gagal di server aplikasi (dependensi tidak ada di sana).
    di app-1 "docker start $POEM" >/dev/null
  ) > "$OUT/gangguan-jadwal.txt" 2>&1 &
  local pengganggu=$!
  tampil gangguan loadtest/aws_stress.js -e PROFILE=gangguan -e VUS=40 -e DURATION=3m
  wait "$pengganggu" || true
  cat "$OUT/gangguan-jadwal.txt"
}

for t in $TAHAP; do
  case "$t" in
    smoke)    tampil smoke    loadtest/aws_stress.js -e PROFILE=smoke ;;
    campuran) tampil campuran loadtest/aws_stress.js -e PROFILE=mixed -e VUS=40 -e DURATION=3m ;;
    tulis)    tampil tulis    loadtest/aws_stress.js -e PROFILE=write -e VUS=20 -e DURATION=2m ;;
    lonjakan) tampil lonjakan loadtest/aws_stress.js -e PROFILE=spike -e SPIKE_VUS=300 ;;
    ramp)     tampil ramp     loadtest/aws_stress.js -e PROFILE=ramp -e MAX_VUS=320 -e STAGE_DURATION=30s ;;
    selesai)  tampil selesai  loadtest/tambahan.js -e SKENARIO=selesai -e VUS=20 -e DURATION=2m ;;
    besar)    tampil besar    loadtest/tambahan.js -e SKENARIO=besar -e VUS=10 -e DURATION=2m ;;
    daftar)   tampil daftar   loadtest/tambahan.js -e SKENARIO=daftar -e TOKENS="$TOKEN_DAFTAR" ;;
    gangguan) gangguan ;;
    soak)
      (
        while true; do
          echo "== $(date +%T)"; di app-1 "docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'"
          sleep 120
        done
      ) > "$OUT/soak-memori.txt" 2>&1 &
      PEMANTAU=$!
      tampil soak loadtest/aws_stress.js -e PROFILE=soak -e VUS=30 -e SOAK_DURATION="$SOAK"
      kill "$PEMANTAU" 2>/dev/null || true
      ;;
    *) echo "tahap tidak dikenal: $t"; exit 1 ;;
  esac
done

langkah "Menunggu antrean terkuras (maks 5 menit)"
tunggu_terkuras

{
  echo "Integritas: $((TOTAL - AWAL_TOTAL)) puisi tersimpan, belum dianalisis $BELUM, outbox tertunda $OUTBOX, pesan antrean $ANTRE, DLQ $DLQ."
  echo "Antrean terkuras ±${LAMA} detik setelah beban berhenti."
  if [[ "$BELUM $OUTBOX $ANTRE $DLQ" == "0 0 0 0" ]]; then echo "LULUS: tidak ada data yang tertinggal."
  else echo "PERHATIAN: ada yang tertinggal."; fi
} | tee "$OUT/ringkasan.txt"
echo "disimpan di $OUT"
