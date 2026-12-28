#!/usr/bin/env bash
# Builds the appliance ISO: a bootable installer that puts a complete Debian 13 system with
# PXE Boot Server on a disk. Everything is on the ISO, so installing needs no internet.
#
#   sudo appliance/build-iso.sh --rootfs dist/pxe-boot-server-debian-13-amd64.tar.zst [--out DIR]
#
# It starts from the Proxmox LXC template (lxc/build-template.sh), so both images carry the same
# server, and adds what real hardware and VMs need: a kernel, firmware, boot loaders, networking
# and the installer. Like the template, the image holds no accounts, passwords or host keys.
#
# Runs on Debian 13 as root (the GitHub workflow uses a privileged debian:trixie container). Needs:
#   apt install zstd squashfs-tools xorriso mtools dosfstools grub-pc-bin grub-common
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive

HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
NAME=pxe-boot-server-appliance-amd64.iso
LABEL=PXE_APPLIANCE
OUT="$PWD/dist"
ROOTFS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --rootfs) ROOTFS="${2:?}"; shift 2 ;;
    --out) OUT="${2:?}"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -s "$ROOTFS" ] || { echo "--rootfs: build the LXC template first (lxc/build-template.sh)" >&2; exit 1; }
for c in zstd mksquashfs xorriso mcopy mkfs.vfat grub-mkimage; do
  command -v "$c" >/dev/null || { echo "missing: $c" >&2; exit 1; }
done

WORK="$(mktemp -d /var/tmp/pxe-iso.XXXXXX)"
ROOT="$WORK/rootfs"; ISO="$WORK/iso"
cleanup() {
  for m in dev/pts dev sys proc; do mountpoint -q "$ROOT/$m" && umount -l "$ROOT/$m"; done
  # Never delete through a bind mount that is still there.
  if grep -q " $WORK/" /proc/mounts; then echo "still mounted, left behind: $WORK" >&2; else rm -rf "${WORK:?}"; fi
}
trap cleanup EXIT
in_root() { chroot "${ROOT:?}" "$@"; }
apt_in() { in_root apt-get -q -y -o Dpkg::Use-Pty=0 "$@"; }

echo "==> Unpack the root filesystem"
mkdir -p "$ROOT" "$ISO"/{live,boot/grub,.disk}
zstd -dc "$ROOTFS" | tar -x --numeric-owner -C "$ROOT"
mkdir -p "$ROOT"/{dev,proc,sys,run}
VERSION="$(cat "$ROOT/opt/pxe-boot-server/VERSION")"
mount -t proc proc "$ROOT/proc"
mount --bind /sys "$ROOT/sys"
mount --bind /dev "$ROOT/dev"
mount --bind /dev/pts "$ROOT/dev/pts"
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$ROOT/usr/sbin/policy-rc.d"; chmod 755 "$ROOT/usr/sbin/policy-rc.d"

echo "==> Kernel, firmware, boot loaders and installer tools"
# The disk gets both boot loaders. Keep GRUB package updates working on either kind of machine:
# also refresh the fallback path EFI/BOOT, and leave the firmware's boot entries alone.
in_root debconf-set-selections <<'CONF'
grub-efi-amd64 grub2/force_efi_extra_removable boolean true
grub-efi-amd64 grub2/update_nvram boolean false
CONF
apt_in update
apt_in install --no-install-recommends \
  linux-image-amd64 initramfs-tools udev kmod zstd \
  firmware-realtek firmware-bnx2 firmware-bnx2x firmware-misc-nonfree intel-microcode amd64-microcode \
  grub-pc-bin grub-efi-amd64 grub-efi-amd64-signed shim-signed efibootmgr \
  whiptail fdisk dosfstools e2fsprogs squashfs-tools util-linux kbd \
  systemd-timesyncd unattended-upgrades needrestart qemu-guest-agent

