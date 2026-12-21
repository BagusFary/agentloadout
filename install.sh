#!/bin/sh
# Agent Loadout installer for Linux and macOS (POSIX sh).
#
#   curl -fsSL https://raw.githubusercontent.com/BagusFary/agentloadout/v0.6.0/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/BagusFary/agentloadout/v0.6.0/install.sh | sh -s -- --uninstall [--purge]
#
# What it does: checks git, installs uv with the official Astral installer when missing, installs Agent
# Loadout VERSION with `uv tool install`, runs `agentloadout setup --yes`, downloads the ready-made catalog
# and ends with `agentloadout doctor`. Running it again updates an older install and skips the same version.
# --uninstall removes the MCP server from the agents and the program; the data folder (PIN, plans, catalog)
# stays unless --purge is given. uv itself is never removed.
#
# Safe for `curl | sh`: no questions (stdin is this script), every command reads /dev/null, and everything
# runs inside main(), called on the last line, so a half-downloaded script runs nothing. Never uses sudo and
# never edits shell profiles itself (the official uv installer may add ~/.local/bin to them).

VERSION="0.6.0"  # set by the release commit (tests/test_packaging.py checks it against pyproject.toml)
REPO="https://github.com/BagusFary/agentloadout"
SCRIPT_URL="https://raw.githubusercontent.com/BagusFary/agentloadout/v$VERSION/install.sh"
# the official uv installer, pinned to one uv release (the versioned URL never changes; its content is not
# checksummed here: a residual supply-chain risk shared with every `curl | sh` install of uv)
UV_VERSION="0.14.0"
UV_INSTALLER="https://astral.sh/uv/$UV_VERSION/install.sh"

say() { printf '%s\n' "$*"; }

log() { printf '%s\n' "$*" >>"$LOG" 2>/dev/null || :; }

# run a command with its output in the log only (the log never holds a token: no command here prints one)
run() {
  log "\$ $*"
  "$@" </dev/null >>"$LOG" 2>&1
}

paint() {  # paint <ansi code> <text>
  if [ -n "$COLOR" ]; then printf '\033[%sm%s\033[0m' "$1" "$2"; else printf '%s' "$2"; fi
}

step() {  # step <n> <label>: "[n/STEPS] label ......... " with the dots ending in the same column
  _s="[$1/$STEPS] $2 "
  while [ "${#_s}" -lt 37 ]; do _s="$_s."; done
  printf '%s ' "$_s"
}

ok() { if [ -n "${1:-}" ]; then say "$(paint 32 OK)  $1"; else say "$(paint 32 OK)"; fi; }

die() {  # die <problem> <fix>: what happened, what is safe, how to fix it
  say ""
  say "$(paint '1;31' "Pemasangan berhenti. $SAFE")"
  say "  Masalah  : $1"
  say "  Perbaiki : $2"
  say "  Bantuan  : salin 10 baris terakhir log ini (tanpa token) ke pengembang."
  [ "$LOG" = /dev/null ] || say "  Log      : $(show "$LOG")"
  exit 1
}

