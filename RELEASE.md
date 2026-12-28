# Before releasing version 1.0

- [ ] The owner's server has run for some weeks on OMVE without surprises.
- [ ] **E-mail** with a real address and app password: the test e-mail, a serious-problem alert and the
      "resolved" one arrive.
- [ ] `tests/run` clean; `shellcheck -S style` on the plugin's scripts (on a machine with it).
- [ ] Full runs L1, L2, L3 from omv8-clean (specs/rebuild/testing.md §6) and one with the owner's profile.
- [ ] `VERSION` in `src/omve/__init__.py` and `pyproject.toml` = 1.0.0, plugin version up to date.
- [ ] No personal data in tracked files: user names, pool names, IP addresses, hardware serials, paths of
      the author's computer (`specs/` too). `CONTEXT.md` stays local and git-ignored.
- [ ] README: status, requirements and instructions up to date.
