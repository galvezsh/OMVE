# Spec — SpyTower: Discos in groups, backups in Resumen, show password (approved 2026-12-08)

Plugin 0.25.0 → 0.26.0 (OMVE stays 1.0.0).

- AC1: Discos shows up to three groups, each only when it has something: **ZFS** (one card per
  pool), **Arrays** (the array card), **Otros discos** (disks outside both). No "No hay pools
  ZFS" card any more.
- AC2: every pool/array card has the same shape: header = name + state pill + OMV link; the disk
  table; a footer line with its protection. ZFS: the scrub/resilver sentence (moved out of the
  header). Array: parity sync, last comparison, weekly scrub (SnapRAID's word), errors. The
  array header no longer says "discos duros (array) · /mnt/…" (the mountpoint is the name's
  tooltip).
- AC3: state words stay as each tool says them (user: someone who knows ZFS or SnapRAID expects
  their words): no unification.
- AC4: "Copias de seguridad" (Borg) moves to Resumen, after "Disco de sistema" (getOverview
  returns `backup`; getDisks no longer does). Issues about backups stay at the top.
- AC5: the login form has an eye button next to the password to show / hide it (texts in the
  6 languages); the password field goes back to hidden after logging in.

## Tests
Mock screenshots with the VM's data (Discos with ZFS + array + others; Resumen with the backup
card; login with the password shown), then the plugin on the VM (`omve install` rerun).

## Results (2026-12-08, plugin 0.26.0 on the VM, `omve install` rerun rc=0, php -l + test-lang ok)
- getOverview returns backup ("última buena hace 25 min"); getDisks keys = bulk, others, pools,
  smartAge. Mock screenshots with the VM's data: Discos = ZFS (Core, scrub line at the end),
  ARRAYS (vault, "Bien", parity / comparison / "Scrub semanal"), OTROS DISCOS; Resumen ends with
  "Disco de sistema" then "Copias de seguridad". Login: eye crossed out (hidden), after a click
  the password is readable and the eye open.
- Mock (tmp/mock, git-ignored): no-cache headers, fresh Firefox profile per shot, CASE=login |
  loginshow.

## 0.26.1 (2026-12-08, user-approved): optional blocks and phones
- AC6: without Docker installed (docker.enabled: false; getOverview.docker = /usr/bin/docker
  exists) the Containers card, the Eventos "Contenedores" tile, chip and stability table are
  hidden. Docker installed but stopped keeps them (that is a problem to see).
- AC7: without libvirt the VM card was already hidden; Storage now takes the whole row.
- AC8: on a phone (<= 640 px) nothing is wider than the screen: long disk names and values wrap
  inside the card (tables are blocks, two equal columns).
- Checked: mock without Docker/VMs (desktop + 390 px) and every view at 390 px (Resumen with
  containers, Discos, Eventos, login); before the fix Discos was wider than the phone. VM:
  0.26.1 installed, getOverview {docker: true, virt: true}. Other optional parts already
  adapt: array/backup cards hidden, no mirror = yellow issue (if warn), no events dataset =
  notice, dashboard off = no page.
