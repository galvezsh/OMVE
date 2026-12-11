# Profile fixtures (generic names only)
- `l1`, `l2`, `l3`: valid profiles of the VM layouts (specs/rebuild/testing.md §2). Disk names are
  placeholders (`nvme-DISK_N1`, `ata-DISK_A1`, ...); the VM push fills the real by-ids.
- `bad-*`: ONE problem each. Each folder holds only the files that differ from `l1`: tests copy
  `l1`, copy the bad folder over it, and assert the error code and key (tests/unit/test_profile.py).
- `secrets.env` files hold fake values. Git does not keep modes: tests copy fixtures to a temp dir
  and set 0700/0600 there. To use a fixture directly (`./omve plan --profile tests/fixtures/profiles/l1`)
  after a fresh clone: `chmod -R go-w tests/fixtures/profiles; chmod 600 tests/fixtures/profiles/*/secrets.env`.
