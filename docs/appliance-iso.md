# PXE Boot Server appliance ISO

[Nederlands](appliance-iso.nl.md)

A bootable ISO with a complete Debian 13 and PXE Boot Server on it. Boot a machine or VM from it,
answer a few questions, and the server is ready. The installation itself needs no internet.

## 1. Download

```
https://github.com/rhisijmuiden/pxe-boot-server/releases/latest/download/pxe-boot-server-appliance-amd64.iso
```

The address always points to the newest release; the SHA-256 is in the `.sha256` file on the
[release page](https://github.com/rhisijmuiden/pxe-boot-server/releases/latest).

- **Real hardware**: write the ISO to a USB stick with Rufus (choose *DD image* mode), balenaEtcher or
  `dd if=pxe-boot-server-appliance-amd64.iso of=/dev/sdX bs=4M`.
- **Proxmox VE**: storage **local** > **ISO Images** > **Download from URL**, then create a VM with
  type *Linux 6.x*, 2 cores, 2048 MB memory, a 100 GB disk, and a network card (VirtIO) on the bridge
  or VLAN your clients boot from. BIOS (SeaBIOS) and UEFI (OVMF) both work.

| | |
|---|---|
| Machine | 64-bit Intel or AMD (amd64), legacy BIOS or UEFI; the server's own **Secure Boot may stay on** |
| Memory | 2 GB |
| Disk | 8 GB at least, 100 GB or more recommended: your ISOs are stored on it |
| Network | wired, in the same network or VLAN as the clients |

## 2. Install

![Boot menu of the appliance ISO](appliance-iso.png)

Choose **Install PXE Boot Server** in the boot menu (it starts by itself after 30 seconds). The
installer, in English or Dutch, asks for:

1. **the disk**. Everything on it is erased, after a last question that names the disk;
2. **the network**: DHCP (make a reservation in your router) or a static address;
3. **a password for `root`** on the console. Not for the web interface, that gets its own.

Copying takes a few minutes. Remove the ISO or USB stick and restart. If the ISO is left in, its
menu starts the installed system by itself.

A server without a screen: choose *Install over a serial console* (ttyS0, 115200). The installed
system then uses the serial port as well.

## 3. Sign in

After the restart the screen shows:

```
PXE Boot Server  -  http://192.168.1.20:80/
  Username: admin
  Password: 7kQm-x3Pd-Rt9v-Lw2a
```

Open the address, sign in and finish the short wizard. The generated password then disappears from
the screen. Lost it? Sign in on the console as `root` and run `pxe-reset-admin`.

## Good to know

- **Change the address**: run `pxe-network` as root for a menu, or
  `pxe-network static ens18 192.168.1.20/24 192.168.1.1 1.1.1.1` and `pxe-network dhcp`.
- **SSH** is on, but for `root` only with a key (Debian's default): put your public key in
  `/root/.ssh/authorized_keys`. The password works on the console.
- **Updates**: PXE Boot Server updates itself from **Info & updates**. Debian's security fixes are
  installed automatically every day and the affected services restarted. A new kernel needs a restart
  of the server; signing in on the console tells you when.
- **More than one network card**: every wired card with a cable gets an address, and the web interface,
  the Windows share and SSH answer on all of them. Only connect networks that may reach this server.
- **Unlike the LXC container**, ISOs are mounted directly instead of unpacked, so they take their
  own size in disk space only once.
- With Dutch the time zone is Europe/Amsterdam, with English it is UTC. Change it with
  `timedatectl set-timezone`.

## Building the ISO yourself

On Debian 13 as root:

```bash
apt install mmdebstrap zstd git squashfs-tools xorriso mtools dosfstools grub-pc-bin grub-common
bash lxc/build-template.sh --out rootfs
bash appliance/build-iso.sh --rootfs rootfs/pxe-boot-server-debian-13-amd64.tar.zst --out dist
```

The **Appliance ISO** GitHub workflow does the same on every version change. Before publishing it
installs the ISO in QEMU, once with legacy BIOS and once with UEFI and Secure Boot, signs in to the
web interface and boots a second VM from the network (`appliance/test-iso.py`).
