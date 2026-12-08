# shellcheck shell=bash
# @file banner.sh
# @brief Login banner: fastfetch split in Hardware / Software, only for the admin's interactive SSH.

OMVE_FASTFETCH_CONF="/etc/xdg/fastfetch/config.jsonc"
OMVE_BANNER_HOOK="/etc/profile.d/omve-banner.sh"
OMVE_BANNER_INFO="/usr/local/lib/omve/banner-info"
OMVE_BANNER_LOGO="/usr/local/lib/omve/logo.txt"

# @description Helper for the banner's "Memoria" and "Discos" entries, same look as fastfetch's own lines:
#   "name  used / total (pct%) - extra". Percentage green < 50 %, yellow < 80 %, red above.
#   memory: RAM (total - available), ZRAM (stored / size - compressed size in RAM and ratio),
#   Swap (disk partitions or files, only if any).
#   disks:  Root (system disk + filesystem), then every ZFS pool with its health (green only
#   when ONLINE), then the array tier if any (OK / WARNING / ERROR, /etc/omve/array.json). Pools come from `zpool list`: df and fastfetch's disk module only
#   count a pool's root dataset, not its child datasets.
banner_info_script() {
  cat <<'EOS'
#!/bin/sh
# Managed by OMVE: memory and disk lines for the login banner (fastfetch command modules).
#   Names are padded to at least 7 chars so Memoria and Discos line up.
#   Rows on stdin of fmt: name<TAB>used<TAB>total<TAB>kind<TAB>extra (kind: plain|health|none;
#   health is green for ONLINE/OK, yellow for WARNING, red for anything else).
fmt() {
  # Continuation lines: move past the logo column (left 2 + logo 26 + right 3 = 31, fixed by
  # OMVE's logo and fastfetch config) and the key column (9 chars + 2-space separator = 11).
  awk -F '\t' -v pad="$(printf '\033[31C')           " -v w=7 '
  function h(b,   u, i) {
    split("B KiB MiB GiB TiB PiB", u, " "); i = 1
    while (b >= 1024 && i < 6) { b /= 1024; i++ }
    return (i == 1) ? sprintf("%d %s", b, u[i]) : sprintf("%.2f %s", b, u[i])
  }
  { n[NR] = $1; a[NR] = $2; s[NR] = $3; k[NR] = $4; x[NR] = $5; if (length($1) > w) w = length($1) }
  END {
    for (i = 1; i <= NR; i++) {
      p = (s[i] > 0) ? int(a[i] * 100 / s[i] + 0.5) : 0
      c = (p < 50) ? "32" : (p < 80) ? "93" : "91"
      printf "%s%-*s  %s / %s (\033[%sm%d%%\033[0m)", (i > 1 ? "\n" pad : ""), w, n[i], h(a[i]), h(s[i]), c, p
      if (k[i] == "plain") printf " - %s", x[i]
      else if (k[i] == "health") printf " - \033[%sm%s\033[0m", (x[i] == "ONLINE" || x[i] == "OK") ? "32" : (x[i] == "WARNING") ? "93" : "91", x[i]
    }
  }'
}

# @description Rows for "Memoria": RAM, ZRAM (with compression) and disk swap if any.
#   $1 = words after the ZRAM size held in RAM ("en RAM", "in RAM"...: the banner's language).
memory() {
  word=${1:-in RAM}
  awk '/^MemTotal:/ {t = $2} /^MemAvailable:/ {a = $2}
       END {printf "RAM\t%d\t%d\tnone\t\n", (t - a) * 1024, t * 1024}' /proc/meminfo
  # /proc/swaps: Filename Type Size Used (KiB)
  awk 'NR > 1 {print $1, $3, $4}' /proc/swaps | while read -r dev size used; do
    case "$dev" in
      /dev/zram*)
        z=/sys/block/${dev#/dev/}
        set -- $(cat "$z/mm_stat" 2>/dev/null)   # orig_data_size compr_data_size mem_used_total ...
        extra=$(awk -v o="${1:-0}" -v m="${3:-0}" -v w="$word" 'BEGIN {
          if (o == 0) exit
          split("B KiB MiB GiB TiB", u, " "); b = m; i = 1
          while (b >= 1024 && i < 5) { b /= 1024; i++ }
          printf (i == 1 ? "%d %s" : "%.2f %s"), b, u[i]
          printf " %s", w; if (m > 0 && o >= 16777216) printf " (x%.1f)", o / m }')
        printf 'ZRAM\t%d\t%d\t%s\t%s\n' "$((used * 1024))" "$((size * 1024))" "$([ -n "$extra" ] && echo plain || echo none)" "$extra" ;;
      *)
        printf 'Swap\t%d\t%d\tplain\t%s\n' "$((used * 1024))" "$((size * 1024))" "$dev" ;;
    esac
  done
}

