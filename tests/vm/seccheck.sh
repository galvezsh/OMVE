#!/bin/bash
# Security review on the VM (testing.md §6). Runs as root on the server:
#   B=$(base64 -w0 tests/vm/seccheck.sh); tests/vm/vm.sh ssh "echo $B | base64 -d > /root/sc.sh && bash /root/sc.sh"
# Secrets read from the
# profile's secrets.env and searched with grep -F -f (never on argv).
P=${1:-/root/profile}; S=$(mktemp); chmod 600 "$S"
sed -n 's/^[A-Z0-9_]*=//p' "$P/secrets.env" | awk 'length($0)>=6' > "$S"
for f in "$P"/apps/*/secrets.env; do [ -f "$f" ] && sed -n 's/^[A-Z0-9_]*=//p' "$f" | awk 'length($0)>=6' >> "$S"; done
tr -d ' ' < "$S" >> "$S.x"; cat "$S.x" >> "$S"; rm -f "$S.x"
echo "secrets checked: $(sort -u "$S" | wc -l)"
echo "== in ps:"; ps -eo args | grep -F -f "$S" | grep -v grep | head -3
echo "== in logs:"; grep -rlF -f "$S" /var/log 2>/dev/null | head
echo "== in journal:"; journalctl -o cat --no-pager 2>/dev/null | grep -cF -f "$S"
echo "== world-readable files with a secret:"
find /etc /srv /mnt /var/lib/omve /usr/local/lib/omve /root -xdev -type f -perm -o=r -size -2M 2>/dev/null \
  | grep -v "^$P/" | xargs -r grep -lF -f "$S" 2>/dev/null | head
echo "== docker inspect env with a secret:"; for c in $(docker ps -q 2>/dev/null); do docker inspect "$c" | grep -qF -f "$S" && docker inspect -f '{{.Name}}' "$c"; done
echo "== .env modes:"; stat -c '%a %U %n' /mnt/*/apps/*/.env 2>/dev/null | grep -v '^600 root' || echo ok
echo "== docker.sock mounted:"; docker ps -q | xargs -r docker inspect -f '{{.Name}} {{range .Mounts}}{{.Source}} {{end}}' | grep docker.sock || echo none
echo "== container users:"; for c in $(docker ps -q); do echo "$(docker inspect -f '{{.Name}}' "$c") $(docker top "$c" -eo user 2>/dev/null | tail -n +2 | sort -u | tr '\n' ' ')"; done
echo "== sshd:"; sshd -T 2>/dev/null | grep -E "^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|allowgroups) "
echo "== docker group:"; getent group docker
echo "== listening:"; ss -Hltnu | awk '{print $1, $5}' | sort -u
rm -f "$S"
