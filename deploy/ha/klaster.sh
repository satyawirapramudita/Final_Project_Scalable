#!/usr/bin/env bash
# Membentuk MySQL InnoDB Cluster 3 node dan mengisi skema.
#
#   bash deploy/ha/klaster.sh siapkan 1     di host tempat mysql-1 berjalan (ulangi untuk 2, 3)
#   bash deploy/ha/klaster.sh bentuk        di host mysql-1, sesudah ketiganya disiapkan
#   bash deploy/ha/klaster.sh skema         di host primary, sekali, sesudah klaster terbentuk
#   bash deploy/ha/klaster.sh status        di host mana pun:  klaster.sh status [N]
#   bash deploy/ha/klaster.sh pulihkan      sesudah SEMUA node pernah mati bersamaan
#
# Password akun klaster = MYSQL_ROOT_PASSWORD (hanya terjangkau di jaringan internal).
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."

P="$(grep ^MYSQL_ROOT_PASSWORD= .env | cut -d= -f2- | tr -d '\r"')"

tunggu() {  # tunggu <N>
  local t0=$SECONDS
  until [[ "$(docker inspect -f '{{.State.Health.Status}}' "puisi-mysql-$1" 2>/dev/null)" == healthy ]]; do
    (( SECONDS - t0 > 600 )) && { echo "mysql-$1 tidak sehat"; return 1; }
    sleep 3
  done
}

# shell_js <N> <akun@host> <kode JavaScript>
shell_js() {
  docker exec -i "puisi-mysql-$1" mysqlsh --js --no-wizard --quiet-start=2 --uri "$2" --password="$P" -e "$3" 2>&1 \
    | grep -v -E 'Using a password|Cannot set LC_ALL' || true
}

case "${1:-}" in
  siapkan)
    n="$2"; tunggu "$n"
    # Membuat akun 'klaster' tanpa dicatat di binlog, lalu restart bila ada setelan yang diminta.
    docker exec "puisi-mysql-$n" mysqlsh --js --no-wizard --quiet-start=2 -uroot --password="$P" --socket=/var/lib/mysql/mysql.sock \
      -e "dba.configureInstance(null, {clusterAdmin: \"'klaster'@'%'\", clusterAdminPassword: '$P', restart: true})" 2>&1 \
      | grep -v -E 'Using a password|Cannot set LC_ALL' || true
    sleep 5; tunggu "$n"
    ;;
  bentuk)
    tunggu 1
    shell_js 1 klaster@mysql-1:3306 "
      var c;
      try { c = dba.getCluster(); print('klaster sudah ada\n'); }
      catch (e) { c = dba.createCluster('puisi'); }
      ['mysql-2', 'mysql-3'].forEach(function (h) {
        if (!c.status().defaultReplicaSet.topology[h + ':3306']) {
          c.addInstance('klaster:$P@' + h + ':3306', {recoveryMethod: 'clone'});
        }
      });
      print(c.status().defaultReplicaSet.statusText + '\n');"
    ;;
  skema)
    n="${2:-1}"; tunggu "$n"
    docker exec -i -e MYSQL_PWD="$P" "puisi-mysql-$n" mysql -uroot -hlocalhost < db/init.sql
    # Skrip yang sama dengan instalasi satu node: samakan password user dengan .env.
    docker exec -i "puisi-mysql-$n" sh < <(tr -d '\r' < db/02-env-passwords.sh)
    echo "skema dan user dibuat di mysql-$n (tersalin ke node lain)"
    ;;
  status)
    n="${2:-1}"
    docker exec -e MYSQL_PWD="$P" "puisi-mysql-$n" mysql -uroot -hlocalhost -N -e \
      "SELECT MEMBER_HOST, MEMBER_STATE, MEMBER_ROLE FROM performance_schema.replication_group_members ORDER BY MEMBER_HOST"
    ;;
  pulihkan)
    tunggu 1
    shell_js 1 klaster@mysql-1:3306 "dba.rebootClusterFromCompleteOutage('puisi', {force: false}); print('klaster dipulihkan\n');"
    ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