# @description Row for the array tier from /etc/omve/array.json: space of its mountpoint (statfs,
#   never wakes the disks) and a state word (MergerFS has none of its own, like ZFS's ONLINE):
#   ERROR when a disk is missing or not mounted (0 / 0 when the mountpoint is not), the last
#   parity sync failed or is older than 7 days; WARNING when it was held back or is older than
#   2 days (or never ran, 2 days after the array was made); else OK. Same limits as SpyTower.
#   Parity from /var/lib/omve/parity-state.json (omve-nightly). Nothing without an array.
array_row() {
  f=/etc/omve/array.json
  [ -r "$f" ] && command -v jq >/dev/null 2>&1 || return 0
  name=$(jq -r '.name // empty' "$f"); mp=$(jq -r '.mountpoint // empty' "$f")
  [ -n "$name" ] && [ -n "$mp" ] || return 0
  if ! mountpoint -q "$mp"; then printf '%s\t0\t0\thealth\tERROR\n' "$name"; return 0; fi
  state=OK
  for d in $(jq -r '.disks[] | "\(.id)|\(.dir)"' "$f"); do
    id=${d%%|*}; dir=${d#*|}
    { [ -n "$id" ] && [ -e "/dev/disk/by-id/$id" ] && [ -n "$dir" ] && mountpoint -q "$dir"; } || state=ERROR
  done
  if [ "$state" = OK ]; then
    p=/var/lib/omve/parity-state.json; now=$(date +%s)
    res=$(jq -r '.result // ""' "$p" 2>/dev/null); last=$(jq -r '.last_sync // 0' "$p" 2>/dev/null)
    [ "$last" -gt 0 ] 2>/dev/null || last=0
    if [ "$res" = failed ]; then state=ERROR
    elif [ "$last" -gt 0 ] && [ $((now - last)) -gt 604800 ]; then state=ERROR
    elif [ "$res" = held ] || { [ "$last" -gt 0 ] && [ $((now - last)) -gt 172800 ]; }; then state=WARNING
    elif [ "$last" -eq 0 ] && [ $((now - $(stat -c %Y "$f"))) -gt 172800 ]; then state=WARNING
    fi
  fi
  df -B1 --output=used,size "$mp" | awk -v n="$name" -v s="$state" 'NR == 2 {printf "%s\t%s\t%s\thealth\t%s\n", n, $1, $2, s}'
}

# @description Rows for "Discos": the system disk (Root), every ZFS pool and the array tier.
disks() {
  df -B1 --output=used,size,fstype / | awk 'NR == 2 {printf "Root\t%s\t%s\tplain\t%s\n", $1, $2, $3}'
  zpool list -Hp -o name,alloc,size,health 2>/dev/null | awk '{printf "%s\t%s\t%s\thealth\t%s\n", $1, $2, $3, $4}'
  array_row
}

# @description OMV version with its release name and the OMVE version that last configured the
#   server, on one line: "8.7.1-1 (Synchrony) - OMVE 0.18.0".
omv_version() {
  v=$(dpkg-query -W -f='${Version}' openmediavault 2>/dev/null)
  n=$(sed -n 's:.*<versionname>\(.*\)</versionname>.*:\1:p' /usr/share/openmediavault/productinfo.xml 2>/dev/null)
  o=$(cat /etc/omve/version 2>/dev/null)
  printf '%s%s%s\n' "$v" "${n:+ ($n)}" "${o:+ - OMVE $o}"
}

case "$1" in
  memory) memory "$2" | fmt ;;
  disks) disks | fmt ;;
  omv) omv_version ;;
  *) echo "usage: $0 memory [words]|disks|omv" >&2; exit 2 ;;
esac
EOS
}

