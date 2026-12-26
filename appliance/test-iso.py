#!/usr/bin/env python3
"""End-to-end test of the appliance ISO in QEMU (used by .github/workflows/appliance-iso.yml).

    sudo python3 appliance/test-iso.py ISO bios|uefi OUTDIR

Answers the installer's questions over the serial console like a person would, starts the installed
system, signs in to the web interface with the password on its console, and lets a second, empty
VM boot from the network. The network has DHCP but no internet, so this also proves that the ISO
installs offline.
  bios: ISO as CD-ROM, legacy BIOS, DHCP, ISO stays in the drive after installing
  uefi: ISO as USB stick, UEFI with Secure Boot on, static address
Needs: qemu-system-x86 ovmf dnsmasq tcpdump, and pyte (pip).
"""
import http.cookiejar
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import pyte

ISO, MODE, OUT = os.path.abspath(sys.argv[1]), sys.argv[2], os.path.abspath(sys.argv[3])
UEFI = MODE == "uefi"
ROOT_PW = "Test-1234-console"
NET, STATIC = "10.77.0", "10.77.0.20"
ENTER, DOWN, TAB = "\r", "\x1b[B", "\t"
OVMF = "/usr/share/OVMF/"
os.makedirs(OUT, exist_ok=True)
T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:5.0f}s] {msg}", flush=True)


def sh(cmd, check=True):
    return subprocess.run(cmd, shell=True, check=check, text=True, capture_output=not check).returncode


class Vm:
    def __init__(self, name, args):
        self.name = name
        self.raw = b""
        self.screen = pyte.Screen(80, 25)
        self.stream = pyte.ByteStream(self.screen)
        self.lock = threading.Lock()
        ser, mon = f"{OUT}/{name}.serial", f"{OUT}/{name}.mon"
        for f in (ser, mon):
            if os.path.exists(f):
                os.unlink(f)
        kvm = ["-enable-kvm", "-cpu", "host"] if os.path.exists("/dev/kvm") else []
        self.proc = subprocess.Popen(
            ["qemu-system-x86_64", *kvm, "-display", "none", "-vga", "std",
             "-serial", f"unix:{ser},server=on,wait=off", "-monitor", f"unix:{mon},server=on,wait=off", *args])
        self.ser, self.mon = self._connect(ser), self._connect(mon)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _connect(self, path):
        for _ in range(100):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.connect(path)
                return s
            except OSError:
                time.sleep(0.1)
        raise SystemExit(f"{self.name}: QEMU did not start")

    def _read(self):
        with open(f"{OUT}/{self.name}-serial.log", "ab") as f:
            while data := self.ser.recv(4096):
                f.write(data)
                f.flush()
                with self.lock:
                    self.raw += data
                    self.stream.feed(data)

    def _drain(self):
        while self.mon.recv(4096):
            pass

    def monitor(self, cmd):
        self.mon.sendall(cmd.encode() + b"\n")

    def shot(self, name):
        self.monitor(f"screendump {OUT}/{MODE}-{name}.png -f png")
        time.sleep(1)

    def text(self):
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display)

    def forget(self):
        with self.lock:
            self.raw = b""
            self.screen.reset()

    def until(self, pattern, timeout, poke=None):
        """Wait until the pattern is on the serial terminal."""
        end = time.time() + timeout
        while time.time() < end:
            if m := re.search(pattern, self.text()):
                return m
            if self.proc.poll() is not None:
                raise SystemExit(f"{self.name}: QEMU stopped while waiting for {pattern!r}")
            if poke:
                poke()
            time.sleep(0.5)
        self.shot("FAILED")
        print(self.text())
        raise SystemExit(f"{self.name}: no {pattern!r} within {timeout} s")

    def send(self, keys):
        time.sleep(0.4)
        self.ser.sendall(keys.encode())

    def run(self, cmd, timeout=60):
        """Run a command in the shell on the serial console; returns (exit code, output)."""
        with self.lock:
            start = len(self.raw)
        self.send(f"{cmd}; echo \"rc\"=$?=\r")
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                out = self.raw[start:].decode(errors="replace")
            if m := re.search(r"rc=(\d+)=", out):
                return int(m[1]), out[:m.start()]
            time.sleep(0.2)
        raise SystemExit(f"command timed out: {cmd}")

    def stop(self):
        self.proc.kill()
        self.proc.wait()


def network():
    sh("ip link add br-pxe type bridge")
    sh(f"ip addr add {NET}.1/24 dev br-pxe && ip link set br-pxe up")
    for tap in ("tap-server", "tap-client"):
        sh(f"ip tuntap add {tap} mode tap && ip link set {tap} master br-pxe up")
    sh("iptables -I FORWARD -i br-pxe -o br-pxe -j ACCEPT", check=False)
    # The "router": plain DHCP, no boot options. PXE answers must come from the appliance.
    return subprocess.Popen(["dnsmasq", "-k", "--conf-file=/dev/null", "--port=0", "--interface=br-pxe",
                             "--bind-interfaces", f"--dhcp-range={NET}.100,{NET}.150,1h",
                             f"--dhcp-option=3,{NET}.1", "--dhcp-leasefile=/tmp/pxe-test.leases"])


