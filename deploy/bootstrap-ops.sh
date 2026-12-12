#!/usr/bin/env bash
# Execute once as root from a trusted local SSH session. Does not modify SSH daemon/firewall.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Execute com sudo.'; exit 1; }
user=ai-video-ops
home=/var/lib/ai-video-ops
key=/root/ai-video-ops-deploy
for path in "$home" "$key" "$key.pub" /etc/sudoers.d/ai-video-ops /usr/local/sbin/ai-video-ops /usr/local/sbin/ai-video-ops-dispatch; do
  [[ ! -e "$path" && ! -L "$path" ]] || { echo "Ja existe: $path. Pare e revise."; exit 1; }
done
! id "$user" >/dev/null 2>&1 || { echo 'Usuario ja existe; revise.'; exit 1; }
for cmd in ssh-keygen visudo sudo flock fallocate swapon mkswap sysctl; do command -v "$cmd" >/dev/null; done
[[ -r /etc/ssh/ssh_host_ed25519_key.pub ]] || { echo 'Host key indisponivel'; exit 1; }
umask 077
ssh-keygen -q -t ed25519 -N '' -C 'ai-video-ops-restricted' -f "$key"
useradd --system --home-dir "$home" --no-create-home --shell /bin/sh "$user"
install -d -o root -g root -m 0755 "$home" "$home/.ssh"
printf 'restrict,command="/usr/local/sbin/ai-video-ops-dispatch" %s\n' "$(cat "$key.pub")" > "$home/.ssh/authorized_keys"
chmod 0644 "$home/.ssh/authorized_keys"
cat > /usr/local/sbin/ai-video-ops-dispatch <<'DISPATCH'
#!/bin/sh
set -e
case "$SSH_ORIGINAL_COMMAND" in
  diagnostic) exec /usr/bin/sudo -n /usr/local/sbin/ai-video-ops diagnostic ;;
  swap) exec /usr/bin/sudo -n /usr/local/sbin/ai-video-ops swap ;;
  *) echo 'Operacao nao autorizada'; exit 1 ;;
esac
DISPATCH
cat > /usr/local/sbin/ai-video-ops <<'OPS'
#!/bin/bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
[[ $EUID -eq 0 && $# -eq 1 ]] || exit 1
case "$1" in
diagnostic)
  echo '=== OS / CPU ==='
  cat /etc/os-release
  uname -m; nproc
  echo '=== RAM / SWAP ==='
  free -h; swapon --show
  echo '=== DISCO ==='
  df -h /
  echo '=== PORTAS ==='
  ss -lntup
  echo '=== SERVICOS ==='
  systemctl list-units --type=service --state=running --no-pager
  echo '=== PROXY ==='
  for svc in caddy nginx apache2; do
    systemctl is-active "$svc" || true
  done
  echo '=== OOM ==='
  journalctl -k -b -g 'Out of memory|Killed process|oom-kill' --no-pager -n 15 || true
  ;;
swap)
  exec 9>/run/lock/ai-video-ops.lock
  flock -n 9
  target=/swapfile
  total=$(swapon --bytes --noheadings --show=SIZE | awk '{s+=$1} END {printf "%.0f",s}')
  if (( total < 2147483648 )); then
    if (( total > 0 )); then echo 'Swap parcial existente: revise antes de adicionar.'; exit 1; fi
    if [[ -e "$target" || -L "$target" ]] || grep -Eq '^[[:space:]]*/swapfile[[:space:]]' /etc/fstab; then
      echo 'Swapfile ou registro existente: revise antes de modificar.'; exit 1
    fi
    [[ $(findmnt -n -o FSTYPE /) == ext4 ]] || { echo 'Filesystem diferente de ext4; revise.'; exit 1; }
    available=$(df -B1 --output=avail / | tail -n 1)
    (( available >= 5368709120 )) || { echo 'Menos de 5 GiB livres: abortado.'; exit 1; }
    cp -p /etc/fstab "/etc/fstab.ai-video.$(date +%s).bak"
    umask 077
    if ! fallocate -l 2G "$target" || ! chmod 600 "$target" || ! mkswap "$target" || ! swapon "$target"; then
      rm -f "$target"
      echo 'Falha na criacao/ativacao do swap'; exit 1
    fi
    if ! printf '\n/swapfile none swap sw 0 0\n' >> /etc/fstab; then
      echo 'Swap ativo, mas falhou a persistencia. Revise /etc/fstab.'; exit 1
    fi
  else
    echo 'Ja existem pelo menos 2 GiB de swap ativo; preservando.'
    echo 'Verifique a persistencia do swap preexistente separadamente.'
  fi
  printf 'vm.swappiness = 10\n' > /etc/sysctl.d/99-ai-video-swappiness.conf
  chmod 644 /etc/sysctl.d/99-ai-video-swappiness.conf
  sysctl -w vm.swappiness=10
  free -h
  swapon --show
  grep -E '^[^#].+[[:space:]]swap[[:space:]]' /etc/fstab || true
  ;;
*) exit 1 ;;
esac
OPS
chmod 0755 /usr/local/sbin/ai-video-ops-dispatch /usr/local/sbin/ai-video-ops
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
printf '%s\n' 'ai-video-ops ALL=(root) NOPASSWD: /usr/local/sbin/ai-video-ops diagnostic, /usr/local/sbin/ai-video-ops swap' > "$tmp"
visudo -cf "$tmp"
install -o root -g root -m 0440 "$tmp" /etc/sudoers.d/ai-video-ops
echo '=== Copie a linha abaixo para VM_OPS_KNOWN_HOSTS no GitHub ==='
awk '{print "137.131.243.114 " $1 " " $2}' /etc/ssh/ssh_host_ed25519_key.pub
echo '=== Chave exclusiva criada em /root/ai-video-ops-deploy ==='
echo 'Nao compartilhe no chat. Cadastre no secret VM_OPS_SSH_KEY.'
echo 'Depois de testar o workflow, remova a copia privada local.'