# @description The OMVE logo as a pixel map: the same stack as assets/logo/omve.svg, NAS (orange),
#   Docker (blue) and VMs (purple) on a ZFS disk (teal). One letter = one pixel, "." = empty;
#   two map rows make one text line (see banner_logo_ansi). Edit the letters to retouch it;
#   keep 26 columns and 32 rows (16 lines: never taller than the text, which is 16+ lines).
banner_logo_map() {
  cat <<'EOF'
..YYYYYYYYYYYYYYYYYYYYYY..
.OOWOOOOOOOOOOOOOOOOOOOOR.
.OOWWOOOWWWWWWWWWHHHOGGOR.
.OOWWWOOWWWWWWWWWHHHOGGOR.
.OOWWOOOOOOOOOOOOOOOOOOOR.
.OOWOOOOOOOOOOOOOOOOOOOOR.
..RRRRRRRRRRRRRRRRRRRRRR..
..........................
..CCCCCCCCCCCCCCCCCCCCCC..
.CBBBBBBBBBBBBBBBBBBBBBBN.
.BBWWWBWWWBHHHBBBBBBBGGBN.
.BBWWWBWWWBHHHBBBBBBBGGBN.
.BBBBBBBBBBBBBBBBBBBBBBBN.
..NNNNNNNNNNNNNNNNNNNNNN..
..........................
..LLLLLLLLLLLLLLLLLLLLLL..
.LPPPPPPPPPPPPPPPPPPPPPPM.
.PPWWWWWWWPPPPPPPPPPPPPPM.
.PPWLLLLLWPPWWWWWWWPPGGPM.
.PPWLLLLLWPPHHHHHPPPPGGPM.
.PPWWWWWWWPPPPPPPPPPPPPPM.
..MMMMMMMMMMMMMMMMMMMMMM..
..........................
.....TTTTTTTTTTTTTTTT.....
..TTTTTTTTTTTTTTTTTTTTTT..
.TTTTTTTUUUUUUUUUUTTTTTTT.
UTTTTTTTUUUUUUUUUUTTTTTTTE
DUTTTTTTTTTTTTTTTTTTTTTTEE
DDDUUTTTTTTTTTTTTTTTUUEEEE
DDDDDDDDDDDDDDDDDDDGGDDEEE
.DDDDDDDDDDDDDDDDDDDDDDEE.
...FFFFFFFFFFFFFFFFFFFF...
EOF
}

# @description Turn the pixel map (stdin) into the ANSI text logo: half blocks, 256 colors.
#   Palette: O/Y/R orange (base/light/dark), B/C/N blue, P/L/M purple, T/U/D/E/F teal,
#   W white, H grey, G green light.
# @stdout The logo, one text line per two map rows.
banner_logo_ansi() {
  awk '
  BEGIN {
    n = split("O 214 Y 221 R 172 B 33 C 75 N 25 P 135 L 177 M 97 W 231 H 250 G 46 T 86 U 43 D 36 E 30 F 30", a, " ")
    for (i = 1; i < n; i += 2) col[a[i]] = a[i + 1]
  }
  { row[NR] = $0 }
  END {
    for (r = 1; r <= NR; r += 2) {
      top = row[r]; bot = (r + 1 <= NR) ? row[r + 1] : ""; line = ""
      for (c = 1; c <= length(top); c++) {
        t = col[substr(top, c, 1)]; b = col[substr(bot, c, 1)]
        if (t == "" && b == "") line = line "\033[0m "
        else if (b == "") line = line "\033[0;38;5;" t "m▀"            # upper half
        else if (t == "") line = line "\033[0;38;5;" b "m▄"            # lower half
        else if (t == b) line = line "\033[0;38;5;" t "m█"             # full block
        else line = line "\033[0;38;5;" t ";48;5;" b "m▀"
      }
      print line "\033[0m"
    }
  }'
}

# @description Banner language: "language" in the profile, or with "auto" the server's
#   locale (/etc/default/locale). Languages without labels fall back to English.
# @stdout Two-letter code: es, en, pt, fr, de or it.
banner_language() {
  local lang
  lang=$(cfg '.language' auto)
  if [[ "$lang" == "auto" ]]; then
    lang=$(sed -n 's/^LANG=["'\'']\{0,1\}\([a-z]\{2\}\).*/\1/p' /etc/default/locale 2>/dev/null | head -n1)
  fi
  case "$lang" in es|en|pt|fr|de|it) echo "$lang" ;; *) echo en ;; esac
}

# @description Banner words in one language, one per line in this order: the two section titles,
#   then the keys Equipo, Memoria, Discos, Sistema, Encendido, Paquetes, and the ZRAM "in RAM" words.
#   Keys must fit in 9 characters (banner-info lines up its rows with that width).
# @arg $1 string Language code (banner_language).
banner_labels() {
  case "$1" in
    es) printf '%s\n' Hardware Software Equipo Memoria Discos Sistema Encendido Paquetes "en RAM" ;;
    pt) printf '%s\n' Hardware Software Máquina Memória Discos Sistema Ligado Pacotes "na RAM" ;;
    fr) printf '%s\n' Matériel Logiciel Machine Mémoire Disques Système Allumé Paquets "en RAM" ;;
    de) printf '%s\n' Hardware Software Rechner Speicher Laufwerke System Laufzeit Pakete "im RAM" ;;
    it) printf '%s\n' Hardware Software Macchina Memoria Dischi Sistema "Acceso da" Pacchetti "in RAM" ;;
    *)  printf '%s\n' Hardware Software Host Memory Disks System Uptime Packages "in RAM" ;;
  esac
}

