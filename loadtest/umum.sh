# Bagian bersama kelas.sh, lengkap.sh, dan gagal.sh. Di-source, tidak dijalankan sendiri.
#
# Mengenali sendiri bentuk deploy yang dituju:
#   TUJUAN=lokal   stack Docker di mesin ini (biasa, atau klaster dari deploy/ha/lokal.sh)
#   TUJUAN=aws     AWS Academy Sandbox (3 server, atau klaster 5 server + ALB)
# HA=1 berarti klaster. K6_JAUH=1 berarti k6 dijalankan di server k6 dalam AWS.

DEPLOY="${DEPLOY:-bash deploy/sandbox/deploy.sh}"
K6="${K6:-k6}"
PY="${PY:-$(python3 -c "" >/dev/null 2>&1 && echo python3 || echo python)}"
K6_JAUH="${K6_JAUH:-0}"

langkah() { echo; echo "==== $(date +%H:%M:%S)  $* ===="; }

# siapkan_tujuan <lokal|aws>: mengisi HA, BASE, TARGET (alamat untuk k6), APPS, C.
siapkan_tujuan() {
  TUJUAN="$1"
  HA=0
  local dasar='docker compose -f docker-compose.yml'
  local ha='-f deploy/ha/compose.ha.yml'
  if [[ "$TUJUAN" == aws ]]; then
    INFO="$($DEPLOY info | tr -d '\r')"
    local alb; alb="$(awk '$1=="ALB" {print $3}' <<< "$INFO")"
    APPS="app-1 app-2"
    if [[ -n "$alb" ]]; then
      HA=1
      C="$dasar -f deploy/sandbox/app.yml $ha -f deploy/ha/compose.app.yml"
      BASE="${BASE_URL:-${alb%/}}"
      TARGET="$BASE"
    else
      C="$dasar -f deploy/sandbox/app.yml"
      BASE="${BASE_URL:-http://$(awk '$1=="app-1" {print $4}' <<< "$INFO")}"
      TARGET="$BASE"
      # Server k6 memakai IP privat app-1 (jaringan internal AWS).
      if (( K6_JAUH )); then TARGET="http://$(awk '$1=="app-1" {print $6}' <<< "$INFO")"; fi
    fi
  else
    APPS="app-1"
    C="$dasar"
    if docker ps --format '{{.Names}}' | tr -d '\r' | grep -qx puisi-mysql-1; then HA=1; C="$dasar $ha"; fi
    BASE="${BASE_URL:-http://localhost:8080}"
    TARGET="$BASE"
  fi
}

# di <peran> "<perintah>": jalankan di server tersebut (lokal: di mesin ini), dari folder repo.
di() {
  if [[ "$TUJUAN" == aws ]]; then $DEPLOY jalankan "$1" "cd /opt/poetify && $2"; else bash -c "$2"; fi
}

# Server tempat node data ke-N berada.
server_data() { if (( HA )); then echo "data-$1"; else echo data; fi; }