show() {  # a path with ~ for the home folder
  case $1 in "$HOME"/*) printf '~%s' "${1#"$HOME"}" ;; *) printf '%s' "$1" ;; esac
}

data_dir() {  # the same folder as agentloadout's paths.home_dir()
  if [ -n "${AGENTLOADOUT_HOME:-}" ]; then
    printf '%s' "$AGENTLOADOUT_HOME"
  elif [ "$OS" = Darwin ]; then
    printf '%s' "$HOME/Library/Application Support/agentloadout"
  else
    printf '%s' "${XDG_DATA_HOME:-$HOME/.local/share}/agentloadout"
  fi
}

# uv on PATH, or where the official installer puts it: the running shell does not see a fresh ~/.local/bin
find_uv() {
  for _c in "$(command -v uv 2>/dev/null)" "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/uv}" \
            "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/bin/uv}" "${XDG_BIN_HOME:+$XDG_BIN_HOME/uv}" \
            "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [ -n "$_c" ] && [ -x "$_c" ] && "$_c" --version </dev/null >/dev/null 2>&1; then
      UV=$_c
      return 0
    fi
  done
  return 1
}

install_uv() {
  log "uv tidak ditemukan: memasang dari installer resmi Astral ($UV_INSTALLER)"
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf "$UV_INSTALLER" </dev/null 2>>"$LOG" | sh >>"$LOG" 2>&1
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- "$UV_INSTALLER" </dev/null 2>>"$LOG" | sh >>"$LOG" 2>&1
  else
    log "curl dan wget tidak ada"
    return 1
  fi
  find_uv
}

git_works() {  # `git --version` must really run: on macOS /usr/bin/git can be a stub that opens an Xcode dialog
  _git=$(command -v git 2>/dev/null) || return 1
  if [ "$OS" = Darwin ] && [ "$_git" = /usr/bin/git ] && ! xcode-select -p >/dev/null 2>&1; then
    return 1
  fi
  "$_git" --version </dev/null >/dev/null 2>&1
}

git_hint() {
  if [ "$OS" = Darwin ]; then
    printf '%s' "pasang git (jalankan: xcode-select --install), lalu jalankan perintah install yang sama lagi."
  else
    printf '%s' "pasang git (Debian/Ubuntu: sudo apt install git, Fedora: sudo dnf install git), lalu jalankan perintah install yang sama lagi."
  fi
}

version_lt() {  # version_lt A B: true when X.Y.Z A is older than B
  _a=$1
  _b=$2
  for _i in 1 2 3; do
    _x=${_a%%.*}
    _y=${_b%%.*}
    _x=${_x%%[!0-9]*}
    _y=${_y%%[!0-9]*}
    [ "${_x:-0}" -lt "${_y:-0}" ] && return 0
    [ "${_x:-0}" -gt "${_y:-0}" ] && return 1
    case $_a in *.*) _a=${_a#*.} ;; *) _a=0 ;; esac
    case $_b in *.*) _b=${_b#*.} ;; *) _b=0 ;; esac
  done
  return 1
}

installed_version() {
  [ -x "$AL" ] || return 0
  "$AL" --version </dev/null 2>/dev/null | sed -n 's/^agentloadout \([0-9][0-9.]*\).*/\1/p'
}

install_failed() {  # explain a failed `uv tool install` from the end of the log
  _tail=$(tail -n 30 "$LOG" 2>/dev/null)
  case $_tail in
    *"Git executable not found"* | *"git: not found"*)
      die "git belum terpasang." "$(git_hint)" ;;
    *"resolve host"* | *"Could not resolve"* | *"dns error"* | *"Connection refused"* | *"onnection reset"* | \
    *"timed out"* | *"Failed to fetch"* | *"Network is unreachable"* | *"network"*)
      die "tidak bisa mengunduh dari github.com (koneksi terputus)." \
          "periksa internet, lalu jalankan perintah install yang sama lagi." ;;
    *)
      die "uv tool install gagal." "baca log di bawah, lalu jalankan perintah install yang sama lagi." ;;
  esac
}

summary_counts() {  # "<ok> <warnings> <failures>" from the doctor's last line
  printf '%s\n' "$DOCTOR" | sed -n 's/^Hasil: \([0-9]*\) OK, \([0-9]*\) peringatan, \([0-9]*\) gagal\..*/\1 \2 \3/p'
}