# @description fastfetch layout (system-wide config) with @TOKENS@ for the words of the chosen
#   language. Memory, disks and the OMV + OMVE versions via banner-info: the zpool module of Debian's
#   fastfetch 2.40 cannot load ZFS 2.4's libzfs.so.7. Uptime uses d/h/min, the same in every language.
fastfetch_template() {
  cat <<'EOF'
// Managed by OMVE: rewritten on every run.
{
  "$schema": "https://github.com/fastfetch-cli/fastfetch/raw/dev/doc/json_schema.json",
  "logo": { "type": "file-raw", "source": "/usr/local/lib/omve/logo.txt",
            "padding": { "top": 1, "left": 2, "right": 3 } },
  "display": { "separator": "  ", "color": { "keys": "yellow" } },
  "modules": [
    { "type": "custom", "format": "{#90}@HW@{#}" },
    { "type": "host",     "key": "@HOST@" },
    { "type": "cpu",      "key": "CPU      ", "temp": true },
    { "type": "gpu",      "key": "GPU      " },
    { "type": "command",  "key": "@MEM@", "text": "/usr/local/lib/omve/banner-info memory '@RAM@'" },
    { "type": "command",  "key": "@DISKS@", "text": "/usr/local/lib/omve/banner-info disks" },
    "break",
    { "type": "custom", "format": "{#90}@SW@{#}" },
    { "type": "command",  "key": "OMV      ", "text": "/usr/local/lib/omve/banner-info omv" },
    { "type": "os",       "key": "@SYS@", "format": "{pretty-name}" },
    { "type": "kernel",   "key": "Kernel   " },
    { "type": "uptime",   "key": "@UP@", "format": "{?days}{days} d {?}{?hours}{hours} h {?}{minutes} min" },
    { "type": "packages", "key": "@PKG@" },
    { "type": "localip",  "key": "IP       " }
  ]
}
EOF
}

# @description The fastfetch config in one language: keys padded to 9 characters, section titles
#   drawn as "── Title ───…" 44 characters wide.
# @arg $1 string Language code.
fastfetch_config() {
  local -a w
  local out tok i
  mapfile -t w < <(banner_labels "$1")
  pad9() { local s=$1; while (( ${#s} < 9 )); do s+=" "; done; printf '%s' "$s"; }
  rule() { local s="── $1 "; while (( ${#s} < 44 )); do s+="─"; done; printf '%s' "$s"; }
  out=$(fastfetch_template)
  out=${out//@HW@/$(rule "${w[0]}")}
  out=${out//@SW@/$(rule "${w[1]}")}
  i=2
  for tok in HOST MEM DISKS SYS UP PKG; do
    out=${out//@$tok@/$(pad9 "${w[i]}")}
    i=$((i + 1))
  done
  out=${out//@RAM@/${w[8]}}
  printf '%s\n' "$out"
}

# @description Install the config and the login hook (AC15).
setup_banner() {
  title "Block 2: login summary"
  pkg_installed fastfetch || ensure_packages fastfetch
  mkdir -p "$(dirname "$OMVE_FASTFETCH_CONF")" "$(dirname "$OMVE_BANNER_INFO")"
  banner_info_script > "$OMVE_BANNER_INFO"
  chmod 0755 "$OMVE_BANNER_INFO"
  banner_logo_map | banner_logo_ansi > "$OMVE_BANNER_LOGO"
  rm -f /usr/local/lib/omve/zfs-summary /usr/local/lib/omve/disks-summary
  local lang
  lang=$(banner_language)
  fastfetch_config "$lang" > "$OMVE_FASTFETCH_CONF"
  cat > "$OMVE_BANNER_HOOK" <<EOF
# Managed by OMVE: system summary for the admin on interactive SSH logins only.
case "\$-" in *i*) ;; *) return 0 2>/dev/null || exit 0 ;; esac
if [ -n "\${SSH_TTY:-}" ] && [ "\$(id -un)" = "$OMVE_ADMIN_USER" ] && command -v fastfetch >/dev/null 2>&1; then
  # fastfetch counts each module as one line, so the multi-line memory/disk lines leave empty
  # lines at the end: keep only one of them.
  fastfetch --pipe false | awk '{ t = \$0; gsub(/\033\[[0-9;?]*[A-Za-z]|\r/, "", t)
    if (t == "") { b++; next } for (; b > 0; b--) print ""; print } END { print "" }'
fi
EOF
  chmod 0644 "$OMVE_BANNER_HOOK" "$OMVE_FASTFETCH_CONF" "$OMVE_BANNER_LOGO"
  ok "fastfetch (Hardware / Software, language $lang) on SSH login as $OMVE_ADMIN_USER"
}
