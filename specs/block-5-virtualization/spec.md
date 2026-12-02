# Block 5 — Virtualization
Status: done (tested on VM 2026-11-29)

- Installs openmediavault-kvm, enables libvirtd.
- If the profile has a dataset `use: vms`, registers it as the libvirt directory pool
  "omve-vms" (started + autostart), so VM disks land on the fast pool and not on the USB.
- VMs are created by the user (web UI). Optional: `virtualization: {enabled: false}`.
- Tested: pool omve-vms active on /mnt/virtual/vms, also after reboot.
