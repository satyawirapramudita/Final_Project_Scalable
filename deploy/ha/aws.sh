# Versi tanpa titik kegagalan tunggal untuk deploy sandbox: 5 server + ALB.
# Tidak dijalankan sendiri; di-source oleh deploy/sandbox/deploy.sh bila HA=1:
#
#   HA=1 BRANCH=<cabang yang sudah di-push> bash deploy/sandbox/deploy.sh buat
#
#   Browser ─▶ CloudFront ─┬─ /*     ─▶ S3
#                          └─ /api/* ─▶ ALB ─┬─▶ app-1 (zona a)
#                                            └─▶ app-2 (zona b)
#   data-1 (zona a), data-2 (zona b), data-3 (zona c):
#       masing-masing satu node MySQL, Redis + Sentinel, dan RabbitMQ
#
# Fungsi di sini menimpa fungsi bernama sama di deploy.sh.

dc_data="docker compose -f docker-compose.yml -f deploy/ha/compose.ha.yml -f deploy/ha/compose.data.yml"

# .env: sama untuk kelima server.
eval "env_server_dasar() $(declare -f env_server | sed '1d')"
env_server() {
  env_server_dasar 127.0.0.1 | grep -vE '^(MYSQL_HOST|MYSQL_PORT|REDIS_HOST|RABBITMQ_HOSTS)='
  local d1 d2 d3; read -r d1 d2 d3 <<< "$(baca data_ips)"
  cat <<EOF
MYSQL_HOST=mysql-router
MYSQL_PORT=6446
REDIS_HOST=redis-proxy
RABBITMQ_HOSTS=$d1:5672,$d2:5672,$d3:5672
HA_D1=$d1
HA_D2=$d2
HA_D3=$d3
HA_REDIS1_IP=$d1
HA_REDIS2_IP=$d2
HA_REDIS3_IP=$d3
HA_SENTINEL1_IP=$d1
HA_SENTINEL2_IP=$d2
HA_SENTINEL3_IP=$d3
EOF
}

user_data_ha() {  # user_data_ha <peran> [nomor] [app2_ip]
  local envb64
  envb64="$(env_server | tr -d '\r' | base64 | tr -d '\n')"
  cat <<EOF
#!/bin/bash
set -euxo pipefail
exec > >(tee -a /var/log/poetify-bootstrap.log) 2>&1
for i in \$(seq 10); do dnf install -y git && break; sleep 15; done
git clone --depth 1 -b "$BRANCH" "$REPO" /opt/poetify
echo "$envb64" | base64 -d > /opt/poetify/.env
chmod 600 /opt/poetify/.env
ROLE="$1" NODE="${2:-}" APP2_IP="${3:-}" bash /opt/poetify/deploy/sandbox/bootstrap.sh
EOF
}

# IP privat server data ditentukan di muka (alamat ke-101..103 subnet masing-masing),
# karena tiap node harus tahu alamat dua node lainnya sejak pertama menyala.
ip_ke() { python3 -c 'import ipaddress,sys; print(ipaddress.ip_network(sys.argv[1])[int(sys.argv[2])])' "$1" "$2" | tr -d '\r'; }

