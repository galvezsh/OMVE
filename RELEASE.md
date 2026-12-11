# Before releasing version 1.0

Checklist to leave the project clean and ready to install. Until then all of this is used for
testing, so **do not delete it earlier**.

## Delete (testing only)
- [ ] The whole `tmp/` folder: the test VM's profile and passwords and the test scripts. It is
      outside git, but it must not end up in a published copy.
- [ ] The test VM: `virsh -c qemu:///system undefine omve-test --snapshots-metadata --nvram`
      and its disks.
- [ ] `dist/` if it exists (plugin packages built by hand).
- [ ] The redirects from the dashboard's old addresses (`/omve`, `/argos`) in
      `plugin/.../omve.conf`: they only serve earlier test installs.

## Keep personal data out of the repository
- [ ] `CONTEXT.md` (the agents' working notes) is local only and git-ignored: keep it that way.
- [ ] Check that nothing personal is left: user names, pool names, IP addresses, hardware
      serials, paths of the author's computer (`specs/` is the design history: check it too).

## Check
- [ ] **E-mail**: with a real address and app password in the test profile, the test e-mail,
      the serious-problem alert and the "resolved" one arrive.
- [ ] `tests/run` clean; `shellcheck -S style` on the plugin's scripts (on a machine with it).
- [ ] Full runs L1, L2, L3 from omv8-clean (specs/rebuild/testing.md §6) and one with the
      owner's own profile.
- [ ] `VERSION` in `src/omve/__init__.py` and `pyproject.toml` = 1.0.0, plugin version up to date.
- [ ] Merge `rebuild` into `main` only with the owner's OK.
- [ ] README: status, requirements and instructions up to date.
- [ ] Choose a licence (`LICENSE`) if it is published.