# gateway <rate> <burst> menaikkan rate limit; tanpa argumen mengembalikan ke nilai semula.
gateway() {
  local app gagal=0
  for app in $APPS; do
    if [[ "$TUJUAN" == aws ]]; then
      if [[ $# -gt 0 ]]; then
        di "$app" "cp -n .env .env.sebelum-stress; sed -i '/^API_RATE_LIMIT=/d;/^API_BURST=/d' .env; printf 'API_RATE_LIMIT=$1\nAPI_BURST=$2\n' >> .env; $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1" >/dev/null || gagal=1
      else
        di "$app" "if [ -f .env.sebelum-stress ]; then mv .env.sebelum-stress .env; fi; $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1" >/dev/null || gagal=1
      fi
    elif [[ $# -gt 0 ]]; then
      API_RATE_LIMIT="$1" API_BURST="$2" $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1 || gagal=1
    else
      $C up -d --no-deps --force-recreate gateway >/dev/null 2>&1 || gagal=1
    fi
  done
  return $gagal
}

tunggu_sehat() {
  for _ in $(seq 45); do curl -fsS -m 5 "$BASE/health" >/dev/null 2>&1 && return 0; sleep 2; done
  echo "$BASE/health tidak menjawab"; return 1
}

# sql <node 1..3> "<query tanpa tanda kutip ganda>"
sql() {
  local ct=puisi-mysql
  if (( HA )); then ct="puisi-mysql-$1"; fi
  di "$(server_data "$1")" "R=\$(grep ^MYSQL_ROOT_PASSWORD= .env | cut -d= -f2- | tr -d '\r\"'); docker exec -e MYSQL_PWD=\"\$R\" $ct mysql -uroot -hlocalhost -N -e \"$2\" 2>/dev/null"
}

# Mencetak "total belum_done outbox antrean dlq" untuk puisi buatan uji beban.
# Di klaster dicoba ke node lain bila satu node sedang mati.
# Klaster di AWS: antrean dibaca dari metrik (port 15692) ketiga node, karena rabbitmqctl
# list_queues tidak bisa mengumpulkan antrean milik node di server lain (menggantung).
hitung() {
  local n db antre perintah hasil nodes=1
  if (( HA )); then nodes="1 2 3"; fi
  for n in $nodes; do
    db="$(sql "$n" "SELECT COUNT(*), COALESCE(SUM(status<>'done'),0), (SELECT COUNT(*) FROM poem_db.outbox WHERE published_at IS NULL) FROM poem_db.puisi WHERE judul LIKE 'Stress AWS %'" | grep -oE '[0-9]+' | tr '\n' ' ')" || continue
    if (( HA )) && [[ "$TUJUAN" == aws ]]; then
      # Hanya sah bila kesepuluh antrean terlapor.
      perintah=". <(grep -E '^HA_D[123]=' .env); for h in \$HA_D1 \$HA_D2 \$HA_D3; do curl -s -m 5 \"http://\$h:15692/metrics/detailed?family=queue_coarse_metrics\"; done | awk '/^rabbitmq_detailed_queue_messages[{]/ { n++; if (\$1 ~ /dlq/) d += \$2; else q += \$2 } END { if (n >= 10) print q+0, d+0 }'"
    else
      local rabbit=puisi-rabbit-1
      if (( HA )); then rabbit="puisi-rabbit-$n"; fi
      perintah="docker exec $rabbit rabbitmqctl -q list_queues name messages | awk '\$2 ~ /^[0-9]+\$/ { if (\$1 ~ /dlq\$/) d += \$2; else q += \$2 } END { print q+0, d+0 }'"
    fi
    antre="$(di "$(server_data "$n")" "$perintah" | grep -oE '[0-9]+' | tr '\n' ' ')" || continue
    hasil="$db$antre"
    if [[ $(wc -w <<< "$hasil") -eq 5 ]]; then echo "$hasil"; return 0; fi
  done
  return 0
}

# Menunggu semua puisi uji selesai dianalisis (maks 5 menit). Mengisi TOTAL BELUM OUTBOX ANTRE DLQ LAMA.
tunggu_terkuras() {
  local mulai; mulai=$(date +%s)
  while :; do
    read -r TOTAL BELUM OUTBOX ANTRE DLQ <<< "$(hitung)"
    LAMA=$(( $(date +%s) - mulai ))
    echo "+${LAMA}s belum done ${BELUM:-?}, outbox ${OUTBOX:-?}, antrean ${ANTRE:-?}, DLQ ${DLQ:-?}"
    if [[ "${BELUM:-1}" == 0 && "${OUTBOX:-1}" == 0 && "${ANTRE:-1}" == 0 ]]; then break; fi
    if (( LAMA > 300 )); then break; fi
    sleep 5
  done
}

# 50 pengguna uji baru tiap kali dijalankan. Mengisi TOKENS (49) dan TOKEN_DAFTAR (1).
buat_token() {
  local awal=$(( 10000 + $(date +%s) % 800000 ))
  TOKENS="$(di app-1 "$C exec -T poem python -c \"from shared.security import create_token as t; print(','.join(t(user_id=i, username=f'beban{i}', nama='Beban', expires_minutes=240) for i in range($awal, $awal + 50)))\"" \
    | grep -oE 'eyJ[A-Za-z0-9_.,-]+' | head -1)"
  [[ -n "$TOKENS" ]] || { echo "gagal membuat token"; return 1; }
  TOKEN_DAFTAR="$(cut -d, -f50 <<< "$TOKENS")"
  TOKENS="$(cut -d, -f1-49 <<< "$TOKENS")"
}

# Puisi contoh untuk pembacaan wordcloud/kbbi. Mengisi IDS.
buat_contoh() {
  local i token="${TOKENS%%,*}"
  for i in $(seq 20); do
    curl -fsS -m 10 -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
      -d "{\"judul\":\"Stress AWS contoh $i\",\"isi\":\"senja rindu di tepi laut, angin membawa embun\",\"kategori\":\"Alam\"}" "$BASE/api/poems" >/dev/null
  done
  sleep 5
  IDS="$(curl -fsS -m 30 -H "Authorization: Bearer $token" "$BASE/api/search?q=senja&limit=20" \
    | "$PY" -c 'import json,sys; print(",".join(str(i["id"]) for i in json.load(sys.stdin)["items"]))' | tr -d '\r')"
  [[ -n "$IDS" ]] || { echo "tidak ada puisi contoh"; return 1; }
}

# ── k6 ──

# Mengirim isi stdin menjadi berkas di server k6 (lewat SSM, gzip+base64).
kirim_k6() { $DEPLOY jalankan k6 "mkdir -p $(dirname "$1") && echo $(gzip -c | base64 -w0) | base64 -d | gunzip > $1" >/dev/null; }

# Panggil sekali sebelum k6run: menyiapkan server k6 atau memeriksa k6 lokal.
siapkan_k6() {
  if (( K6_JAUH )); then
    $DEPLOY k6
    JAUH="/opt/k6/$(basename "$OUT")"
    local f
    for f in loadtest/*.js; do kirim_k6 "/opt/k6/$(basename "$f")" < "$f"; done
  else
    command -v "$K6" >/dev/null || { echo "k6 tidak ditemukan (set K6=/path/k6)"; return 1; }
  fi
}

# k6run <nama> <skrip> [-e K=V ...]  -> $OUT/<nama>.txt (ringkasan), .json, .log
k6run() {
  local nama="$1" skrip="$2"; shift 2
  local -a arg=(-e "BASE_URL=$TARGET" -e "TOKENS=$TOKENS" -e "IDS=${IDS:-}" "$@")
  # k6 keluar bukan nol bila ambang SLO terlewati; itu hasil uji, bukan kegagalan skrip.
  if (( K6_JAUH )); then
    kirim_k6 "$JAUH/$nama.sh" <<EOF
#!/bin/bash
ulimit -n 65535
/usr/local/bin/k6 run --quiet --log-output=file=$JAUH/$nama.log --summary-export=$JAUH/$nama.json$(printf ' %q' "${arg[@]}") /opt/k6/$(basename "$skrip") > $JAUH/$nama.txt 2>&1
echo \$? > $JAUH/$nama.selesai
rm -f $JAUH/$nama.sh
EOF
    $DEPLOY jalankan k6 "setsid nohup bash $JAUH/$nama.sh >/dev/null 2>&1 < /dev/null & echo dimulai" >/dev/null
    local kode=""
    while [[ -z "$kode" ]]; do
      sleep 10
      kode="$($DEPLOY jalankan k6 "cat $JAUH/$nama.selesai 2>/dev/null || true" | tr -dc '0-9')" || kode=""
    done
    $DEPLOY jalankan k6 "tail -c 20000 $JAUH/$nama.txt" | tr -d '\r' > "$OUT/$nama.txt"
    $DEPLOY jalankan k6 "cat $JAUH/$nama.json" | tr -d '\r' > "$OUT/$nama.json"
    # Hanya baris penting dari log: SSM membatasi panjang keluaran.
    $DEPLOY jalankan k6 "grep -aoE '(GAGAL|TIDAK_SELESAI) [^\"]*' $JAUH/$nama.log 2>/dev/null | head -400 || true" | tr -d '\r' > "$OUT/$nama.log"
    [[ "$kode" == 0 ]] || echo "$nama: ambang SLO terlewati atau k6 gagal (lihat $OUT/$nama.txt)"
  else
    "$K6" run --quiet --log-output="file=$OUT/$nama.log" --summary-export="$OUT/$nama.json" "${arg[@]}" "$skrip" \
      > "$OUT/$nama.txt" 2>&1 || echo "$nama: ambang SLO terlewati atau k6 gagal (lihat $OUT/$nama.txt)"
  fi
}