echo "==> Live initramfs (only used by the ISO)"
apt_in install --no-install-recommends live-boot live-boot-initramfs-tools
KVER="$(basename "$(find "$ROOT/lib/modules" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n1)")"
in_root update-initramfs -u -k "$KVER"
install -m 644 "$ROOT/boot/vmlinuz-$KVER" "$ISO/live/vmlinuz"
install -m 644 "$ROOT/boot/initrd.img-$KVER" "$ISO/live/initrd.img"
# The installed system boots from a normal initramfs without the live scripts.
apt_in purge live-boot live-boot-initramfs-tools
apt_in autoremove --purge
in_root update-initramfs -u -k "$KVER"

echo "==> Network, console and updates"
# systemd-networkd instead of ifupdown: interface names differ per machine and may change.
apt_in purge ifupdown
install -d "$ROOT/etc/systemd/network" "$ROOT/etc/systemd/system/systemd-networkd-wait-online.service.d" \
  "$ROOT/etc/systemd/resolved.conf.d"
install -m 644 "$HERE/files/80-pxe-dhcp.network" "$ROOT/etc/systemd/network/80-pxe-dhcp.network"
install -m 644 "$HERE/files/wait-online.conf" "$ROOT/etc/systemd/system/systemd-networkd-wait-online.service.d/pxe.conf"
apt_in install --no-install-recommends systemd-resolved
install -m 644 "$HERE/files/resolved.conf" "$ROOT/etc/systemd/resolved.conf.d/pxe.conf"
install -m 644 "$HERE/files/20auto-upgrades" "$ROOT/etc/apt/apt.conf.d/20auto-upgrades"
install -D -m 644 "$HERE/files/needrestart.conf" "$ROOT/etc/needrestart/conf.d/pxe.conf"
install -m 644 "$HERE/files/grub-default" "$ROOT/etc/default/grub"
in_root systemctl enable -q systemd-networkd systemd-networkd-wait-online systemd-resolved systemd-timesyncd
printf '127.0.0.1\tlocalhost\n127.0.1.1\tpxe-boot-server\n::1\tlocalhost ip6-localhost ip6-loopback\n' > "$ROOT/etc/hosts"
# SSH over VM sockets is not used; its generator prints errors on the console in most VMs.
install -d "$ROOT/etc/systemd/system-generators"
ln -sfn /dev/null "$ROOT/etc/systemd/system-generators/systemd-ssh-generator"
# In the repository, so it is updated together with the server.
ln -sfn /opt/pxe-boot-server/bin/pxe-network "$ROOT/usr/local/sbin/pxe-network"

echo "==> Installer"
install -d "$ROOT/usr/local/lib/pxe-installer"
install -m 755 "$HERE/pxe-installer" "$ROOT/usr/local/lib/pxe-installer/pxe-installer"
install -m 644 "$HERE/files/pxe-installer.service" "$HERE/files/pxe-installer.target" "$ROOT/etc/systemd/system/"

echo "==> Boot files of the ISO"
mkdir -p "$WORK/efi"
cp "$ROOT/usr/lib/shim/shimx64.efi.signed" "$WORK/efi/bootx64.efi"
cp "$ROOT/usr/lib/shim/mmx64.efi.signed" "$WORK/efi/mmx64.efi"
cp "$ROOT/usr/lib/grub/x86_64-efi-signed/gcdx64.efi.signed" "$WORK/efi/grubx64.efi"

echo "==> Close the image"
in_root apt-get -q clean
in_root rm -f /usr/sbin/policy-rc.d /var/lib/dbus/machine-id /var/lib/systemd/random-seed
: > "$ROOT/etc/machine-id"
find "$ROOT/var/log" -type f -exec truncate -s 0 {} +
for m in dev/pts dev sys proc; do umount -l "$ROOT/$m"; done
# Last: until here the chroot needed the build machine's name servers.
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$ROOT/etc/resolv.conf"
# Nothing personal may be baked in: every installation makes its own at first boot.
test -e "$ROOT/etc/pxe-boot-server/firstboot"
for f in etc/pxe-boot-server/initial-admin var/lib/pxe-boot-server/app.db var/lib/pxe-boot-server/secret.key; do
  [ ! -e "$ROOT/$f" ] || { echo "$f must not be in the image" >&2; exit 1; }
