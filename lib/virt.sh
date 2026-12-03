# shellcheck shell=bash
# @file virt.sh
# @brief Block 5: virtualization (OMV KVM plugin) with VM disks on the `use: vms` dataset.
# @description
#   Installs the KVM plugin and, if the profile has a dataset marked `use: vms`, registers it
#   as a libvirt storage pool ("omve-vms") so new VM disks land on the fast pool, not the USB.
#   The VMs themselves are created by the user from the web UI.

OMVE_VM_POOL="omve-vms"

# @description Register the VM dataset as a libvirt directory pool (started and autostarted).
# @arg $1 string Mountpoint of the VM dataset.
ensure_vm_pool() {
  local mp=$1
  if virsh -c qemu:///system pool-info "$OMVE_VM_POOL" >/dev/null 2>&1; then
    ok "Almacén de VMs '$OMVE_VM_POOL' presente ($mp)"
  else
    run virsh -c qemu:///system pool-define-as "$OMVE_VM_POOL" dir --target "$mp"
    ok "Almacén de VMs '$OMVE_VM_POOL' creado en $mp"
  fi
  [[ "$(virsh -c qemu:///system pool-info "$OMVE_VM_POOL" | awk '/^State:/ {print $2}')" == "running" ]] \
    || run virsh -c qemu:///system pool-start "$OMVE_VM_POOL"
  [[ "$(virsh -c qemu:///system pool-info "$OMVE_VM_POOL" | awk '/^Autostart:/ {print $2}')" == "yes" ]] \
    || run virsh -c qemu:///system pool-autostart "$OMVE_VM_POOL"
}

OMVE_GUESTS_CONF="/etc/default/libvirt-guests"

# @description When the server powers off, libvirt asks every running VM to shut down and, by
#   Debian's default, waits up to 300 s for it: a VM that ignores the request (no OS, frozen,
#   no ACPI) held every power-off for 5 minutes. Set the wait from virtualization.shutdown_timeout
#   (default 60 s) and shut VMs down in parallel. Debian conffile: upgrades keep the change.
setup_guest_shutdown() {
  local timeout key val changed=0
  timeout=$(cfg '.virtualization.shutdown_timeout' 60)
  touch "$OMVE_GUESTS_CONF"
  for key in ON_SHUTDOWN=shutdown "SHUTDOWN_TIMEOUT=$timeout" PARALLEL_SHUTDOWN=4; do
    val=${key#*=}; key=${key%%=*}
    if ! grep -qx "$key=$val" "$OMVE_GUESTS_CONF"; then
      sed -i "/^$key=/d" "$OMVE_GUESTS_CONF"
      printf '%s=%s\n' "$key" "$val" >> "$OMVE_GUESTS_CONF"
      changed=1
    fi
  done
  ok "Al apagar el servidor, cada VM tiene $timeout s para apagarse$( ((changed)) || echo ' (ya estaba)')"
}

# @description Block 5 entry point.
setup_virtualization() {
  title "Bloque 5: virtualización"
  ensure_packages openmediavault-kvm
  run systemctl enable --now libvirtd.service
  setup_guest_shutdown
  local mp
  mp=$(dataset_mount_for vms)
  if [[ -n "$mp" ]]; then
    ensure_vm_pool "$mp"
  else
    warn "El perfil no tiene un dataset 'use: vms': los discos de las VMs irían al disco de sistema si no eliges otro almacén"
  fi
  omv_apply
}
