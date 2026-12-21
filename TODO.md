# TODO Katalog Agen

Urutan prioritas (disepakati 13 Nov 2026):

1. [x] Ganti token GitHub dengan token tanpa scope (selesai 13 Nov 2026, scope kosong terverifikasi). Sisa: user menghapus token lama di github.com/settings/tokens.
2. [x] Commit pertama ke Git + cadangan database. Kode di github.com/BagusFary/agentloadout (privat, deploy key). Cadangan: WAL + transaksi, `scripts/backup.py` (7 harian + 4 mingguan, sebelum tiap fetch), `scripts/restore.py`, uji pemulihan lulus (13 Nov). Opsional nanti: salinan ke luar laptop (PC via Tailscale / repo privat).
9. [ ] Rapikan untuk rilis publik: pindahkan path/ID agen/alamat ke config (.env), README bahasa Inggris, LICENSE, fitur OpenBot opsional.
3. [x] Sinkronisasi status "Terpasang" dengan MCP/skill yang benar-benar terpasang di OpenBot.
4. [x] Tombol Update dan Nyala/Mati (contoh: MCP `rea`, 255 tool).
5. [x] Uji alur yang belum dicoba: pasang skill, pasang aplikasi, tombol Lepas.
6. [x] Login lebih kuat: verifikasi dua langkah, atau Pasang/Lepas hanya lewat Tailscale.
7. [x] Kualitas data: label risiko & kategori, terjemahan deskripsi ke Indonesia, pecah repo multi-skill per skill, repo tanpa topik GitHub.
8. [x] Bagian "Baru minggu ini" (setelah 7 hari data bintang terkumpul).

Catatan: web hanya hidup selama laptop HomeLab Soulmate menyala.

## Installer 1 perintah: sisa QA (21 Des 2026)

- [ ] Q3: tiap pasang ulang menambah cadangan mcp.json dan skill di `config-backups` walau isinya tidak berubah (2x pasang ulang = 6 file). Lewati cadangan bila isi sama, atau batasi jumlahnya.
- [ ] Q4: doctor di akhir installer memeriksa port web default 8787. Di komputer yang sudah menjalankan Agent Loadout lain (mis. instance pribadi) doctor mengetuk web itu dan melaporkan "dipakai Agent Loadout (web berjalan)", padahal bukan milik instalasi ini. Pilihan: doctor membandingkan folder data web yang berjalan dengan folder datanya sendiri, atau installer memberi tahu port mana yang dicek.
- [ ] Utang kontras seluruh aplikasi: teks putih tombol primer di atas `--accent` 4,01:1 (terang) dan
  3,64:1 (gelap), di bawah 4,5:1 (axe color-contrast). Sama di katalog dan wizard karena dari token
  global; diperbaiki sekali untuk semuanya, bukan di T3 (keputusan Mba Dinda, review UI T3).
- [ ] Belum teruji di mesin sungguhan: `install.sh` di macOS (git dari Xcode CLT, `~/Library/...`),
  `install.ps1` di Windows dengan PowerShell 5.1 dan 7 (PATH dari registry, folder tool uv, junction),
  dan `install.sh` di terminal manusia sungguhan (kode hanya diuji lewat pty dan seam tes).
- [ ] Wizard PIN di web untuk macOS dan Windows: sekarang hanya Linux, karena pemeriksaan proses peminta
  butuh `/proc`. macOS/Windows tetap `agentloadout set-pin`. Butuh cara lain memeriksa proses peminta
  sebelum wizard dibuka di sana.
- [ ] Atestasi snapshot katalog: unduhan hanya dicek sha256 dari manifest di rilis yang sama (bukan tanda
  tangan). Tambah atestasi build GitHub atau tanda tangan, lalu verifikasi di klien. Installer uv dari
  Astral juga belum dicek checksum-nya.
- [ ] Rilis: perintah install di README menunjuk `v0.6.0`, padahal tag itu belum memuat `install.sh` /
  `install.ps1` (404 sampai rilis berikutnya). Commit rilis mengganti versi di README bersama pyproject dan
  installer (RELEASING.md langkah 4; `tests/test_packaging.py` memeriksanya), lalu cek URL 200 setelah tag.
- [ ] Opsional (catatan Mba Dinda, review ulang T3): jarak catatan kaki ke tombol "Buka katalog" di layar
  "Penyiapan tidak tersedia di sini" agak rapat (6px).
- [ ] Celah W1 yang diterima (review Mas Adit seq 1392, S1): pemeriksaan penanda agen di proses induk
  (`pin-code`, `set-pin`, `set-password`, wizard) hanya gagal-tertutup untuk proses itu sendiri. Induk yang
  tak terbaca (pengguna lain seperti `sshd`, atau proses yang memanggil `prctl(PR_SET_DUMPABLE, 0)`)
  dianggap lolos, karena menolaknya berarti menolak semua login SSH. Jalan pintas yang diterima: `setsid -f`
  / terminal baru dengan env bersih, dan induk non-dumpable. Pengaman utama tetap kode terminal dan PIN.
- [ ] S2 (review Mas Adit seq 1392, untuk dinilai Mas Naafi): di Linux selama PIN belum ada, `/` dan
  `/index.html` selalu menampilkan wizard, jadi tombol "Buka katalog" di layar "Penyiapan tidak tersedia di
  sini" kembali ke layar yang sama. Belum diubah.