do_install() {
  SAFE="Belum ada yang diubah di agen Anda."
  step 1 "Memeriksa uv dan git"
  if ! git_works; then
    say "$(paint 31 GAGAL)"
    die "git belum terpasang." "$(git_hint)"
  fi
  UV_NOTE=
  if ! find_uv; then
    if ! install_uv; then
      say "$(paint 31 GAGAL)"
      die "uv tidak bisa dipasang otomatis." "pasang uv sendiri: https://docs.astral.sh/uv/ lalu jalankan lagi."
    fi
    UV_NOTE="uv dipasang dari installer resmi Astral"
  fi
  ok "$UV_NOTE"
  log "uv: $UV"

  BIN=$("$UV" tool dir --bin </dev/null 2>>"$LOG")
  [ -n "$BIN" ] || die "uv tidak menyebutkan folder program (uv tool dir --bin)." "jalankan perintah install yang sama lagi."
  AL="$BIN/agentloadout"
  CUR=$(installed_version)
  [ -n "$CUR" ] && SAFE="Agent Loadout lama tetap dipakai."

  step 2 "Memasang Agent Loadout $VERSION"
  if [ "$CUR" = "$VERSION" ]; then
    ok "sudah versi ini"
  elif [ -n "$CUR" ] && version_lt "$VERSION" "$CUR"; then
    ok "versi $CUR lebih baru, dibiarkan"
  else
    _force=
    [ -e "$AL" ] && _force=--force
    if ! run "$UV" tool install $_force "git+$REPO@v$VERSION"; then
      say "$(paint 31 GAGAL)"
      install_failed
    fi
    CUR=$(installed_version)
    if [ -z "$CUR" ]; then
      say "$(paint 31 GAGAL)"
      die "perintah agentloadout tidak ada setelah dipasang ($(show "$AL"))." "jalankan perintah install yang sama lagi."
    fi
    ok
  fi

  step 3 "Mendaftarkan ke agen"
  _out=$("$AL" setup --yes </dev/null 2>&1)
  _rc=$?
  log "\$ $AL setup --yes (kode $_rc)"
  log "$_out"
  if [ "$_rc" != 0 ]; then
    say "$(paint 31 GAGAL)"
    SAFE="Perintah agentloadout sudah terpasang, tapi belum terdaftar di agen mana pun."
    case $_out in
      *"Tidak ada harness"*)
        die "tidak ada aplikasi agen AI yang didukung di komputer ini (Claude Code, Codex, Cursor, Gemini CLI, OpenCode, OpenBot)." \
            "pasang salah satu agen itu, lalu jalankan perintah install yang sama lagi." ;;
      *) die "pendaftaran ke agen gagal (agentloadout setup)." "baca log di bawah, lalu jalankan perintah install yang sama lagi." ;;
    esac
  fi
  HARN=$(printf '%s\n' "$_out" | sed -n "s/^MCP 'agentloadout' akan didaftarkan ke: //p")
  MCPCMD=$(printf '%s\n' "$_out" | sed -n 's/^  perintah: //p')
  ok "$HARN"

  step 4 "Mengunduh katalog"
  _out=$("$AL" refresh --snapshot </dev/null 2>&1)
  _rc=$?
  log "\$ $AL refresh --snapshot (kode $_rc)"
  log "$_out"
  CAT_NOTE=
  if [ "$_rc" = 0 ]; then
    ok "$(printf '%s\n' "$_out" | sed -n 's/^Katalog: //p')"
  else
    say "$(paint 33 PERINGATAN)"
    CAT_NOTE="Katalog siap pakai belum bisa diunduh atau tidak lolos pemeriksaan, jadi tidak dipakai. Jalankan lagi nanti; bila terus terjadi, katalog diambil langsung dari GitHub saat pertama dipakai."
  fi

  # this shell may not know uv's folder yet (fresh uv): doctor gets it on PATH, like a new terminal
  DOCTOR=$(PATH="${UV%/*}:$PATH" NO_COLOR=1 "$AL" doctor </dev/null 2>&1)
  log "\$ $AL doctor"
  log "$DOCTOR"
  print_summary
}