done
# Temporary files and host keys are left out here instead of deleted from the tree.
mksquashfs "$ROOT" "$ISO/live/filesystem.squashfs" -comp zstd -Xcompression-level 19 -b 1M \
  -noappend -no-progress -quiet -wildcards \
  -e 'tmp/*' 'var/tmp/*' 'run/*' 'root/.cache' 'etc/network' 'etc/ssh/ssh_host_*' \
     'var/lib/apt/lists/*' 'var/cache/apt/*.bin'
( cd "$ISO/live" && sha256sum filesystem.squashfs > filesystem.squashfs.sha256 )

echo "==> Boot loaders of the ISO"
ID="pxe-appliance-$VERSION-$(date -u +%Y%m%d%H%M%S)"
echo "$ID" > "$ISO/.disk/$ID"
echo "PXE Boot Server $VERSION appliance" > "$ISO/.disk/info"
sed "s/@VERSION@/$VERSION/g" "$HERE/files/iso-grub.cfg" > "$ISO/boot/grub/grub.cfg"
install -m 644 "$HERE/files/theme.txt" "$HERE/files/background.png" "$HERE/files/select_c.png" "$ISO/boot/grub/"
install -D -m 644 /usr/share/grub/unicode.pf2 "$ISO/boot/grub/fonts/unicode.pf2"
printf 'search --no-floppy --set=root --file /.disk/%s\nset prefix=($root)/boot/grub\n' "$ID" > "$WORK/early.cfg"
# Legacy BIOS: from CD (El Torito) and from USB (GRUB's hybrid MBR finds the same image).
mkdir -p "$ISO/boot/grub/i386-pc"
cp /usr/lib/grub/i386-pc/*.mod /usr/lib/grub/i386-pc/*.lst "$ISO/boot/grub/i386-pc/"
grub-mkimage -O i386-pc-eltorito -c "$WORK/early.cfg" -p /boot/grub -o "$ISO/boot/grub/i386-pc/eltorito.img" \
  biosdisk iso9660 part_msdos part_gpt search search_fs_file normal configfile
# UEFI: Debian's signed shim and GRUB, so Secure Boot can stay on.
{ cat "$WORK/early.cfg"; echo 'configfile ($root)/boot/grub/grub.cfg'; } > "$WORK/efi/grub.cfg"
truncate -s 16M "$WORK/efi.img"
mkfs.vfat -n PXEBOOT "$WORK/efi.img" >/dev/null
mmd -i "$WORK/efi.img" ::/EFI ::/EFI/BOOT ::/EFI/debian ::/boot ::/boot/grub
mcopy -i "$WORK/efi.img" "$WORK"/efi/*.efi ::/EFI/BOOT/
mcopy -i "$WORK/efi.img" "$WORK/efi/grub.cfg" ::/EFI/debian/
mcopy -i "$WORK/efi.img" "$WORK/efi/grub.cfg" ::/boot/grub/

echo "==> $NAME ($VERSION)"
mkdir -p "$OUT"
rm -f "${OUT:?}/$NAME"
xorriso -as mkisofs -quiet -V "$LABEL" -iso-level 3 -r -J -joliet-long -o "$OUT/$NAME" \
  --grub2-mbr /usr/lib/grub/i386-pc/boot_hybrid.img --protective-msdos-label \
  -partition_cyl_align off -partition_offset 16 --mbr-force-bootable \
  -append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B "$WORK/efi.img" -appended_part_as_gpt \
  -iso_mbr_part_type EBD0A0A2-B9E5-4433-87C0-68B6B72699C7 \
  -c boot/boot.catalog \
  -b boot/grub/i386-pc/eltorito.img -no-emul-boot -boot-load-size 4 -boot-info-table --grub2-boot-info \
  -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot \
  "$ISO"
( cd "$OUT" && sha256sum "$NAME" > "$NAME.sha256" )
echo "$VERSION" > "$OUT/VERSION"
ls -lh "$OUT"