## Catatan 13 Nov 2026 (malam)
- 3: `scripts/sync_state.py` + routine harian membaca daftar MCP/skill OpenBot.
- 4: `scripts/check_updates.py` (npm/PyPI/commit git); tombol Update, Nyala/Mati (MCP & skill), Lepas.
- 5: skill frontend-design dipasang ke 6 agen lalu dilepas; jalur aplikasi npm butuh `--prefix ~/.local`.
- 6: aksi hanya dari tailnet (header identitas Tailscale; Funnel ditolak 403). Publik hanya melihat.
- 7: deskripsi diterjemahkan (ekspor/impor oleh Noah), daftar skill per folder + pasang per skill,
  kategori berbasis skor, pencarian repo tanpa topik dengan filter relevansi.
- 8: "Baru minggu ini" (repo ≤ 21 hari); "Naik minggu ini" muncul otomatis setelah ada data 7 hari.
- Deskripsi per skill (≈3.700) belum diterjemahkan; hanya deskripsi repo.

## Agent Loadout sebagai MCP + CLI (14 Nov 2026)
Selesai: paket Python `agentloadout`, adapter Claude Code/Codex/Cursor/Gemini/OpenCode/OpenBot,
MCP server 10 tool, rencana + persetujuan manusia (web/terminal), inspect_repo, setup/uninstall sekali
perintah, web on-demand, skill panduan, README Inggris, LICENSE MIT. Uji: e2e MCP + instalasi bersih lolos.

Sisa:
- [x] Instal lewat GitHub tanpa PyPI (v0.2.0): `uv tool install git+…@v0.2.0` lalu `setup --yes`. Nama `agentloadout` di PyPI milik proyek lain, jadi tidak ada rilis PyPI.
- [ ] Uji di macOS dan Windows (lokasi config & `which` di Windows).
- [ ] Tampilan web berbahasa Inggris / dua bahasa untuk publik.
- [x] Catatan pribadi instance (PLAYBOOK, PERSONAL) tidak lagi di-track git (v0.2.0): tetap di folder docs/ lokal, cadangan di luar repo. Riwayat git lama masih memuatnya.
- [ ] Pasang aplikasi (kind=app) otomatis — sekarang hanya mode salin.

## v0.2.0: instal lewat agen + PIN persetujuan (14 Nov 2026)
- Instal dari GitHub dengan `uv tool install`; mode uvx ditolak (nama PyPI dipakai proyek lain).
- `setup`/`uninstall` tanpa terminal wajib `--yes` (exit 2); `setup --token-from-env`.
- PIN persetujuan (`agentloadout set-pin`), wajib untuk approve di CLI dan web; terkunci 15 menit setelah 5 PIN salah.
- Refresh katalog di proses terpisah dengan kunci PID; tanpa token: README dari raw, item "belum diperiksa" saat kuota habis, simpan per batch.
- Uninstall hanya melepas skill panduan yang dipasang setup.
- Tes pytest (`uv run pytest`).

## v0.3.0: password web, lupa password/PIN, alur instal (15 Nov 2026)
- `agentloadout set-password [--reset|--off]`: hash scrypt di `web_password.json`; menang atas `password_file` lama.
- Gerbang akses luar (`request_scope`): selain lokal murni wajib password; header identitas Tailscale tidak memberi hak; Funnel hanya-lihat; `/api/install` ikut gerbang.
- Cookie per instance (`al_sesi_<id>`), `Secure` hanya lewat HTTPS; keluar dari semua perangkat; halaman Keamanan.
- `set-pin --reset`; PIN punya `gen`/`set_by`/`reset_at`; persetujuan lama dicabut; banner "PIN direset" 7 hari.
- OpenBot: `setup` di shell OpenBot = `--to openbot` (instruksi `openbot.save_mcp_server`); status `awaiting_agent` + tool `report_agent_step`.
- Port: `instance_id`, `ui.json`, pindah otomatis bila port terpakai (kecuali `--port`/`AGENTLOADOUT_PORT`).
- Backlog: token di URL lokal (K1-B), PIN untuk `/api/install`, uji Windows/macOS, Safari + cookie Secure, header Cloudflare Tunnel.

## v0.4.0 tahap 1: menu token GitHub + indikator pengambilan katalog (16 Nov 2026)
- Pengaturan web: token GitHub (simpan & uji, uji, hapus; sumber aktif, jenis, …4 karakter, kedaluwarsa) + Keamanan.
- Urutan token: GITHUB_TOKEN > GITHUB_TOKEN_FILE > token yang dikelola (`<data>/github_token`) > token_file config.
- CLI `agentloadout set-token [--from-env|--test|--clear]`; `where` menampilkan sumber aktif.
- Indikator: status berjalan dari kunci refresh, tahap/n/total/mulai/perkiraan/menunggu kuota, banner gagal, ringkasan, label "Belum diperiksa" + filter.
- Tombol "Perbarui sekarang" (jeda 15 menit); `scripts/collect.py` memakai kunci yang sama.
- Cadangan pertama hari itu tidak tertimpa; log web tanpa query string.
- Tahap 2 (fitur upgrade Agent Loadout) menyusul di branch yang sama.
