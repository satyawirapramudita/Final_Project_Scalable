#!/usr/bin/env bash
# Stress test lengkap: smoke, beban campuran, tulis berat, lonjakan, mencari titik jenuh,
# submit-sampai-selesai, puisi besar, daftar puisi besar, gangguan saat beban, dan soak.
#
#   bash loadtest/lengkap.sh              stack Docker lokal
#   bash loadtest/lengkap.sh --aws        deploy AWS Academy Sandbox (k6 di laptop ini)
#
# Variabel: SOAK=30m (lama soak), TAHAP="smoke gangguan" (hanya sebagian).
# Hasil disimpan di loadtest/results/lengkap-<waktu>/.
set -euo pipefail
export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
cd "$(dirname "$0")/.."

SOAK="${SOAK:-30m}"
TAHAP="${TAHAP:-smoke campuran tulis lonjakan ramp selesai besar daftar gangguan soak}"
K6="${K6:-k6}"
DEPLOY="${DEPLOY:-bash deploy/sandbox/deploy.sh}"
PY="${PY:-$(python3 -c "" >/dev/null 2>&1 && echo python3 || echo python)}"
AWS=0
[[ "${1:-}" == "--aws" ]] && AWS=1
command -v "$K6" >/dev/null || { echo "k6 tidak ditemukan (set K6=/path/k6)"; exit 1; }

# di <app|data> "<perintah>": jalankan di server yang sesuai (lokal: mesin ini).
if (( AWS )); then
  di() { if [[ "$1" == app ]]; then $DEPLOY jalankan app-1 "cd /opt/poetify && $2"; else $DEPLOY jalankan data "cd /opt/poetify && $2"; fi; }
  C='docker compose -f docker-compose.yml -f deploy/sandbox/app.yml'
  IP="$($DEPLOY info | awk '$1=="app-1" {print $4}')"
  BASE="${BASE_URL:-http://$IP}"
else
  di() { bash -c "$2"; }
  C='docker compose'
  BASE="${BASE_URL:-http://localhost:8080}"
fi
SQL='R=$(grep ^MYSQL_ROOT_PASSWORD= .env | cut -d= -f2- | tr -d "\r"); docker exec -e MYSQL_PWD="$R" puisi-mysql mysql -uroot -N -e'

OUT="loadtest/results/lengkap-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
langkah() { echo; echo "==== $(date +%H:%M:%S)  $* ===="; }

