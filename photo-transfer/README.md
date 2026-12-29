# 手机扫码传照片

在 Linux 或 WSL 2 电脑上启动接收服务，手机扫码后用浏览器拍照或从相册选图。上传前可以裁剪、添加备注，电脑端可以预览、查看原始大小和删除照片。手机无需安装应用。

> **请使用可信的局域网。** 手机和电脑之间使用未加密的 HTTP。请勿将服务端口暴露到公网，也不要分享配对码、`.pairing-code` 文件或终端里的电脑控制台链接。

## 快速开始

让手机和电脑连上同一个 Wi-Fi。电脑需要 Python 3.10 或更高版本，推荐 3.12。WSL 2 使用 Windows 转发时还需要 Windows 端的 Node.js。

在仓库根目录执行以下命令。

```bash
cd photo-transfer
./start.sh
```

首次启动时，脚本优先使用 `uv` 创建虚拟环境并安装 Pillow。没有 `uv` 时会使用 `python3 -m venv` 和 pip。已安装依赖时也可以直接运行 `python3 receive.py`。

1. 电脑浏览器打开控制台。如果没有自动打开，使用终端打印的「电脑控制台」完整链接。
2. 手机扫描二维码，打开网页，输入电脑上显示的六位配对码。
3. 拍照或选择相册照片，按需裁剪、填写备注，点击「确认上传」。
4. 等电脑端出现照片后，在脚本旁的 `uploads/` 目录查看 JPEG 文件。按 `Ctrl+C` 停止服务，已保存的照片会保留。

## 常用操作

```bash
# 指定接收目录。相对路径以运行命令时所在目录为准
./start.sh --dir ./received

# 在 WSL 中保存到已挂载的 Windows 磁盘
./start.sh --mode bridge --dir 'D:/photos'

# 多网卡时指定电脑的局域网 IPv4 地址，并修改手机端口
./start.sh --ip 192.168.1.23 --port 8876

# 检查环境、网络选择和保存目录，不启动服务
./start.sh --diagnose

# 仅本机自测，用两个浏览器标签页分别打开电脑控制台和手机入口
./start.sh --mode local --no-open
```

首次启动会随机生成配对码，重启后沿用。可以在控制台刷新，或用 `--code` 指定新的六位数字。新手机配对后，旧连接会失效。「暂停接收」会断开手机并保留配对码，恢复后需要重新配对。

## 连接方式

| `--mode` | 行为 |
| --- | --- |
| `auto` | 默认模式。Linux 通常使用直连，WSL 优先尝试 Windows 转发 |
| `direct` | 直接监听所选局域网地址，适合原生 Linux 和能从手机访问的 WSL 镜像网络 |
| `bridge` | 在 Windows 端启动临时 Node.js 转发进程，接收服务退出时一同停止 |
| `local` | 只监听本机回环地址，适合不用手机时自测 |

电脑控制台默认使用本机端口 `8765`，手机入口使用 `8766`，Windows 转发至 WSL 的目标端口为 `18766`。端口冲突时可分别用 `--desk-port`、`--port`、`--bridge-port` 指定三个不同的端口。

扫码打不开时先运行 `./start.sh --diagnose`，检查所选网卡、手机和电脑是否在同一网段，以及 Wi-Fi 是否开启了设备隔离。WSL 用户还可以检查 Windows 能否调用 `node.exe`，并确认防火墙允许当前专用网络上的手机端口。

## 照片和存储

- 手机端每批最多选 12 张，每张源文件不超过 36 MiB。若浏览器无法解码 HEIC 等格式，请先转换为 JPEG 或 PNG。
- 浏览器将照片长边缩放至最多 3840 像素，再以 JPEG 上传，每张上传文件上限为 16 MiB。接收端重新编码，移除 EXIF 和 GPS 信息。需要原始文件时，请另外保留手机原图。
- 每个接收目录最多管理 200 张照片，JPEG 总大小上限为 1 GiB。目录下的 `.photo-transfer/` 保存缩略图、索引和备注。
- **控制台删除会同时删除磁盘上的对应照片和备注。** 清理前请另存需要保留的文件。

## 单文件运行与开发

[receive.py](receive.py) 包含 Python 服务、二维码生成逻辑、网页和 Windows 转发脚本。单独复制它后，在安装了 Pillow 的环境中执行 `python3 receive.py`，或运行 `uv run --script receive.py` 自动准备依赖。

维护时修改 [src/](src/) 下的源文件。[launch.py](src/launch.py) 管理启动和网络选择，[server.py](src/server.py) 处理 HTTP 请求，[transfer.py](src/transfer.py) 管理配对与照片存储，[web/](src/web/) 包含两个页面。修改源码后重新生成单文件并运行测试。

```bash
# 在 photo-transfer 目录执行，确保当前 Python 环境已安装 Pillow
python3 -m pip install -r requirements.txt
python3 src/build.py
cd src
python3 -m unittest discover -s tests
```

测试使用临时目录和模拟请求，覆盖配对、照片存取、网络选择、命令行以及单文件和源码的一致性。
