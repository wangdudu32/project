# 观影自由

## 项目介绍

一个 Python 下载脚本。输入腾讯视频的单集链接，脚本会识别剧名和集数，从其他片源查找对应视频，下载并保存为 MP4。

## 安装

使用 Python 3.12。下面的命令以 Linux 为例，在仓库根目录执行：

```bash
cd 观影自由
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Windows 下，将 `python3` 换成 `python`，将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。目前只在 Linux 上测试过。

## 使用

以下命令都在 `观影自由` 目录下执行，把引号里的内容换成具体一集的腾讯播放链接。

下载视频：

```bash
.venv/bin/python txvideo.py "腾讯单集播放页URL"
```

只检查是否找到片源，不下载视频：

```bash
.venv/bin/python txvideo.py "腾讯单集播放页URL" --probe
```

指定下载目录：

```bash
.venv/bin/python txvideo.py "腾讯单集播放页URL" --output ./videos
```

更多参数可以通过 `.venv/bin/python txvideo.py --help` 查看。

## 注意事项

- 视频默认保存在 `downloads/剧名/季度/第XX集.mp4`。
- 目前只接入了 `changzhang.tv` 一个片源，部分剧集可能找不到，也可能遇到链接失效。
- 一次下载一集，暂不支持整季批量下载。
- 下载中断后，可以重新执行相同命令继续下载。已完成的视频会先检查，通过后跳过下载。
