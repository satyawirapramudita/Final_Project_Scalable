"""Data lama tidak boleh tersimpan di cache sesudah penghapusan (balapan cache-aside)."""

from services.poem.app import cache


def test_simpan_sesudah_dihapus_diabaikan(fake_redis):
    kunci = "cache:puisi:1"
    cap = cache.generation(kunci)          # pembaca mulai
    lama = {"status": "pending"}           # ...membaca data lama dari database
    cache.delete(kunci)                    # penulis commit lalu menghapus cache
    cache.set(kunci, lama, 300, cap)       # pembaca terlambat menyimpan
    assert cache.get(kunci) is None


def test_simpan_normal_tetap_terpakai(fake_redis):
    kunci = "cache:puisi:2"
    cache.delete(kunci)
    cache.set(kunci, {"status": "done"}, 300, cache.generation(kunci))
    assert cache.get(kunci) == {"status": "done"}


def test_entri_format_lama_dianggap_tidak_ada(fake_redis):
    fake_redis.set("cache:puisi:3", '{"status": "pending"}')
    assert cache.get("cache:puisi:3") is None
