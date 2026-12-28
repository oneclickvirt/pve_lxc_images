#!/bin/sh
# Executed once INSIDE a disposable pct-style guest. The reboot check gets
# no second provisioning pass. Never copy the test filesystem back to a release.
set -eu
family=$1
wait_systemd() {
    count=0
    while [ ! -S /run/systemd/private ]; do
        count=$((count+1))
        if [ "$count" -ge 30 ]; then
            echo "Guest systemd did not start on the current cgroup hierarchy" >&2
            # Distinguish the initial systemd timeout from package/SSH errors.
            exit 75
        fi
        sleep 1
    done
}

if [ "$(cat /proc/1/comm)" = systemd ]; then
    wait_systemd
    if systemctl --version | grep -q '^systemd 23[5-9]'; then
        # Older systemd fails at KEYRING in an unprivileged container.
        for service in systemd-networkd sshd; do
            dropin=/etc/systemd/system/$service.service.d
            mkdir -p "$dropin"
            printf '[Service]\nKeyringMode=inherit\n' > "$dropin/hosted.conf"
        done
        systemctl daemon-reload
    fi
    if [ "$family" = archlinux ] || { [ "$family" = fedora ] &&
        [ -f /usr/lib/systemd/system/systemd-networkd.service ]; }; then
        systemctl enable systemd-networkd.service
        if ! systemctl start systemd-networkd.service; then
            journalctl --no-pager -u systemd-networkd -b -n 20
            exit 1
        fi
    fi
fi

if [ "$family" = fedora ] && ! command -v sshd >/dev/null; then
    # shellcheck disable=SC1091
    . /etc/os-release
    case "$ID:$VERSION_ID:$(uname -m)" in
        fedora:2[4-9]:x86_64|fedora:3[0-9]:x86_64) ;;
        *) echo "Missing SSH server in unsupported Fedora archive" >&2; exit 1 ;;
    esac
    key=/etc/pki/rpm-gpg/RPM-GPG-KEY-fedora-$VERSION_ID-x86_64
    if [ "$VERSION_ID" = 27 ] && [ ! -s "$key" ]; then
        # The 20171212 template omitted fedora-gpg-keys. Verify the
        # original Fedora key against the one in later fedora-gpg-keys.
        key=/var/tmp/hosted-fedora-27-primary
        curl --fail --silent --show-error --location --proto '=https' --retry 3 --max-time 45 \
            --cacert /var/tmp/hosted-ca.crt -o "$key" \
            https://src.fedoraproject.org/rpms/fedora-repos/raw/f27/f/RPM-GPG-KEY-fedora-27-primary
        echo "6b6f632c0af645f81e2daa7935591f5f581deb7b9c205149999809413334b6cc  $key" | sha256sum -c -
    fi
    if [ ! -s "$key" ]; then
        echo "Missing Fedora $VERSION_ID signing key" >&2
        exit 1
    fi
    count=0
    until getent hosts archives.fedoraproject.org >/dev/null; do
        count=$((count+1))
        [ "$count" -lt 30 ] || { echo "Archive DNS unavailable" >&2; exit 1; }
        sleep 2
    done
    base=https://archives.fedoraproject.org/pub/archive/fedora/linux
    updates=$base/updates/$VERSION_ID
    if [ "$VERSION_ID" -ge 28 ]; then updates=$updates/Everything; fi
    dnf -y --disablerepo='*' \
        --repofrompath="release-archive,$base/releases/$VERSION_ID/Everything/x86_64/os/" \
        --repofrompath="updates-archive,$updates/x86_64/" \
        --enablerepo=release-archive --enablerepo=updates-archive \
        --setopt=release-archive.gpgcheck=1 --setopt=release-archive.gpgkey="file://$key" \
        --setopt=updates-archive.gpgcheck=1 --setopt=updates-archive.gpgkey="file://$key" \
        --setopt=release-archive.sslverify=1 --setopt=updates-archive.sslverify=1 \
        --setopt=release-archive.sslcacert=/var/tmp/hosted-ca.crt \
        --setopt=updates-archive.sslcacert=/var/tmp/hosted-ca.crt \
        --setopt=install_weak_deps=False install openssh-server
fi

command -v sshd >/dev/null || { echo 'Guest lacks the SSH server' >&2; exit 1; }
mkdir -p /var/run/sshd
if ! ssh-keygen -A; then
    # OpenSSH before 5.8 has no -A.
    test -s /etc/ssh/ssh_host_rsa_key || ssh-keygen -q -t rsa -b 3072 -N '' -f /etc/ssh/ssh_host_rsa_key
fi
if [ -S /run/systemd/private ]; then
    if [ "$family" = opensuse ] && [ "$(readlink /etc/systemd/system/sshd.service || :)" = /dev/null ]; then
        systemctl unmask sshd.service
    fi
    systemctl enable sshd.service || systemctl enable ssh.service
    systemctl start sshd.service || systemctl start ssh.service
elif [ -x /etc/init.d/ssh ]; then
    if command -v initctl >/dev/null && [ -f /etc/init/ssh.conf ]; then
        initctl restart ssh || initctl start ssh
    else
        /etc/init.d/ssh restart || /etc/init.d/ssh start
    fi
elif command -v rc-update >/dev/null; then
    rc-update add sshd default
    rc-service sshd start
else
    echo 'No supported guest SSH service manager' >&2
    exit 1
fi
