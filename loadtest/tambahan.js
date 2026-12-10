// Uji beban untuk hal yang tidak diukur aws_stress.js. Dijalankan oleh loadtest/lengkap.sh.
//
//   SKENARIO=selesai  waktu dari submit sampai analisis selesai (status "done")
//   SKENARIO=besar    puisi berukuran maksimum (10.000 karakter)
//   SKENARIO=daftar   GET /api/poems saat satu pengguna punya makin banyak puisi

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const BASE_URL = (__ENV.BASE_URL || 'http://localhost:8080').replace(/\/+$/, '');
const TOKENS = (__ENV.TOKENS || '').split(',').filter(Boolean);
const SKENARIO = __ENV.SKENARIO || 'selesai';
const DURATION = __ENV.DURATION || '2m';
const VUS = Number(__ENV.VUS || 20);

const sampaiSelesai = new Trend('submit_sampai_selesai', true);
const tidakSelesai = new Counter('tidak_selesai_30dtk');
const waktuDaftar = {
  100: new Trend('daftar_100_puisi', true),
  500: new Trend('daftar_500_puisi', true),
  1000: new Trend('daftar_1000_puisi', true),
};

export const options = {
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
  setupTimeout: '10m',
  ...(SKENARIO === 'daftar'
    ? { vus: 1, iterations: 1, duration: '15m' }
    : { vus: VUS, duration: DURATION }),
  thresholds:
    SKENARIO === 'selesai'
      ? { submit_sampai_selesai: ['p(95)<5000'], tidak_selesai_30dtk: ['count==0'], http_req_failed: ['rate<0.01'] }
      : { http_req_failed: ['rate<0.01'] },
};

function header(token) {
  return { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
}

function submit(token, isi) {
  const res = http.post(
    `${BASE_URL}/api/poems`,
    // Judul diawali "Stress AWS " agar ikut dihitung pemeriksaan integritas.
    JSON.stringify({ judul: `Stress AWS ${__VU}-${__ITER}-${Date.now()}`, isi, kategori: 'Alam' }),
    { headers: header(token), tags: { name: 'POST /api/poems' } },
  );
  check(res, { 'submit 201': (r) => r.status === 201 });
  return res.status === 201 ? res.json('id_puisi') : null;
}

function tungguSelesai(token, id) {
  const mulai = Date.now();
  let terakhir = '';
  while (Date.now() - mulai < 30000) {
    const res = http.get(`${BASE_URL}/api/poems/${id}`, {
      headers: header(token),
      tags: { name: 'GET /api/poems/{id}' },
    });
    if (res.status === 200 && res.json('puisi.status') === 'done') {
      sampaiSelesai.add(Date.now() - mulai);
      return;
    }
    terakhir = res.status === 200 ? res.json('puisi.status') : `HTTP ${res.status}`;
    sleep(0.2);
  }
  tidakSelesai.add(1);
  // Dicatat agar bisa ditelusuri di log layanan sesudah uji.
  console.warn(`TIDAK_SELESAI id=${id} terakhir=${terakhir} mulai=${new Date(mulai).toISOString()}`);
}

const BARIS = 'senja turun di cakrawala, rindu berlayar bersama angin dan embun pagi\n';
const BESAR = BARIS.repeat(Math.floor(10000 / BARIS.length));

export default function () {
  const token = TOKENS[(__VU - 1) % TOKENS.length];

  if (SKENARIO === 'daftar') return daftar(token);

  const id = submit(token, SKENARIO === 'besar' ? BESAR : BARIS.repeat(4));
  if (id) tungguSelesai(token, id);
  sleep(1);
}

// Satu pengguna dengan 100, 500, lalu 1000 puisi. Cache daftar dihapus setiap ada
// puisi baru, jadi tiap pengukuran diawali satu submit agar yang diukur query-nya.
function daftar(token) {
  let punya = 0;
  for (const target of [100, 500, 1000]) {
    for (; punya < target; punya += 1) submit(token, BARIS.repeat(4));
    for (let i = 0; i < 20; i += 1) {
      submit(token, BARIS);
      punya += 1;
      const res = http.get(`${BASE_URL}/api/poems`, {
        headers: header(token),
        tags: { name: 'GET /api/poems' },
      });
      check(res, { 'daftar 200': (r) => r.status === 200 });
      waktuDaftar[target].add(res.timings.duration);
    }
  }
}