gateway() { # gateway <rate> <burst>; tanpa argumen = kembali ke nilai di .env
  if (( AWS )); then
    if [[ $# -gt 0 ]]; then
      di app "cp -n .env .env.sebelum-stress; sed -i '/^API_RATE_LIMIT=/d;/^API_BURST=/d' .env; printf 'API_RATE_LIMIT=$1\nAPI_BURST=$2\n' >> .env; $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1"
    else
      di app "if [ -f .env.sebelum-stress ]; then mv .env.sebelum-stress .env; fi; $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1"
    fi
  elif [[ $# -gt 0 ]]; then
    API_RATE_LIMIT="$1" API_BURST="$2" $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1
  else
    $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1
  fi
}
trap 'langkah "Memulihkan rate limit"; gateway || echo "GAGAL memulihkan gateway"' EXIT
trap 'exit 130' INT TERM

# Mencetak "total belum_done outbox antrean dlq" untuk puisi buatan uji beban.
hitung() {
  di data "$SQL \"SELECT COUNT(*), COALESCE(SUM(status<>'done'),0), (SELECT COUNT(*) FROM poem_db.outbox WHERE published_at IS NULL) FROM poem_db.puisi WHERE judul LIKE 'Stress AWS %'\" 2>/dev/null
docker exec puisi-rabbit-1 rabbitmqctl -q list_queues name messages | awk '\$2 ~ /^[0-9]+\$/ { if (\$1 ~ /dlq\$/) d += \$2; else q += \$2 } END { print q+0, d+0 }'" \
    | grep -oE '[0-9]+' | tr '\n' ' '
}

langkah "Persiapan ($BASE)"
gateway 100000r/s 100000
for _ in $(seq 30); do curl -fsS -m 5 "$BASE/health" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS -m 10 "$BASE/health" >/dev/null

# 50 pengguna uji baru tiap kali dijalankan.
AWAL=$(( 10000 + $(date +%s) % 800000 ))
TOKENS="$(di app "$C exec -T poem python -c \"from shared.security import create_token as t; print(','.join(t(user_id=i, username=f'beban{i}', nama='Beban', expires_minutes=240) for i in range($AWAL, $AWAL + 50)))\"" \
  | grep -oE 'eyJ[A-Za-z0-9_.,-]+' | head -1)"
[[ -n "$TOKENS" ]] || { echo "gagal membuat token"; exit 1; }
TOKEN_DAFTAR="$(cut -d, -f50 <<< "$TOKENS")"
TOKENS="$(cut -d, -f1-49 <<< "$TOKENS")"

# Puisi contoh untuk pembacaan wordcloud/kbbi.
for i in $(seq 20); do
  curl -fsS -m 10 -H "Authorization: Bearer ${TOKENS%%,*}" -H 'Content-Type: application/json' \
    -d "{\"judul\":\"Stress AWS contoh $i\",\"isi\":\"senja rindu di tepi laut, angin membawa embun\",\"kategori\":\"Alam\"}" "$BASE/api/poems" >/dev/null
done
sleep 5
IDS="$(curl -fsS -m 30 -H "Authorization: Bearer ${TOKENS%%,*}" "$BASE/api/search?q=senja&limit=20" \
  | "$PY" -c 'import json,sys; print(",".join(str(i["id"]) for i in json.load(sys.stdin)["items"]))' | tr -d '\r')"
[[ -n "$IDS" ]] || { echo "tidak ada puisi contoh"; exit 1; }

read -r AWAL_TOTAL _ <<< "$(hitung)"
[[ -n "$AWAL_TOTAL" ]] || { echo "tidak bisa membaca database"; exit 1; }

k6run() { # k6run <nama> <skrip> <argumen -e ...>
  local nama="$1" skrip="$2"; shift 2
  langkah "$nama"
  # k6 keluar bukan nol bila ambang SLO terlewati; itu hasil uji, bukan kegagalan skrip.
  "$K6" run --quiet --summary-export="$OUT/$nama.json" -e BASE_URL="$BASE" -e TOKENS="$TOKENS" -e IDS="$IDS" "$@" "$skrip" \
    > "$OUT/$nama.txt" 2>&1 || echo "$nama: ambang SLO terlewati atau k6 gagal (lihat $OUT/$nama.txt)"
  grep -E "http_reqs|http_req_duration\.|http_req_duration\.\.|http_req_failed|errors|submit_sampai|tidak_selesai|daftar_[0-9]+" "$OUT/$nama.txt" || tail -5 "$OUT/$nama.txt"
}

gangguan() {
  (
    sleep 30; echo "$(date +%T) matikan rabbit-2"; di data "docker stop puisi-rabbit-2" >/dev/null
    sleep 30; echo "$(date +%T) bunuh satu replika poem"; di app "docker kill \$($C ps -q poem | head -1)" >/dev/null
    sleep 30; echo "$(date +%T) matikan redis"; di data "docker stop puisi-redis" >/dev/null
    sleep 30; echo "$(date +%T) pulihkan semua"
    di data "docker start puisi-rabbit-2 puisi-redis" >/dev/null
    di app "$C start poem" >/dev/null 2>&1
  ) > "$OUT/gangguan-jadwal.txt" 2>&1 &
  local pengganggu=$!
  k6run gangguan loadtest/aws_stress.js -e PROFILE=gangguan -e VUS=40 -e DURATION=3m
  wait "$pengganggu" || true
  cat "$OUT/gangguan-jadwal.txt"
}

for t in $TAHAP; do
  case "$t" in
    smoke)    k6run smoke    loadtest/aws_stress.js -e PROFILE=smoke ;;
    campuran) k6run campuran loadtest/aws_stress.js -e PROFILE=mixed -e VUS=40 -e DURATION=3m ;;
    tulis)    k6run tulis    loadtest/aws_stress.js -e PROFILE=write -e VUS=20 -e DURATION=2m ;;
    lonjakan) k6run lonjakan loadtest/aws_stress.js -e PROFILE=spike -e SPIKE_VUS=300 ;;
    ramp)     k6run ramp     loadtest/aws_stress.js -e PROFILE=ramp -e MAX_VUS=320 -e STAGE_DURATION=30s ;;
    selesai)  k6run selesai  loadtest/tambahan.js -e SKENARIO=selesai -e VUS=20 -e DURATION=2m ;;
    besar)    k6run besar    loadtest/tambahan.js -e SKENARIO=besar -e VUS=10 -e DURATION=2m ;;
    daftar)   k6run daftar   loadtest/tambahan.js -e SKENARIO=daftar -e TOKENS="$TOKEN_DAFTAR" ;;
    gangguan) gangguan ;;
    soak)
      (
        while true; do
          echo "== $(date +%T)"; di app "docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'"
          sleep 120
        done
      ) > "$OUT/soak-memori.txt" 2>&1 &
      PEMANTAU=$!
      k6run soak loadtest/aws_stress.js -e PROFILE=soak -e VUS=30 -e SOAK_DURATION="$SOAK"
      kill "$PEMANTAU" 2>/dev/null || true
      ;;
    *) echo "tahap tidak dikenal: $t"; exit 1 ;;
  esac
done

langkah "Menunggu antrean terkuras (maks 5 menit)"
mulai=$(date +%s)
while :; do
  read -r TOTAL BELUM OUTBOX ANTRE DLQ <<< "$(hitung)"
  lama=$(( $(date +%s) - mulai ))
  echo "+${lama}s belum done ${BELUM:-?}, outbox ${OUTBOX:-?}, antrean ${ANTRE:-?}, DLQ ${DLQ:-?}"
  [[ "${BELUM:-1}" == 0 && "${OUTBOX:-1}" == 0 && "${ANTRE:-1}" == 0 ]] && break
  (( lama > 300 )) && break
  sleep 5
done

{
  echo "Integritas: $((TOTAL - AWAL_TOTAL)) puisi tersimpan, belum dianalisis $BELUM, outbox tertunda $OUTBOX, pesan antrean $ANTRE, DLQ $DLQ."
  echo "Antrean terkuras ±${lama} detik setelah beban berhenti."
  if [[ "$BELUM $OUTBOX $ANTRE $DLQ" == "0 0 0 0" ]]; then echo "LULUS: tidak ada data yang tertinggal."
  else echo "PERHATIAN: ada yang tertinggal."; fi
} | tee "$OUT/ringkasan.txt"
echo "disimpan di $OUT"