def firmware(name, secure):
    if not UEFI:
        return ["-machine", "q35"]
    code, tmpl = ("OVMF_CODE_4M.secboot.fd", "OVMF_VARS_4M.ms.fd") if secure else ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd")
    shutil.copy(OVMF + tmpl, f"{OUT}/{name}.vars")
    return ["-machine", "q35,smm=on", "-global", "driver=cfi.pflash01,property=secure,value=on",
            "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={OVMF}{code}",
            "-drive", f"if=pflash,format=raw,unit=1,file={OUT}/{name}.vars"]


def install(vm):
    # First a look at the normal installation on the screen, then again over the serial console.
    time.sleep(7)
    vm.shot("1-bootmenu")
    vm.monitor("sendkey i")
    time.sleep(20)
    vm.shot("2-installer")
    vm.monitor("system_reset")
    vm.forget()

    # The boot menu's hotkey for a serial installation, until the installer answers.
    def poke():
        vm.monitor("sendkey s")
        time.sleep(1.5)
    vm.until("Language / Taal", 180, poke)
    log("installer started")
    vm.send(DOWN + ENTER)
    vm.until("Opdrachtregel", 20)
    vm.send(ENTER)
    vm.until("Welke schijf", 40)
    print(vm.text())
    vm.send(ENTER)
    vm.until("Vast adres", 20)
    if UEFI:
        vm.send(DOWN + ENTER)
        vm.until("kabel aangesloten", 30)
        vm.send(ENTER)
        vm.until("IP-adres met prefix", 20)
        vm.send("10.77.0.999/24" + ENTER)          # a mistake must be caught
        vm.until("Gateway", 20)
        vm.send(ENTER)
        vm.until("DNS-servers", 20)
        vm.send(ENTER)
        vm.until("kloppen niet", 20)
        vm.send(ENTER)
        vm.until("IP-adres met prefix", 20)
        vm.send("\x7f" * 20 + f"{STATIC}/24" + ENTER)
        vm.until("Gateway", 20)
        vm.send(f"{NET}.1" + ENTER)
        vm.until("DNS-servers", 20)
        vm.send(ENTER)
    else:
        vm.send(ENTER)
    vm.until("Wachtwoord voor root", 20)
    vm.send(ROOT_PW + ENTER)
    vm.until("Nogmaals", 20)
    vm.send(ROOT_PW + ENTER)
    vm.until("WORDEN GEWIST", 20)
    print(vm.text())
    vm.send(TAB + ENTER)
    m = vm.until("geinstalleerd|is mislukt", 420)
    if m[0] == "is mislukt":
        print(vm.text())
        vm.send(ENTER)
        vm.until("Opdrachtregel", 20)
        vm.send(DOWN + ENTER)
        time.sleep(2)
        print(vm.run("cat /run/pxe-installer.log")[1])
        raise SystemExit("installation failed")
    log("installed")


def sign_in(ip, password):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base = f"http://{ip}"
    page = opener.open(f"{base}/login", timeout=10).read().decode()
    csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
    data = urllib.parse.urlencode({"csrf": csrf, "next": "/", "username": "admin", "password": password}).encode()
    res = opener.open(f"{base}/login", data, timeout=10)
    assert res.url.endswith("/welcome"), f"signing in ended at {res.url}"


def wait_web(ip, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://{ip}/login", timeout=3).read()
            return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"no web interface on {ip}")


