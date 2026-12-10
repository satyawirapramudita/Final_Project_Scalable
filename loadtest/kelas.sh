#!/usr/bin/env bash
# Stress test kelas (6 menit beban, <10 menit total) terhadap deploy AWS Academy Sandbox.
#
#   bash loadtest/kelas.sh          k6 di laptop ini
#   bash loadtest/kelas.sh --aws    k6 di server ke-4 dalam AWS (dibuat bila belum ada, ±5 menit);
#                                   hasil tidak ikut terpengaruh internet laptop
#
# Jalankan dari mesin yang dipakai untuk deploy (kredensial lab + ~/.poetify-sandbox),
# dengan k6 terpasang (atau K6=/path/k6). Fase: baseline, ramp 20..320 VU, spike 300 VU,
# pulih. Beban: 50% search, 20% daftar puisi, 10% wordcloud, 10% kbbi, 10% submit.
# Hasil disimpan di loadtest/results/kelas-<waktu>/.
set -euo pipefail
export MSYS_NO_PATHCONV=1
export PYTHONIOENCODING=utf-8
# AWS CLI Windows: tanpa ini keluaran k6 dari SSM (karakter "█", "✓") gagal dicetak (charmap).
export PYTHONUTF8=1
cd "$(dirname "$0")/.."

SCALE="${SCALE:-1}"
AWS=0
case "${1:-}" in
  --aws) AWS=1 ;;
  "") ;;
  *) echo "pemakaian: bash loadtest/kelas.sh [--aws]"; exit 1 ;;
esac
K6_JAUH=$AWS
. loadtest/umum.sh
if (( ! AWS )); then
  command -v "$K6" >/dev/null || { echo "k6 tidak ditemukan. Pasang k6 atau set K6=/path/k6 (atau pakai --aws)"; exit 1; }
fi

OUT="loadtest/results/kelas-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
jalan() { $DEPLOY jalankan "$1" "$2"; }
skala() { "$PY" -c "print(max(1, round($1 * $SCALE)))" | tr -d '\r'; }

if (( AWS )); then $DEPLOY k6; fi
langkah "Persiapan"
siapkan_tujuan aws
curl -fsS -m 20 "$BASE/health" >/dev/null || { echo "$BASE/health tidak menjawab"; exit 1; }
echo "target: $TARGET (klaster: $HA, k6 di AWS: $K6_JAUH)"

# 50 pengguna uji baru tiap kali dijalankan (agar daftar puisi mulai dari kosong): daftar puisi
# mengembalikan SEMUA puisi milik pengguna, jadi satu token pemilik 1000 puisi akan mendominasi.
buat_token
IDS="$(curl -fsS -m 30 -H "Authorization: Bearer ${TOKENS%%,*}" "$BASE/api/search?q=senja&limit=50" \
  | "$PY" -c 'import json,sys; print(",".join(str(i["id"]) for i in json.load(sys.stdin)["items"]))' | tr -d '\r')"
[[ -n "$IDS" ]] || { echo "tidak ada puisi contoh; jalankan: $DEPLOY seed"; exit 1; }

pulihkan() {
  if [[ -n "${CUPLIK:-}" ]]; then kill "$CUPLIK" 2>/dev/null || true; fi
  if (( AWS )) && [[ -n "${RUN:-}" ]]; then jalan k6 "pkill -x k6 || true" >/dev/null 2>&1 || true; fi
  langkah "Memulihkan rate limit"
  if gateway; then echo dipulihkan; else echo "GAGAL memulihkan: periksa gateway di server aplikasi"; fi
}
CUPLIK=""
trap pulihkan EXIT
trap "exit 130" INT TERM

echo "menaikkan rate limit gateway selama uji (dikembalikan di akhir)"
gateway 100000r/s 100000
tunggu_sehat

read -r SEBELUM _ <<< "$(hitung)"
[[ -n "$SEBELUM" ]] || { echo "tidak bisa membaca database di server data"; exit 1; }

