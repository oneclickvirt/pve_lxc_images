# pve_lxc_images

[![Downloads](https://ghdownload.spiritlhl.net/oneclickvirt/pve_lxc_images?color=00c62d)](https://github.com/oneclickvirt/pve_lxc_images/releases)

不支持：devuan

部分支持：fedora、gentoo、archlinux

完全支持：ubuntu、debian、centos、almalinux、rockylinux、alpine、opensuse

## 持续维护的模板

`maintained` 每周同步，支持手动选择发行版。发布前在 GitHub 托管 runner 上验证源镜像和重压缩后的 `.tar.zst` 模板，历史文件继续保留。

默认分支刷新成功后，`hosted-tests.yml` 会从 GitHub Releases 重新下载各系统版本、架构和变体的最新模板，在 Incus 中检查启动、SSH 监听、HTTPS/DNS 和重启。更新主分支的验证流程也会触发这套测试。原生 PVE 的 `pct` 开设需单独验证。

`.github/known-image-issues.json` 按文件名、资产 ID 和更新时间记录已验证的旧模板限制。选择 `hosted-tests.yml` 的 `compatibility` 可单独复测这批模板。先在普通节点上启动，只有旧版 systemd 或首次就绪检查超时才会在隔离的 cgroup v1 虚拟机中对照测试。两种环境都要验证 SSH 监听、外网和重启，只有兼容环境通过时才显示警告。

在 `hosted-tests.yml` 的 `image` 中可用空格分隔 1 到 64 个精确模板文件名。指定文件时会覆盖套件选择，重复或缺失的文件会使整个请求失败。留空则按套件执行。

## 说明

已预安装：openssh、lsof、curl、wget、sudo、nano、sshpass

已替换可使用的源，均为可使用的源，且均已更新过源

已预设置开机自启SSH，预设置支持IPV4和IPV6的22端口进行SSH链接，预设置支持root登录

未设置默认密码，未设置DNS，未设置网关

部分旧镜像有对应的缺陷，详见仓库对应release的说明

## 手动修补的部分命令

```shell
image=""
pct create 101 "$image" -cores 1 -cpuunits 1024 -memory 1024 -swap 0 -rootfs local:10 -onboot 1 -features nesting=1
pct start 101
pct set 101 --hostname 101
pct set 101 --net0 name=spiritlhl,ip=172.16.1.2/24,bridge=vmbr1,gw=172.16.1.1
pct set 101 --nameserver 1.1.1.1
pct set 101 --searchdomain local
sleep 3
echo "nameserver 8.8.8.8" | pct exec $CTID -- tee -a /etc/resolv.conf
echo "nameserver 8.8.4.4" | pct exec $CTID -- tee -a /etc/resolv.conf
```

```shell
pct enter 101
```

```shell
# https://raw.githubusercontent.com/SuperManito/LinuxMirrors/main/ChangeMirrors.sh
./ChangeMirrors.sh --use-official-source --web-protocol http --intranet false --close-firewall true --backup true --updata-software false --clean-cache false --ignore-backup-tips
```

```shell
# https://raw.githubusercontent.com/SuperManito/LinuxMirrors/main/ChangeMirrors.sh
./ChangeMirrors.sh --use-official-source --web-protocol http --intranet false --close-firewall true --backup true --updata-software false --clean-cache false --install-epel true --ignore-backup-tips
```

https://help.mirrors.cernet.edu.cn/

```shell
# https://raw.githubusercontent.com/oneclickvirt/pve_lxc_images/main/ssh_bash.sh
chmod 777 ssh_bash.sh
./ssh_bash.sh
```

```shell
# https://raw.githubusercontent.com/oneclickvirt/pve_lxc_images/main/ssh_sh.sh
chmod 777 ssh_sh.sh
./ssh_sh.sh
```

```shell
pct exec 101 -- yum clean all -y
pct exec 101 -- yum autoremove -y
```

```shell
pct exec 101 -- apt-get clean
pct exec 101 -- apt-get autoclean
pct exec 101 -- apt-get autoremove
```

```shell
pct exec 101 -- rm -rf /etc/resolv.conf
pct exec 101 -- rm -rf /etc/hostname
pct exec 101 -- rm -rf /etc/network/.pve-ignore.interfaces
pct exec 101 -- ip addr flush dev eth0
pct set 101 --delete net0
pct stop 101
echo "$image"
```

```shell
vzdump 101 --dumpdir /root/tp --compress zstd
rm -rf /root/tp/*.log
backup_file_name=$(ls /root/tp | grep "vzdump")
real_name=$(echo "${image}" | sed 's/_amd64\..*//')
mv /root/tp/${backup_file_name} /root/tp/${real_name}_amd64.tar.zst
rm -rf /root/tp/vzdump*
pct destroy 101
```

## 上传到对应release

```
# https://api.github.com/repos/oneclickvirt/pve_lxc_images/releases/tags/images
release_id="139874716"
token=""
for file in *; do
    if [ -f "$file" ]; then
        echo "Uploading $file..."
        curl -s -H "Authorization: Bearer $token" \
             -H "Content-Type: application/zip" \
             --data-binary @"$file" \
             "https://uploads.github.com/repos/oneclickvirt/pve_lxc_images/releases/$release_id/assets?name=$(basename "$file")"
        rm -rf $file
        echo ""
    fi
done
```

## Thanks 

http://download.proxmox.com/images/system/

https://github.com/spiritLHLS/pve