server() {
  rahasia
  : > "$STATE/ha"
  langkah "Jaringan"
  local vpc sg i
  local -a subnet cidr dip
  vpc="$(aws_ ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)"
  for i in a b c; do
    read -r s c <<< "$(aws_ ec2 describe-subnets --filters Name=vpc-id,Values="$vpc" Name=default-for-az,Values=true \
      Name=availability-zone,Values="$REGION$i" --query 'Subnets[0].[SubnetId,CidrBlock]' --output text | tr -d '\r')"
    subnet+=("$s"); cidr+=("$c")
  done
  sg="$(aws_ ec2 describe-security-groups --filters Name=group-name,Values="$TAG" Name=vpc-id,Values="$vpc" \
    --query 'SecurityGroups[0].GroupId' --output text)"
  if [[ "$sg" == "None" ]]; then
    sg="$(aws_ ec2 create-security-group --group-name "$TAG" --description "Poetify sandbox" --vpc-id "$vpc" \
      --query GroupId --output text)"
    aws_ ec2 authorize-security-group-ingress --group-id "$sg" \
      --ip-permissions "IpProtocol=-1,UserIdGroupPairs=[{GroupId=$sg}]" >/dev/null
    aws_ ec2 authorize-security-group-ingress --group-id "$sg" --protocol tcp --port 80 --cidr 0.0.0.0/0 >/dev/null
    aws_ ec2 authorize-security-group-ingress --group-id "$sg" --protocol tcp --port 22 --cidr 0.0.0.0/0 >/dev/null
  fi
  simpan sg "$sg"; simpan vpc "$vpc"; simpan subnets "${subnet[*]}"
  simpan ami "$(aws_ ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
    --query Parameter.Value --output text)"
  for i in 0 1 2; do dip+=("$(ip_ke "${cidr[$i]}" 101)"); done
  simpan data_ips "${dip[*]}"

  langkah "Tiga server data (zona a, b, c)"
  local id
  for i in 1 2 3; do
    id="$(aws_ ec2 run-instances --image-id "$(baca ami)" --instance-type "$TYPE" \
      --subnet-id "${subnet[$((i-1))]}" --private-ip-address "${dip[$((i-1))]}" \
      --security-group-ids "$sg" --key-name vockey --iam-instance-profile Name=LabInstanceProfile \
      --block-device-mappings '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":30,"VolumeType":"gp3"}}]' \
      --metadata-options HttpTokens=required,HttpEndpoint=enabled \
      --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$TAG-data-$i},{Key=Project,Value=$TAG}]" \
      --user-data "$(user_data_ha ha-data "$i")" --query 'Instances[0].InstanceId' --output text)"
    simpan "data$i" "$id"; echo "data-$i $id (${dip[$((i-1))]})"
  done

  langkah "Dua server aplikasi (zona a, b)"
  local app1 app2 a2ip
  app2="$(luncurkan app-2 "${subnet[1]}" "$(user_data_ha ha-app)")"; simpan app2 "$app2"
  aws_ ec2 wait instance-running --instance-ids "$app2"
  a2ip="$(ip_privat "$app2")"
  app1="$(luncurkan app-1 "${subnet[0]}" "$(user_data_ha ha-app1 "" "$a2ip")")"; simpan app1 "$app1"
  aws_ ec2 wait instance-running --instance-ids "$app1"
  echo "app-1 $app1, app-2 $app2"
}

id_peran() {
  case "$1" in
    data|data-1) baca data1 ;; data-2) baca data2 ;; data-3) baca data3 ;;
    app-1|app1) baca app1 ;; app-2|app2) baca app2 ;; k6) baca k6 ;; *) echo "$1" ;;
  esac
}

tunggu_bootstrap() {  # tunggu_bootstrap <peran>...
  local peran id ok t0=$SECONDS
  for peran in "$@"; do
    id="$(id_peran "$peran")"
    until aws_ ssm describe-instance-information --filters "Key=InstanceIds,Values=$id" \
        --query 'InstanceInformationList[0].PingStatus' --output text 2>/dev/null | grep -q Online; do sleep 10; done
    while :; do
      ok="$(ssm "$id" 'test -f /opt/poetify/.bootstrap-ok && echo SELESAI || (tail -1 /var/log/poetify-bootstrap.log 2>/dev/null | cut -c1-100)' 2>/dev/null | head -1 || true)"
      printf '\r[%4ds] %-6s %-100s' $((SECONDS - t0)) "$peran" "$ok"
      [[ "$ok" == SELESAI ]] && break
      (( SECONDS - t0 > 3000 )) && { echo; echo "Bootstrap $peran terlalu lama"; return 1; }
      sleep 20
    done
    echo
  done
}

tunggu() {
  langkah "Menunggu server data"
  tunggu_bootstrap data-1 data-2 data-3
  langkah "Membentuk klaster MySQL"
  local i
  for i in 1 2 3; do ssm "$(id_peran "data-$i")" "cd /opt/poetify && bash deploy/ha/klaster.sh siapkan $i"; done
  ssm "$(baca data1)" "cd /opt/poetify && bash deploy/ha/klaster.sh bentuk && bash deploy/ha/klaster.sh skema"
  ssm "$(baca data1)" "cd /opt/poetify && bash deploy/ha/klaster.sh status"
  langkah "Menunggu server aplikasi (build image ±15-25 menit)"
  tunggu_bootstrap app-2 app-1
  buat_alb
}