print_summary() {
  # MCP servers this script registered (OpenBot keeps its own list: only an OpenBot agent can register there)
  _n=0
  _openbot=
  _oldifs=$IFS
  IFS=,
  for _h in $HARN; do
    case $_h in *OpenBot*) _openbot=1 ;; *) _n=$((_n + 1)) ;; esac
  done
  IFS=$_oldifs
  _port=$(printf '%s\n' "$DOCTOR" | sed -n 's/.*Port web *\([0-9][0-9]*\) .*/\1/p' | head -n 1)
  : "${_port:=8787}"

  say ""
  say "$(paint '1;32' "Agent Loadout $CUR terpasang.")"
  say "  Terpasang : perintah agentloadout, server MCP di $_n agen, skill panduan"
  say "  Data di   : $(show "$DATA")"
  [ -n "$CAT_NOTE" ] && say "  Katalog   : $CAT_NOTE"
  if [ "$(command -v agentloadout 2>/dev/null)" != "$AL" ]; then
    _uvcmd=uv
    [ "$(command -v uv 2>/dev/null)" = "$UV" ] || _uvcmd=$UV
    say ""
    say "Perintah agentloadout belum dikenali di terminal ini. Jalankan sekali, lalu buka terminal baru:"
    say "  $_uvcmd tool update-shell"
  fi
  say ""
  say "$(paint 1 "Langkah berikutnya")"
  say "  1. Restart aplikasi agen Anda (tutup lalu buka lagi $HARN)."
  _pinwarn=$(printf '%s\n' "$DOCTOR" | grep -c '^ *PERINGATAN *PIN ')
  if [ "$_pinwarn" = 0 ]; then
    say "  2. PIN persetujuan sudah ada."
  elif [ "$(uname -s)" = Linux ]; then
    # The one-time code goes straight to this terminal (pin-code refuses a pipe, file or agent): never to $LOG.
    say "  2. Buat PIN persetujuan di browser komputer ini."
    say "       Jalankan dulu: agentloadout ui (biarkan terbuka), lalu buka alamat ini:"
    say "       Alamat : http://127.0.0.1:$_port"
    if [ -t 1 ]; then  # pin-code writes the code itself, straight to the terminal (never captured)
      printf '       Kode   : '
      if "$AL" pin-code --bare </dev/null 2>/dev/null; then
        log "kode penyiapan PIN dicetak ke terminal (tidak dicatat)"
      else
        say "(belum bisa dibuat di sini) Buat kode di terminal Anda: agentloadout pin-code"
      fi
    else
      say "       Buat kode di terminal Anda: agentloadout pin-code"
    fi
    say "       Kode ini hanya untuk Anda. Jangan berikan kode ini ke agen AI atau tempel ke chat."
    say "     Kode habis? Jalankan: agentloadout pin-code"
  else
    say "  2. Buat PIN persetujuan di terminal Anda sendiri (bukan lewat agen):"
    say "       agentloadout set-pin"
  fi
  say "  3. Minta agen: \"cari MCP server untuk ...\" di katalog."
  if [ -n "$_openbot" ]; then
    say ""
    say "OpenBot: skrip ini tidak bisa mendaftarkan MCP di OpenBot. Minta agen OpenBot Anda:"
    say "  \"Daftarkan MCP server agentloadout dengan perintah $MCPCMD lewat openbot.save_mcp_server,"
    say "   pasang skill panduan agentloadout, lalu periksa dengan openbot.list_mcp_servers.\""
  fi
  say ""
  _counts=$(summary_counts)
  _okn=${_counts%% *}
  _rest=${_counts#* }
  _warn=${_rest%% *}
  _fail=${_rest#* }
  if [ -z "$_counts" ] || [ "$_fail" != 0 ] || [ "$_warn" -gt "$_pinwarn" ]; then
    say "$DOCTOR"   # a problem besides the missing PIN: the full doctor output, one fix per line
  elif [ "$_pinwarn" != 0 ]; then
    say "Cek kesehatan: $_okn OK, $_warn peringatan (PIN belum dibuat, itu langkah 2)."
  else
    say "Cek kesehatan: $_okn OK, 0 peringatan."
  fi
  say "Jalankan ulang perintah install kapan saja untuk memperbarui. Hapus: curl -fsSL $SCRIPT_URL | sh -s -- --uninstall"
}

purge_ok() {  # never trust the data path: absolute, no "..", not /, HOME or above it, and holding our catalog.db
  case $DATA in /*) ;; *) return 1 ;; esac
  case /$DATA/ in */../*) return 1 ;; esac
  _real=$(cd -P -- "$DATA" 2>/dev/null && pwd -P) || return 1
  _home=$(cd -P -- "$HOME" 2>/dev/null && pwd -P) || return 1
  [ "$_real" != / ] && [ "$_real" != "$_home" ] || return 1
  case $_home/ in "$_real"/*) return 1 ;; esac
  [ -f "$_real/catalog.db" ]  # config.toml alone is too common to prove the folder is ours
}

do_uninstall() {
  SAFE="Belum ada yang dihapus."
  STEPS=2
  find_uv || UV=
  AL=
  if [ -n "$UV" ]; then
    BIN=$("$UV" tool dir --bin </dev/null 2>>"$LOG")
    [ -n "$BIN" ] && AL="$BIN/agentloadout"
  fi
  _openbot=
  if [ -n "$PURGE" ] && ! purge_ok; then  # checked before anything is removed
    die "folder data tidak aman untuk dihapus atau bukan folder data Agent Loadout: $DATA" \
        "hapus foldernya sendiri bila memang tidak dipakai lagi, atau jalankan tanpa --purge."
  fi
  if [ -n "$AL" ] && [ -x "$AL" ]; then
    step 1 "Melepas dari agen"
    _out=$("$AL" uninstall --yes </dev/null 2>&1)
    _rc=$?
    log "\$ $AL uninstall --yes (kode $_rc)"
    log "$_out"
    if [ "$_rc" != 0 ]; then
      say "$(paint 31 GAGAL)"
      die "agentloadout uninstall gagal." "baca log di bawah, lalu jalankan lagi dengan --uninstall."
    fi
    case $_out in *OpenBot*) _openbot=1 ;; esac
    ok
    SAFE="Agen sudah dilepas, programnya belum."
    step 2 "Menghapus program"
    if ! run "$UV" tool uninstall agentloadout; then
      say "$(paint 31 GAGAL)"
      die "uv tool uninstall agentloadout gagal." "baca log di bawah, lalu jalankan lagi dengan --uninstall."
    fi
    ok
  else
    say "Program agentloadout tidak terpasang lewat uv; tidak ada yang dilepas dari agen."
  fi
  if [ -n "$PURGE" ]; then
    LOG=/dev/null
    rm -rf -- "$DATA"
  fi
  say ""
  say "$(paint '1;32' "Agent Loadout dihapus.") uv tidak dihapus."
  if [ -n "$PURGE" ]; then
    say "  Data (PIN, rencana, katalog) di $(show "$DATA") juga dihapus."
  else
    say "  Data (PIN, rencana, katalog) tetap di: $(show "$DATA")"
    say "  Hapus juga datanya: curl -fsSL $SCRIPT_URL | sh -s -- --uninstall --purge"
  fi
  if [ -n "$_openbot" ]; then
    say "  OpenBot: minta agen OpenBot Anda melepas MCP agentloadout (openbot.remove_mcp_server) dan skill panduannya."
  fi
}

usage() {
  say "Pemakaian: curl -fsSL $SCRIPT_URL | sh [-s -- --uninstall [--purge]]"
  say "  (tanpa opsi)   pasang atau perbarui Agent Loadout $VERSION"
  say "  --uninstall    lepas dari agen dan hapus programnya; data (PIN, rencana) disimpan"
  say "  --purge        bersama --uninstall: hapus juga folder data"
}

main() {
  MODE=install
  PURGE=
  for _arg in "$@"; do
    case $_arg in
      --uninstall) MODE=uninstall ;;
      --purge) PURGE=1 ;;
      -h | --help) usage; return 0 ;;
      *) say "Opsi tidak dikenal: $_arg"; usage; return 2 ;;
    esac
  done
  if [ -n "$PURGE" ] && [ "$MODE" != uninstall ]; then
    say "--purge hanya bersama --uninstall."
    return 2
  fi
  STEPS=4
  COLOR=
  if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then COLOR=1; fi
  OS=$(uname -s 2>/dev/null)
  LOG=/dev/null
  if [ "$(id -u 2>/dev/null)" = 0 ]; then  # before any folder or log is made: sudo keeps HOME
    SAFE="Belum ada yang diubah."
    die "jangan jalankan dengan sudo atau sebagai root." "jalankan lagi sebagai pengguna biasa, tanpa sudo."
  fi
  DATA=$(data_dir)
  # the log lives in the data folder; uninstall never creates that folder
  case $DATA in /*) _mk=1 ;; *) _mk= ;; esac
  [ "$MODE" = uninstall ] && [ ! -d "$DATA" ] && _mk=
  if [ -n "$_mk" ] && mkdir -p "$DATA" 2>/dev/null; then
    LOG="$DATA/install.log"
    log ""
    log "=== install.sh $VERSION $MODE $(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null) ($OS)"
  fi
  if [ "$MODE" = uninstall ]; then do_uninstall; else do_install; fi
}

main "$@"
