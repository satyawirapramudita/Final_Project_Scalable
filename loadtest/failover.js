// Lalu lintas tetap (baca dan tulis) selagi satu bagian sistem dimatikan.
// Dijalankan oleh loadtest/gagal.sh. Setiap request gagal dicatat beserta waktunya.

import http from 'k6/http';
import { Counter } from 'k6/metrics';

const BASE_URL = (__ENV.BASE_URL || 'http://localhost:8080').replace(/\/+$/, '');
const TOKENS = (__ENV.TOKENS || '').split(',').filter(Boolean);
const DURATION = __ENV.DURATION || '150s';

const jumlah = { baca: new Counter('baca_total'), tulis: new Counter('tulis_total') };
const gagal = { baca: new Counter('baca_gagal'), tulis: new Counter('tulis_gagal') };

function skenario(exec, rate) {
  return { executor: 'constant-arrival-rate', exec, rate, timeUnit: '1s', duration: DURATION, preAllocatedVUs: 40, maxVUs: 200 };
}

export const options = { scenarios: { baca: skenario('baca', 8), tulis: skenario('tulis', 2) } };

function catat(jenis, nama, res, harapan) {
  jumlah[jenis].add(1);
  if (res.status === harapan) return;
  gagal[jenis].add(1);
  console.log(`GAGAL ${Date.now()} ${jenis} ${nama} ${res.status}`);
}

function params(nama) {
  const token = TOKENS[(__VU - 1) % TOKENS.length];
  return {
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    timeout: '10s',
    tags: { name: nama },
  };
}

export function baca() {
  if (Math.random() < 0.5) {
    catat('baca', 'search', http.get(`${BASE_URL}/api/search?q=senja`, params('search')), 200);
  } else {
    catat('baca', 'daftar', http.get(`${BASE_URL}/api/poems`, params('daftar')), 200);
  }
}

export function tulis() {
  // Judul diawali "Stress AWS " agar ikut dihitung pemeriksaan integritas.
  const body = JSON.stringify({
    judul: `Stress AWS failover ${__VU}-${__ITER}-${Date.now()}`,
    isi: 'senja turun di cakrawala, rindu berlayar bersama angin',
    kategori: 'Alam',
  });
  catat('tulis', 'submit', http.post(`${BASE_URL}/api/poems`, body, params('submit')), 201);
}