buat_alb() {
  langkah "Application Load Balancer di depan app-1 dan app-2"
  local tg alb
  tg="$(aws_ elbv2 create-target-group --name "$TAG-tg" --protocol HTTP --port 80 --vpc-id "$(baca vpc)" \
    --health-check-path /health --health-check-interval-seconds 10 --healthy-threshold-count 2 \
    --unhealthy-threshold-count 2 --query 'TargetGroups[0].TargetGroupArn' --output text)"
  simpan tg "$tg"
  aws_ elbv2 register-targets --target-group-arn "$tg" --targets Id="$(baca app1)" Id="$(baca app2)"
  # shellcheck disable=SC2046
  alb="$(aws_ elbv2 create-load-balancer --name "$TAG-alb" --type application --scheme internet-facing \
    --subnets $(baca subnets) --security-groups "$(baca sg)" --query 'LoadBalancers[0].LoadBalancerArn' --output text)"
  simpan alb "$alb"
  aws_ elbv2 create-listener --load-balancer-arn "$alb" --protocol HTTP --port 80 \
    --default-actions Type=forward,TargetGroupArn="$tg" >/dev/null
  simpan alb_dns "$(aws_ elbv2 describe-load-balancers --load-balancer-arns "$alb" --query 'LoadBalancers[0].DNSName' --output text | tr -d '\r')"
  aws_ elbv2 wait load-balancer-available --load-balancer-arns "$alb"
  aws_ elbv2 wait target-in-service --target-group-arn "$tg"
  echo "ALB siap: http://$(baca alb_dns)/"
}

kbbi_status() {
  ssm "$(baca app1)" "tail -3 /var/log/poetify-kbbi.log 2>/dev/null || echo 'log import belum ada'"
  ssm "$(baca data1)" "cd /opt/poetify; R=\$(grep ^MYSQL_ROOT_PASSWORD= .env | cut -d= -f2)
docker exec puisi-mysql-1 mysql -uroot -p\"\$R\" -hlocalhost -N -e \"SELECT CONCAT(COUNT(*), ' dari ±$KBBI_ENTRI entri') FROM kbbi_db.kbbi_entries WHERE dataset_version = '$KBBI_VERSION'\" 2>/dev/null"
}

uji() {
  local cf alb
  cf="$(baca cf_dns)"; alb="$(baca alb_dns)"
  langkah "Smoke test"
  printf '%-32s %s\n' "ALB /health" "$(curl -s -o /dev/null -m 10 -w '%{http_code}' "http://$alb/health")"
  aws_ elbv2 describe-target-health --target-group-arn "$(baca tg)" \
    --query 'TargetHealthDescriptions[].[Target.Id,TargetHealth.State]' --output text
  if [[ -n "$cf" ]]; then
    printf '%-32s %s\n' "CloudFront / (S3)" "$(curl -s -o /dev/null -m 15 -w '%{http_code}' "https://$cf/")"
    printf '%-32s %s\n' "CloudFront /api/search" "$(curl -s -o /dev/null -m 15 -w '%{http_code}' "https://$cf/api/search?q=a")"
  fi
}

info() {
  echo "CloudFront : https://$(baca cf_dns)/"
  echo "ALB        : http://$(baca alb_dns)/"
  local p id
  for p in app-1 app-2 data-1 data-2 data-3 k6; do
    id="$(id_peran "$p")"
    [[ -n "$id" ]] && printf '%-6s %s  publik %s  privat %s\n' "$p" "$id" "$(ip_publik "$id")" "$(ip_privat "$id")"
  done
}

eval "hapus_dasar() $(declare -f hapus | sed '1d')"
hapus() {
  local alb tg; alb="$(baca alb)"; tg="$(baca tg)"
  if [[ -n "$alb" ]]; then
    aws_ elbv2 delete-load-balancer --load-balancer-arn "$alb"
    aws_ elbv2 wait load-balancers-deleted --load-balancer-arns "$alb"
    sleep 30   # antarmuka jaringan ALB dilepas belakangan
  fi
  [[ -n "$tg" ]] && { aws_ elbv2 delete-target-group --target-group-arn "$tg" || true; }
  hapus_dasar
}
