# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Halaman ini adalah terjemahan lengkap README berbahasa Inggris; [versi Inggris](README.md) adalah acuan. Terjemahan tidak mengubah antarmuka atau perintah aplikasi.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Tinjau skill sebelum digunakan.](assets/masthead.svg)

**[Mulai cepat](docs/quickstart.md) · [Penggunaan](docs/usage.md) · [Semua panduan](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Bagikan skill agen tanpa kehilangan kendali atas perubahan.**

Skill adalah kumpulan instruksi yang dapat digunakan kembali, seperti daftar periksa rilis atau panduan peninjauan kode. Skillstore memberi tim Anda katalog versi yang dihosting sendiri untuk dibandingkan dan ditinjau sebelum memasang. Pilih kapan memperbarui tiap agen dan pulihkan konfigurasi sebelumnya dari cadangan jika perubahan tidak cocok untuk Anda.

<a name="skillstore-in-action"></a>

## Skillstore dalam penggunaan

Jelajahi skill yang telah ditinjau dan lihat versi mana yang siap digunakan. Tangkapan layar desktop ini menampilkan registri demo. Katalog di peramban disertakan dalam rilis stabil.

![Katalog desktop Skillstore menampilkan tiga contoh skill dan versi yang telah ditinjau.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## Apa itu skill?

Skill dapat menyertakan berkas pendukung dan contoh selain instruksi. Katalog memungkinkan Anda memeriksa berkas dan instruksi tersebut sebelum memilih versi.

<a name="where-it-helps"></a>

## Kapan Skillstore membantu

- **Bagikan daftar periksa yang dapat digunakan seluruh tim.** Ajukan daftar periksa rilis Anda sekali. Peninjau dapat membaca versi yang diajukan, lalu menyetujuinya untuk katalog bersama. Rekan satu tim dapat melihat perubahan yang akan terjadi sebelum memasangnya.
- **Cegah perbaikan berlaku tanpa diduga.** Setelah rilis, seseorang mengusulkan langkah tambahan untuk menemukan catatan pemutakhiran yang belum ada. Peninjau dapat melihat perubahan secara tepat dan menerbitkan usulan tersebut sebagai versi baru. Rekan satu tim memilih kapan akan memperbarui.
- **Bereksperimen tanpa mengubah salinan milik tim.** Simpan hasil penulisan ulang skill peninjauan kode ke pustaka pribadi. Bandingkan dengan revisi sebelumnya, pulihkan revisi tersebut jika lebih disukai, atau ajukan versi tertentu untuk ditinjau saat siap dibagikan.

[Katalog di peramban](docs/usage.md#browse-the-registry-in-a-browser) digunakan untuk menjelajahi, membandingkan, dan meninjau skill. Pasang skill ke konfigurasi agen dengan [CLI atau harness yang terhubung](docs/quickstart.md#use-with-a-harness). Persetujuan mencatat keputusan peninjau tentang versi tersebut; persetujuan tidak menjamin perilaku agen.

<a name="quickstart"></a>

## Mulai cepat

**Linux:** untuk memasang Skillstore dan memulai layanan pengguna privatnya, jalankan perintah ini dalam sesi login systemd. Anda memerlukan `curl` dan, untuk rilis Python v0.3.0 yang telah diterbitkan, Python 3.11+ dan `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Buka URL yang dicetak dan masuk menggunakan token peninjau dari berkas privat. Registri mulai dalam keadaan kosong, siap menampung skill Anda. Sudah memasang melalui Homebrew? [Gunakan kembali CLI tersebut untuk layanan](docs/quickstart.md#use-a-homebrew-installed-cli).

**Hanya CLI (Linux atau macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Perintah ini memasang CLI tanpa layanan, seperti [Homebrew](docs/release-channels.md). Di macOS, inisialisasi registri sebelum mengikuti [pengaturan LaunchAgent](docs/usage.md#macos-launchd).

[Periksa versi yang terpasang](docs/quickstart.md#install-the-stable-release). Opsi Python `--version` tersedia pada build dari kode sumber yang lebih baru; rilis v0.3.0 yang telah diterbitkan belum memiliki opsi tersebut.

[Jalankan registri privat Anda sendiri](docs/quickstart.md#start-your-own-registry) · [Tambahkan skill pertama Anda](docs/quickstart.md#quickstart)

<a name="guides"></a>

## Panduan

- [Siapkan registri bersama](docs/usage.md#shared-registries)
- [Jelajahi skill di peramban](docs/usage.md#browse-the-registry-in-a-browser)
- [Cadangkan skill secara privat](docs/usage.md#tracking-only-mode)
- [Hubungkan harness](docs/quickstart.md#use-with-a-harness)

[Arsitektur](docs/ARCHITECTURE.md) · [Dukungan dan pemeriksaan rilis](docs/support.md)

*Bagian dari [infrastruktur tim agen Soulsteads](https://github.com/soulsteads/soulsteads); gunakan Skillstore secara mandiri dengan CLI yang terdokumentasi atau harness yang kompatibel.*

<a name="license"></a>

## Lisensi

Skillstore dan skill `manage-skills` yang disertakan dilisensikan menggunakan [Apache License 2.0](LICENSE). Skill yang didistribusikan melalui registri tetap menggunakan lisensinya masing-masing.

Lihat [kanal rilis](docs/release-channels.md) untuk arsip native, Debian, Homebrew, serta pratinjau Rust yang harus diaktifkan secara eksplisit.

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