langkah "Beban dimulai (±$(skala 360) detik)"
# Cuplikan CPU server aplikasi dan data di tengah ramp.
(
  sleep "$(skala 170)"
  { echo "== app-1"; jalan app-1 "docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemPerc}}'"
    echo "== $(server_data 1)"; jalan "$(server_data 1)" "docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemPerc}}'"
    # CPU penembak di atas ±70%: angka dibatasi alat beban, bukan server.
    if (( AWS )); then echo "== k6 (penembak)"; jalan k6 "top -bn1 | grep '^%Cpu'"; fi
  } > "$OUT/cpu-saat-ramp.txt" 2>&1 || true
) &
CUPLIK=$!
if (( AWS )); then
  RUN="/opt/k6/$(basename "$OUT")"
  # Berkas dikirim lewat SSM sebagai gzip+base64; token tidak ditulis ke folder hasil.
  kirim() { jalan k6 "mkdir -p $RUN && echo $(gzip -c | base64 -w0) | base64 -d | gunzip > $1" >/dev/null; }
  kirim /opt/k6/aws_stress.js < loadtest/aws_stress.js
  kirim /opt/k6/laporan_stress.py < loadtest/laporan_stress.py
  printf '%s' "$TOKENS" | kirim "$RUN/tokens"
  kirim "$RUN/jalan.sh" <<EOF
#!/bin/bash
ulimit -n 65535
/usr/local/bin/k6 run --log-output=file=$RUN/k6.log -e PROFILE=kelas -e BASE_URL=$TARGET -e TOKENS="\$(cat $RUN/tokens)" \
  -e IDS=$IDS -e SCALE=$SCALE --out csv=$RUN/k6.csv /opt/k6/aws_stress.js > $RUN/k6.txt 2>&1
echo \$? > $RUN/k6-keluar
python3 /opt/k6/laporan_stress.py $RUN/k6.csv > $RUN/laporan.txt 2>&1
rm -f $RUN/tokens
touch $RUN/selesai
EOF
  jalan k6 "setsid nohup bash $RUN/jalan.sh > /dev/null 2>&1 < /dev/null & echo dimulai" | head -1
  # Progres k6 diambil tiap ±20 detik (SSM tidak menyiarkan keluaran langsung).
  mulai_k6=$(date +%s)
  while :; do
    sleep 7
    s="$(jalan k6 "grep -a 'running (' $RUN/k6.txt 2>/dev/null | tail -1; test -f $RUN/selesai && echo SELESAI" 2>/dev/null || true)"
    baris="$(grep -a 'running (' <<< "$s" | tail -1 | tr -d '\r')"
    [[ -n "$baris" ]] && echo "$baris"
    grep -q SELESAI <<< "$s" && break
    if (( $(date +%s) - mulai_k6 > $(skala 360) + 600 )); then echo "k6 di AWS tidak selesai; lihat: $DEPLOY jalankan k6 'tail -5 $RUN/k6.txt'"; exit 1; fi
  done
  jalan k6 "sed -n '/TOTAL RESULTS/,\$p' $RUN/k6.txt" | tr -d '\r' | tee "$OUT/k6.txt"
  jalan k6 "cat $RUN/laporan.txt" | tr -d '\r' > "$OUT/laporan.txt"
  echo "CSV mentah tetap di server k6: $RUN/k6.csv (hilang saat hapus/End Lab)" > "$OUT/catatan.txt"
else
  "$K6" run --log-output=file="$OUT/k6.log" -e PROFILE=kelas -e BASE_URL="$BASE" -e TOKENS="$TOKENS" -e IDS="$IDS" -e SCALE="$SCALE" \
    --out csv="$OUT/k6.csv" loadtest/aws_stress.js 2>&1 | tee "$OUT/k6.txt"
fi
wait "$CUPLIK"

langkah "Menunggu antrean terkuras (maks 5 menit)"
tunggu_terkuras

langkah "Hasil"
{
  if (( AWS )); then
    echo "Beban dikirim dari server k6 di us-east-1 (bukan laptop): latensi tidak termasuk perjalanan Indonesia-AS."
    cat "$OUT/laporan.txt"
  else
    "$PY" loadtest/laporan_stress.py "$OUT/k6.csv"
  fi
  echo
  echo "Integritas: $((TOTAL - SEBELUM)) puisi tersimpan, belum dianalisis $BELUM, outbox tertunda $OUTBOX, pesan antrean $ANTRE, DLQ $DLQ."
  echo "Antrean terkuras ±${LAMA} detik setelah beban berhenti."
  if [[ -z "$DLQ" ]]; then
    echo "PERHATIAN: database/antrean tidak terbaca, integritas belum diperiksa."
  elif (( TOTAL == SEBELUM )); then
    echo "PERHATIAN: tidak ada puisi uji yang tersimpan."
  elif (( BELUM == 0 && OUTBOX == 0 && ANTRE == 0 && DLQ == 0 )); then
    echo "LULUS: tidak ada data yang tertinggal."
  else
    echo "PERHATIAN: ada yang tertinggal (lihat angka di atas)."
  fi
} | tee "$OUT/ringkasan.txt"
echo "disimpan di $OUT"