def check_system(vm):
    vm.send(ENTER)
    vm.until("login:", 30)
    vm.send("root" + ENTER)
    vm.until("Password:", 20)
    vm.send(ROOT_PW + ENTER)
    vm.until(r"root@pxe-boot-server:~#", 30)
    vm.run("stty cols 200; bind 'set enable-bracketed-paste off'")
    bad = []
    checks = {
        "services run": "systemctl is-active nginx dnsmasq smbd pxe-boot-server systemd-networkd systemd-resolved",
        "nothing failed": "systemctl --failed --no-legend --plain | tee /dev/stderr | wc -l | grep -qx 0",
        "ISOs can be mounted": "xorriso -as mkisofs -quiet -V T -o /srv/pxe/isos/t.iso /etc/hostname 2>/dev/null"
                               " && /opt/pxe-boot-server/bin/pxe-helper mount t.iso 999"
                               " && findmnt /srv/pxe/mnt/999 && /opt/pxe-boot-server/bin/pxe-helper umount 999; r=$?;"
                               " rm -f /srv/pxe/isos/t.iso; (exit $r)",
        "root fills the disk": "df -h / /boot/efi; test $(df --output=size -BG / | tail -1 | tr -dc 0-9) -ge 17",
        "swap": "swapon --show | grep swapfile",
        "installer is gone": "test ! -e /usr/local/lib/pxe-installer -a ! -e /etc/systemd/system/pxe-installer.target",
        "own host keys": "ls /etc/ssh/ssh_host_ed25519_key",
        "GRUB packages can be configured again": "dpkg-reconfigure -fnoninteractive grub-efi-amd64 && dpkg --audit",
        "update-grub": "update-grub",
        "network tool": "pxe-network show",
        "Debian security updates are on": "systemctl is-enabled apt-daily.timer apt-daily-upgrade.timer unattended-upgrades"
                                          " && apt-config dump | grep -i 'Origins-Pattern.*security'"
                                          " && apt-config dump | grep 'Unattended-Upgrade \"1\"'",
        "SSH for root needs a key": "sshd -T | grep -E '^permitrootlogin (without|prohibit)-password'",
    }
    if UEFI:
        checks["Secure Boot is on"] = "od -An -t u1 -j4 /sys/firmware/efi/efivars/SecureBoot-* | grep -w 1"
        checks["back to DHCP and static again"] = (
            f"C=$(ls /sys/class/net | grep -v lo | head -1); pxe-network dhcp && ip -4 -br a | grep '{NET}.1[0-4]'"
            f" && pxe-network static $C {STATIC}/24 {NET}.1 {NET}.1 && ip -4 -br a | grep '{STATIC}/'")
    for name, cmd in checks.items():
        rc, out = vm.run(cmd, 120)
        log(f"{'ok  ' if rc == 0 else 'FAIL'} {name}")
        if rc:
            bad.append(name)
            print(out)
            if name == "nothing failed":
                print(vm.run("journalctl -b -p warning --no-pager | tail -40")[1])
    return bad


def client():
    """An empty VM that boots from the network must load the appliance's boot menu."""
    dump = subprocess.Popen(["tcpdump", "-i", "br-pxe", "-l", "-A", "-s", "300", "tcp port 80"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    seen = threading.Event()

    def watch():
        for line in dump.stdout:
            if "GET /ipxe/" in line:
                log("client: " + line[line.index("GET"):].strip())
                seen.set()
    threading.Thread(target=watch, daemon=True).start()
    vm = Vm("client", [*firmware("client", False), "-m", "1024", "-boot", "n",
                       "-netdev", "tap,id=n0,ifname=tap-client,script=no,downscript=no",
                       "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:77:00:02"])
    ok = seen.wait(120)
    time.sleep(6)
    vm.shot("4-client-boot-menu")
    vm.stop()
    dump.kill()
    return ok


def main():
    dhcp = network()
    disk = f"{OUT}/disk.qcow2"
    sh(f"qemu-img create -q -f qcow2 {disk} 20G")
    if UEFI:
        media = ["-drive", f"if=none,id=usb,format=raw,readonly=on,file={ISO}", "-device", "qemu-xhci",
                 "-device", "usb-storage,drive=usb,bootindex=2,removable=on"]
        store = ["-drive", f"if=none,id=d0,file={disk},format=qcow2,cache=unsafe", "-device", "virtio-blk-pci,drive=d0,bootindex=1"]
    else:
        media = ["-drive", f"if=none,id=cd,media=cdrom,readonly=on,file={ISO}", "-device", "ide-cd,bus=ide.1,drive=cd,bootindex=1"]
        store = ["-drive", f"if=none,id=d0,file={disk},format=qcow2,cache=unsafe", "-device", "ide-hd,bus=ide.0,drive=d0,bootindex=2"]
    vm = Vm("server", [*firmware("server", True), "-m", "2048", "-smp", "2", *store, *media,
                       "-netdev", "tap,id=n0,ifname=tap-server,script=no,downscript=no",
                       "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:77:00:01"])
    try:
        install(vm)
        vm.forget()
        vm.send(ENTER)   # restart; with the ISO still present the installed system must start
        password = vm.until(r"Password: (\S{4}-\S{4}-\S{4}-\S{4})", 240)[1]
        log("first start done, the console shows the sign-in details")
        print(re.sub(r"Password: \S+", "Password: <generated>", vm.text()))
        ip = STATIC if UEFI else re.search(rf"http://({re.escape(NET)}\.\d+):80/", vm.text())[1]
        wait_web(ip, 30)
        sign_in(ip, password)
        log(f"signed in to the web interface on {ip}")
        bad = check_system(vm)
        vm.shot("3-console")
        if client():
            log("ok   a client boots from the network")
        else:
            bad.append("a client boots from the network")
            print(vm.run("journalctl -b -u dnsmasq --no-pager | tail -30; cat /etc/dnsmasq.d/pxe-boot-server.conf")[1])
        vm.forget()
        vm.send("reboot" + ENTER)
        vm.until("login:", 180)
        wait_web(STATIC if UEFI else ip)
        log("ok   comes back after a restart")
        if bad:
            raise SystemExit("failed: " + ", ".join(bad))
        log("all good")
    finally:
        vm.stop()
        dhcp.kill()
        if os.path.exists(disk):
            os.unlink(disk)


main()
