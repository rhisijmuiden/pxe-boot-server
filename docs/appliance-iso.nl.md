# PXE Boot Server appliance-ISO

[English](appliance-iso.md)

Een opstartbare ISO met een complete Debian 13 en PXE Boot Server erop. Start er een machine of VM
vanaf, beantwoord een paar vragen en de server is klaar. Voor de installatie zelf is geen internet nodig.

## 1. Downloaden

```
https://github.com/rhisijmuiden/pxe-boot-server/releases/latest/download/pxe-boot-server-appliance-amd64.iso
```

Dit adres wijst altijd naar de nieuwste release; de SHA-256 staat in het `.sha256`-bestand op de
[releasepagina](https://github.com/rhisijmuiden/pxe-boot-server/releases/latest).

- **Echte hardware**: zet de ISO op een USB-stick met Rufus (kies *DD-image*), balenaEtcher of
  `dd if=pxe-boot-server-appliance-amd64.iso of=/dev/sdX bs=4M`.
- **Proxmox VE**: opslag **local** > **ISO Images** > **Download from URL**, en maak dan een VM met
  type *Linux 6.x*, 2 cores, 2048 MB geheugen, een schijf van 100 GB en een netwerkkaart (VirtIO) op
  de bridge of het VLAN waar je clients van opstarten. BIOS (SeaBIOS) en UEFI (OVMF) werken allebei.

| | |
|---|---|
| Machine | 64-bits Intel of AMD (amd64), legacy BIOS of UEFI; **Secure Boot mag aan blijven** op de server zelf |
| Geheugen | 2 GB |
| Schijf | minstens 8 GB, 100 GB of meer aangeraden: je ISO's komen erop te staan |
| Netwerk | bedraad, in hetzelfde netwerk of VLAN als de clients |

## 2. Installeren

![Opstartmenu van de appliance-ISO](appliance-iso.png)

Kies **Install PXE Boot Server** in het opstartmenu (na 30 seconden start het vanzelf). De
installatie, in het Engels of Nederlands, vraagt om:

1. **de schijf**. Alles erop wordt gewist, na een laatste vraag waarin de schijf genoemd wordt;
2. **het netwerk**: DHCP (maak een reservering in je router) of een vast adres;
3. **een wachtwoord voor `root`** op de console. Niet voor de webinterface, die krijgt een eigen wachtwoord.

Het kopiëren duurt een paar minuten. Verwijder de ISO of USB-stick en start opnieuw op. Blijft de
ISO erin zitten, dan start het menu daarvan vanzelf het geïnstalleerde systeem.

Een server zonder scherm: kies *Install over a serial console* (ttyS0, 115200). Het geïnstalleerde
systeem gebruikt dan ook de seriële poort.

## 3. Inloggen

Na de herstart staat op het scherm:

```
PXE Boot Server  -  http://192.168.1.20:80/
  Username: admin
  Password: 7kQm-x3Pd-Rt9v-Lw2a
```

Open het adres, log in en doorloop de korte wizard. Daarna verdwijnt het gegenereerde wachtwoord van
het scherm. Kwijt? Log op de console in als `root` en draai `pxe-reset-admin`.

## Goed om te weten

- **Adres wijzigen**: draai `pxe-network` als root voor een menu, of
  `pxe-network static ens18 192.168.1.20/24 192.168.1.1 1.1.1.1` en `pxe-network dhcp`.
- **SSH** staat aan, maar voor `root` alleen met een sleutel (de standaard van Debian): zet je
  publieke sleutel in `/root/.ssh/authorized_keys`. Het wachtwoord werkt op de console.
- **Updates**: PXE Boot Server werk je bij via **Info & updates**. Beveiligingsupdates van Debian
  worden elke dag automatisch geïnstalleerd en de betrokken diensten herstart. Voor een nieuwe kernel
  moet de server zelf opnieuw opstarten; na het inloggen op de console zie je wanneer dat nodig is.
- **Meer dan één netwerkkaart**: elke bedrade kaart met een kabel krijgt een adres, en de webinterface,
  de Windows-share en SSH zijn op allemaal bereikbaar. Sluit alleen netwerken aan die erbij mogen.
- **Anders dan in de LXC-container** worden ISO's direct gekoppeld in plaats van uitgepakt. Ze nemen
  dus maar één keer hun eigen grootte in.
- Met Nederlands is de tijdzone Europe/Amsterdam, met Engels UTC. Wijzigen kan met
  `timedatectl set-timezone`.

## De ISO zelf bouwen

Op Debian 13 als root:

```bash
apt install mmdebstrap zstd git squashfs-tools xorriso mtools dosfstools grub-pc-bin grub-common
bash lxc/build-template.sh --out rootfs
bash appliance/build-iso.sh --rootfs rootfs/pxe-boot-server-debian-13-amd64.tar.zst --out dist
```

De GitHub-workflow **Appliance ISO** doet hetzelfde bij elke nieuwe versie. Vóór publicatie
installeert die de ISO in QEMU, één keer met legacy BIOS en één keer met UEFI en Secure Boot, logt in
op de webinterface en start een tweede VM op via het netwerk (`appliance/test-iso.py`).
