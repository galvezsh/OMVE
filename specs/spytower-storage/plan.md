# 0.17 — Plan
- omve.inc: bulkState (from /etc/omve/array.json + nightly.json; present = /dev/disk/by-id
  exists, mounted = stat dev differs from the parent's, space = disk_total/free_space = statfs:
  no disk I/O), backupState (nightly.json + nightly conf), nightlyIssues (called by issues();
  red ones reach omve-alert's e-mails), getDisks gains `bulk` and `backup` and leaves array
  disks out of `others`; getStorage gains the array line (statfs of /srv/mergerfs/<name>).
- omve.js renderBulk / renderBackup (cards after the pools), index.html #bulk #backup.
- Texts in www/lang/*.json (6 languages), also the held-sync e-mail of omve-nightly.
- Plugin 0.23.0.
